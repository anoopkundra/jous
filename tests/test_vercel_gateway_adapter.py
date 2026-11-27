import json
import unittest
from datetime import datetime, timedelta, timezone

import httpx
from pydantic import SecretStr

from jous_api.config import ConfigurationError, load_settings
from jous_api.vercel_gateway_credential_resolver import VercelGatewayCredentialResolver
from jous_supply.contracts import ExecutionRequest, ResolvedSupplierCredential, RouteUnavailable
from jous_supply.vercel_gateway import (DESTINATION, VERCEL_GATEWAY_OFFLINE_ROUTE,
                                        VercelGatewayAdapter)


class VercelGatewayAdapterTests(unittest.IsolatedAsyncioTestCase):
    token = "vercel_fake_offline_token_secret"

    def setUp(self):
        route = VERCEL_GATEWAY_OFFLINE_ROUTE
        self.request = ExecutionRequest("system", "user", datetime.now(timezone.utc) + timedelta(seconds=10),
            max_tokens=128, route_id=route.route_id, supplier_id=route.supplier_id,
            supplier_native_model_id=route.supplier_native_model_id,
            underlying_provider=route.underlying_provider)
        self.credential = ResolvedSupplierCredential("fixture:vercel-account", route.supplier_id,
                                                       route.underlying_provider, self.token)

    def response_body(self, **overrides):
        body = {
            "id": "gen-vercel-fixture-123",
            "model": VERCEL_GATEWAY_OFFLINE_ROUTE.supplier_native_model_id,
            "choices": [{"message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10,
                      "prompt_tokens_details": {"cached_tokens": 3},
                      "completion_tokens_details": {"reasoning_tokens": 1}, "cost": 0.0123},
        }
        body.update(overrides)
        return body

    async def test_request_is_authenticated_exact_model_hard_pinned_and_no_fallback(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.response_body())
        outcome = await VercelGatewayAdapter().exercise_offline(
            self.request, httpx.MockTransport(handler), self.credential)
        self.assertEqual(len(calls), 1)
        outbound = calls[0]
        self.assertEqual(str(outbound.url), DESTINATION)
        self.assertEqual(outbound.headers["Authorization"], f"Bearer {self.token}")
        self.assertEqual(outbound.headers["Content-Type"], "application/json")
        body = json.loads(outbound.content)
        self.assertEqual(body["model"], "deepseek/deepseek-v4.1-flash")
        self.assertEqual(body["providerOptions"], {"gateway": {"only": ["deepseek"]}})
        self.assertNotIn("order", body["providerOptions"]["gateway"])
        self.assertNotIn("models", body)
        self.assertNotIn("provider", body)
        self.assertFalse(body["stream"])
        self.assertEqual(body["max_tokens"], 128)
        self.assertEqual(body["messages"], [{"role": "system", "content": "system"},
                                             {"role": "user", "content": "user"}])
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(outcome.credential_authority_ref, "fixture:vercel-account")
        self.assertNotIn(self.token, repr(outcome))
        self.assertNotIn(self.token, outbound.content.decode())

    async def test_missing_mismatched_credential_and_client_route_fail_before_transport(self):
        calls = []
        transport = httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200))
        adapter = VercelGatewayAdapter()
        missing = await adapter.exercise_offline(self.request, transport)
        wrong_supplier = ResolvedSupplierCredential("ref", "openrouter", "deepseek", self.token)
        mismatch = await adapter.exercise_offline(self.request, transport, wrong_supplier)
        wrong_route = await adapter.exercise_offline(ExecutionRequest("system", "user", self.request.deadline,
            route_id="client-route", supplier_id=self.request.supplier_id,
            supplier_native_model_id=self.request.supplier_native_model_id,
            underlying_provider=self.request.underlying_provider), transport, self.credential)
        over_cap = await adapter.exercise_offline(ExecutionRequest("system", "user", self.request.deadline,
            max_tokens=1025, route_id=self.request.route_id, supplier_id=self.request.supplier_id,
            supplier_native_model_id=self.request.supplier_native_model_id,
            underlying_provider=self.request.underlying_provider), transport, self.credential)
        self.assertEqual([missing.error_code, mismatch.error_code, wrong_route.error_code, over_cap.error_code],
                         ["not_dispatched"] * 4)
        self.assertEqual(calls, [])
        self.assertEqual((await adapter.execute(self.request)).error_code, "not_dispatched")

    async def test_resolver_requires_exact_authorized_server_binding(self):
        route = VERCEL_GATEWAY_OFFLINE_ROUTE
        ref = "fixture:vercel-account"
        binding = {"route_id": route.route_id, "route_version": 1, "supplier_id": route.supplier_id,
                   "underlying_provider": route.underlying_provider, "credential_authority_ref": ref}
        resolver = VercelGatewayCredentialResolver(SecretStr(self.token), ref)
        credential = await resolver.resolve(binding)
        self.assertEqual(credential.secret, self.token)
        self.assertNotIn(self.token, repr(resolver))
        self.assertNotIn(self.token, repr(credential))
        for field, value in (("route_id", "other"), ("route_version", 2),
                             ("supplier_id", "openrouter"), ("underlying_provider", "other"),
                             ("credential_authority_ref", "other")):
            with self.subTest(field=field), self.assertRaises(RouteUnavailable):
                await resolver.resolve({**binding, field: value})
        with self.assertRaises(RouteUnavailable):
            await VercelGatewayCredentialResolver(None, ref).resolve(binding)

    def test_settings_require_paired_server_secret_reference_and_redact(self):
        settings = load_settings({"JOUS_VERCEL_AI_GATEWAY_API_KEY": self.token,
            "JOUS_VERCEL_GATEWAY_CREDENTIAL_AUTHORITY_REF": "fixture:vercel-account"})
        self.assertNotIn(self.token, repr(settings))
        self.assertNotIn(self.token, settings.model_dump_json())
        with self.assertRaises(ConfigurationError) as error:
            load_settings({"JOUS_VERCEL_AI_GATEWAY_API_KEY": self.token})
        self.assertNotIn(self.token, str(error.exception))

    async def test_normalizes_model_usage_and_generation_id_but_not_unreported_provider(self):
        outcome = await VercelGatewayAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=self.response_body(provider="deepseek"))),
            self.credential)
        self.assertEqual(outcome.provider_response_id, "gen-vercel-fixture-123")
        self.assertIsNone(outcome.provider_request_id)
        self.assertEqual(outcome.reported_model_id, "deepseek/deepseek-v4.1-flash")
        self.assertIsNone(outcome.reported_provider_id)
        self.assertEqual(outcome.finish_reason, "stop")
        self.assertEqual(outcome.usage, {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10,
                                         "cached_input_tokens": 3, "reasoning_tokens": 1})
        self.assertEqual(outcome.usage_status, "available")
        self.assertNotIn("cost", repr(outcome))

    async def test_missing_provider_and_optional_usage_are_not_inferred(self):
        body = self.response_body()
        body["usage"] = {"prompt_tokens": 5}
        outcome = await VercelGatewayAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=body)), self.credential)
        self.assertEqual(outcome.usage_status, "partial")
        self.assertEqual(outcome.usage, {"input_tokens": 5})
        self.assertIsNone(outcome.reported_provider_id)
        self.assertNotIn("cached_input_tokens", outcome.usage)
        self.assertNotIn("reasoning_tokens", outcome.usage)

    async def test_unavailable_usage_is_not_fabricated(self):
        body = self.response_body()
        body.pop("usage")
        outcome = await VercelGatewayAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=body)), self.credential)
        self.assertEqual(outcome.usage_status, "unavailable")
        self.assertIsNone(outcome.usage)

    async def test_model_mismatch_is_bounded_and_uncontracted_provider_field_is_not_trusted(self):
        cases = (self.response_body(model="other/model"),
                 {k: v for k, v in self.response_body().items() if k != "model"},
                 {k: v for k, v in self.response_body().items() if k != "id"})
        for body in cases:
            outcome = await VercelGatewayAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, body=body: httpx.Response(200, json=body)), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("known_error", "metadata_inconsistent"))
            self.assertIsNone(outcome.response_text)
        body = self.response_body(provider="other")
        outcome = await VercelGatewayAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200, json=body)), self.credential)
        self.assertEqual(outcome.status, "succeeded")
        self.assertIsNone(outcome.reported_provider_id)

    async def test_malformed_response_and_secret_bearing_errors_are_bounded(self):
        for content in (b"not-json", b"{}", json.dumps({"choices": []}).encode()):
            outcome = await VercelGatewayAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, content=content: httpx.Response(200, content=content)), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("known_error", "malformed_response"))
        for code, error in ((429, "rate_limited"), (401, "supplier_rejected"),
                            (402, "supplier_rejected"), (408, "provider_timeout"),
                            (500, "transport_ambiguous")):
            outcome = await VercelGatewayAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, code=code: httpx.Response(code, text=self.token)), self.credential)
            expected = "unknown" if error in ("provider_timeout", "transport_ambiguous") else "known_error"
            self.assertEqual((outcome.status, outcome.error_code), (expected, error))
            self.assertNotIn(self.token, repr(outcome))

    async def test_timeout_and_transport_ambiguity_are_unknown_without_retry(self):
        for exception, error in ((httpx.ReadTimeout("timeout"), "provider_timeout"),
                                 (httpx.ConnectError("ambiguous"), "transport_ambiguous")):
            calls = []
            def handler(request, exception=exception):
                calls.append(request)
                raise exception
            outcome = await VercelGatewayAdapter().exercise_offline(
                self.request, httpx.MockTransport(handler), self.credential)
            self.assertEqual((outcome.status, outcome.error_code), ("unknown", error))
            self.assertEqual(len(calls), 1)

    async def test_fixture_is_closed_and_outside_production_route_catalog(self):
        from jous_supply.contracts import RouteUnavailable
        from jous_supply.registry import resolve
        route = VERCEL_GATEWAY_OFFLINE_ROUTE
        self.assertFalse(route.real_execution_eligible)
        with self.assertRaises(RouteUnavailable):
            resolve(route.logical_model_id, route.route_id)
