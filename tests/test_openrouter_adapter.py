import asyncio
import json
import logging
import unittest
from datetime import datetime, timedelta, timezone

import httpx
from pydantic import SecretStr

from jous_api.config import ConfigurationError, load_settings
from jous_api.openrouter_credential_resolver import OpenRouterCredentialResolver
from jous_supply.contracts import ExecutionRequest, ResolvedSupplierCredential, RouteUnavailable
from jous_supply.openrouter import DESTINATION, OPENROUTER_OFFLINE_ROUTE, OpenRouterAdapter


class OpenRouterAdapterTests(unittest.IsolatedAsyncioTestCase):
    token = "or_fake_offline_token_secret"

    def setUp(self):
        route = OPENROUTER_OFFLINE_ROUTE
        self.request = ExecutionRequest("system", "user", datetime.now(timezone.utc) + timedelta(seconds=10),
            max_tokens=128, route_id=route.route_id, supplier_id=route.supplier_id,
            supplier_native_model_id=route.supplier_native_model_id,
            underlying_provider=route.underlying_provider)
        self.credential = ResolvedSupplierCredential("fixture:openrouter-account", route.supplier_id,
                                                       route.underlying_provider, self.token)

    def response_body(self, **overrides):
        body = {
            "id": "gen-fixture-123", "model": OPENROUTER_OFFLINE_ROUTE.supplier_native_model_id,
            "choices": [{"message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10,
                      "prompt_tokens_details": {"cached_tokens": 3},
                      "completion_tokens_details": {"reasoning_tokens": 1},
                      "cost": 0.0123},
            "openrouter_metadata": {"endpoints": {"available": [
                {"provider": "DeepInfra", "model": OPENROUTER_OFFLINE_ROUTE.supplier_native_model_id,
                 "selected": True}] }},
        }
        body.update(overrides)
        return body

    async def test_request_is_authenticated_hard_pinned_nonstreaming_and_bounded(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.response_body())
        outcome = await OpenRouterAdapter().exercise_offline(self.request, httpx.MockTransport(handler), self.credential)
        self.assertEqual(len(calls), 1)
        request = calls[0]
        self.assertEqual(str(request.url), DESTINATION)
        self.assertEqual(request.headers["Authorization"], f"Bearer {self.token}")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "google/gemma-3-27b-it")
        self.assertEqual(body["provider"], {"order": ["deepinfra"], "only": ["deepinfra"], "allow_fallbacks": False})
        self.assertFalse(body["stream"])
        self.assertEqual(body["max_tokens"], 128)
        self.assertNotIn("models", body)
        self.assertEqual(request.headers["X-OpenRouter-Metadata"], "enabled")
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(outcome.credential_authority_ref, "fixture:openrouter-account")
        self.assertNotIn(self.token, repr(outcome))
        self.assertNotIn(self.token, request.content.decode())

    async def test_missing_or_mismatched_credential_and_route_fail_before_transport(self):
        called = []
        transport = httpx.MockTransport(lambda request: called.append(request) or httpx.Response(200))
        adapter = OpenRouterAdapter()
        missing = await adapter.exercise_offline(self.request, transport)
        wrong_supplier = ResolvedSupplierCredential("ref", "hugging_face", "deepinfra", self.token)
        mismatch = await adapter.exercise_offline(self.request, transport, wrong_supplier)
        wrong_route = await adapter.exercise_offline(
            ExecutionRequest("system", "user", self.request.deadline, route_id="client-route",
                supplier_id=self.request.supplier_id, supplier_native_model_id=self.request.supplier_native_model_id,
                underlying_provider=self.request.underlying_provider), transport, self.credential)
        self.assertEqual([missing.error_code, mismatch.error_code, wrong_route.error_code],
                         ["not_dispatched"] * 3)
        self.assertEqual(called, [])
        self.assertEqual((await adapter.execute(self.request)).error_code, "not_dispatched")

    async def test_resolver_validates_exact_server_binding_and_keeps_secret_redacted(self):
        route = OPENROUTER_OFFLINE_ROUTE
        ref = "fixture:openrouter-account"
        binding = {"route_id": route.route_id, "route_version": 1, "supplier_id": route.supplier_id,
                   "underlying_provider": route.underlying_provider, "credential_authority_ref": ref}
        resolver = OpenRouterCredentialResolver(SecretStr(self.token), ref)
        credential = await resolver.resolve(binding)
        self.assertEqual(credential.secret, self.token)
        self.assertNotIn(self.token, repr(resolver))
        self.assertNotIn(self.token, repr(credential))
        for field, value in (("route_id", "other"), ("route_version", 2),
                             ("supplier_id", "hugging_face"), ("underlying_provider", "other"),
                             ("credential_authority_ref", "other")):
            with self.subTest(field=field), self.assertRaises(RouteUnavailable):
                await resolver.resolve({**binding, field: value})
        with self.assertRaises(RouteUnavailable):
            await OpenRouterCredentialResolver(None, ref).resolve(binding)

    def test_settings_pair_secret_and_reference_and_redact(self):
        settings = load_settings({"JOUS_OPENROUTER_API_KEY": self.token,
                                 "JOUS_OPENROUTER_CREDENTIAL_AUTHORITY_REF": "fixture:openrouter-account"})
        self.assertNotIn(self.token, repr(settings))
        self.assertNotIn(self.token, settings.model_dump_json())
        with self.assertRaises(ConfigurationError) as error:
            load_settings({"JOUS_OPENROUTER_API_KEY": self.token})
        self.assertNotIn(self.token, str(error.exception))

    async def test_normalizes_ids_provider_model_usage_but_discards_supplier_cost(self):
        outcome = await OpenRouterAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=self.response_body())), self.credential)
        self.assertEqual(outcome.provider_response_id, "gen-fixture-123")
        self.assertIsNone(outcome.provider_request_id)
        self.assertEqual(outcome.reported_model_id, "google/gemma-3-27b-it")
        self.assertEqual(outcome.reported_provider_id, "DeepInfra")
        self.assertEqual(outcome.finish_reason, "stop")
        self.assertEqual(outcome.usage, {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10,
                                         "cached_input_tokens": 3, "reasoning_tokens": 1})
        self.assertEqual(outcome.usage_status, "available")
        self.assertNotIn("cost", repr(outcome))

    async def test_missing_optional_usage_and_provider_are_not_inferred(self):
        body = self.response_body()
        body.pop("openrouter_metadata")
        body["usage"] = {"prompt_tokens": 5}
        outcome = await OpenRouterAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=body)), self.credential)
        self.assertEqual(outcome.usage_status, "partial")
        self.assertEqual(outcome.usage, {"input_tokens": 5})
        self.assertIsNone(outcome.reported_provider_id)
        self.assertNotIn("cached_input_tokens", outcome.usage)
        self.assertNotIn("reasoning_tokens", outcome.usage)

    async def test_model_and_provider_mismatch_are_bounded(self):
        missing_model = self.response_body()
        missing_model.pop("model")
        for body in (self.response_body(model="other/model"), missing_model,
                     self.response_body(openrouter_metadata={"endpoints": {"available": [
                         {"provider": "OtherProvider", "selected": True}]}})):
            outcome = await OpenRouterAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, body=body: httpx.Response(200, json=body)), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("known_error", "metadata_inconsistent"))
            self.assertIsNone(outcome.response_text)

    async def test_malformed_response_is_bounded(self):
        for content in (b"not-json", b"{}", json.dumps({"choices": []}).encode()):
            outcome = await OpenRouterAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, content=content: httpx.Response(200, content=content)), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("known_error", "malformed_response"))

    async def test_rate_limit_and_other_rejection_are_bounded_and_redacted(self):
        for code, expected in ((429, "rate_limited"), (401, "supplier_rejected")):
            outcome = await OpenRouterAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, code=code: httpx.Response(code, text=self.token)), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("known_error", expected))
            self.assertNotIn(self.token, repr(outcome))

    async def test_http_timeout_and_upstream_server_errors_are_unknown_without_retry(self):
        for status, expected in ((408, "provider_timeout"), (524, "provider_timeout"),
                                 (502, "transport_ambiguous"), (503, "transport_ambiguous")):
            calls = []
            def handler(request, status=status):
                calls.append(request)
                return httpx.Response(status, text=self.token)
            outcome = await OpenRouterAdapter().exercise_offline(self.request,
                httpx.MockTransport(handler), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("unknown", expected))
            self.assertEqual(len(calls), 1)
            self.assertNotIn(self.token, repr(outcome))

    async def test_timeout_is_unknown_with_no_retry_or_fallback(self):
        calls = []
        def handler(request):
            calls.append(request)
            raise httpx.ReadTimeout("timeout")
        outcome = await OpenRouterAdapter().exercise_offline(self.request, httpx.MockTransport(handler), self.credential)
        self.assertEqual((outcome.status, outcome.error_code), ("unknown", "provider_timeout"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0].content)["provider"]["allow_fallbacks"], False)

    async def test_transport_ambiguity_is_unknown_without_retry(self):
        calls = []
        def handler(request):
            calls.append(request)
            raise httpx.ConnectError("connection uncertain")
        outcome = await OpenRouterAdapter().exercise_offline(self.request, httpx.MockTransport(handler), self.credential)
        self.assertEqual((outcome.status, outcome.error_code), ("unknown", "transport_ambiguous"))
        self.assertEqual(len(calls), 1)

    async def test_fixture_is_not_a_production_route_or_economic_authority(self):
        from jous_supply.registry import resolve
        from jous_supply.contracts import RouteUnavailable
        self.assertFalse(OPENROUTER_OFFLINE_ROUTE.real_execution_eligible)
        with self.assertRaises(RouteUnavailable):
            resolve(OPENROUTER_OFFLINE_ROUTE.logical_model_id, OPENROUTER_OFFLINE_ROUTE.route_id)
