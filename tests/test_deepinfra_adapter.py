import asyncio
import json
import logging
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from pydantic import SecretStr

from jous_api.config import ConfigurationError, load_settings
from jous_api.deepinfra_credential_resolver import DeepInfraCredentialResolver
from jous_supply.contracts import ExecutionRequest, ResolvedSupplierCredential, RouteUnavailable
from jous_supply.deepinfra import (DESTINATION, DEEPINFRA_DIRECT_OFFLINE_ROUTE,
                                   DeepInfraAdapter, normalize)
from jous_supply.registry import resolve
from jous_supply.token_budget import REVISION, count, render_prompt


class DeepInfraAdapterTests(unittest.IsolatedAsyncioTestCase):
    token = "deepinfra_fake_offline_token_secret"

    def setUp(self):
        route = DEEPINFRA_DIRECT_OFFLINE_ROUTE
        self.request = ExecutionRequest("system text", "user text",
            datetime.now(timezone.utc) + timedelta(seconds=10), max_tokens=128,
            route_id=route.route_id, supplier_id=route.supplier_id,
            supplier_native_model_id=route.supplier_native_model_id,
            underlying_provider=route.underlying_provider)
        self.credential = ResolvedSupplierCredential("fixture:deepinfra-account",
            route.supplier_id, route.underlying_provider, self.token)

    def body(self, **overrides):
        result = {"generated_text": "answer", "finish_reason": "stop"}
        value = {"results": [result], "request_id": "req-deepinfra-123",
                 "num_input_tokens": 13, "num_tokens": 4,
                 "model": "Qwen/Qwen3-32B", "provider": "DeepInfra",
                 "estimated_cost": 99.0}
        value.update(overrides)
        return value

    async def test_raw_prompt_authenticated_exact_route_and_normalized_evidence(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.body())
        outcome = await DeepInfraAdapter().exercise_offline(
            self.request, httpx.MockTransport(handler), self.credential)
        self.assertEqual(len(calls), 1)
        outbound = calls[0]
        self.assertEqual(str(outbound.url), DESTINATION)
        self.assertEqual(outbound.headers["Authorization"], f"Bearer {self.token}")
        payload = json.loads(outbound.content)
        self.assertEqual(payload, {"input": render_prompt("system text", "user text"),
                                  "max_new_tokens": 128, "stream": False})
        self.assertNotIn("messages", payload)
        self.assertNotIn("chat_template", json.dumps(payload))
        self.assertNotIn("model", payload)
        self.assertNotIn(self.token, outbound.content.decode())
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(outcome.response_text, "answer")
        self.assertEqual(outcome.provider_request_id, "req-deepinfra-123")
        self.assertIsNone(outcome.provider_response_id)
        self.assertEqual(outcome.reported_model_id, "Qwen/Qwen3-32B")
        self.assertEqual(outcome.reported_provider_id, "DeepInfra")
        self.assertEqual(outcome.finish_reason, "stop")
        self.assertEqual(outcome.usage, {"input_tokens": 13, "output_tokens": 4, "total_tokens": 17})
        self.assertEqual(outcome.usage_status, "available")
        self.assertNotIn("estimated_cost", repr(outcome))
        self.assertNotIn(self.token, repr(outcome))

    async def test_missing_mismatched_credentials_route_and_output_cap_fail_before_transport(self):
        calls = []
        transport = httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200))
        adapter = DeepInfraAdapter()
        missing = await adapter.exercise_offline(self.request, transport)
        wrong_credential = ResolvedSupplierCredential("ref", "hugging_face", "DeepInfra", self.token)
        mismatched = await adapter.exercise_offline(self.request, transport, wrong_credential)
        wrong_route = ExecutionRequest("s", "u", self.request.deadline,
            route_id="client-route", supplier_id=self.request.supplier_id,
            supplier_native_model_id=self.request.supplier_native_model_id,
            underlying_provider=self.request.underlying_provider)
        bad_route = await adapter.exercise_offline(wrong_route, transport, self.credential)
        over_cap = ExecutionRequest("s", "u", self.request.deadline, max_tokens=1025,
            route_id=self.request.route_id, supplier_id=self.request.supplier_id,
            supplier_native_model_id=self.request.supplier_native_model_id,
            underlying_provider=self.request.underlying_provider)
        bad_cap = await adapter.exercise_offline(over_cap, transport, self.credential)
        self.assertEqual([x.error_code for x in (missing, mismatched, bad_route, bad_cap)],
                         ["not_dispatched"] * 4)
        self.assertEqual(calls, [])
        self.assertEqual((await adapter.execute(self.request)).error_code, "not_dispatched")

    async def test_resolver_server_binding_missing_configuration_and_redaction(self):
        route = DEEPINFRA_DIRECT_OFFLINE_ROUTE
        reference = "fixture:deepinfra-account"
        binding = {"route_id": route.route_id, "route_version": route.route_version,
            "supplier_id": route.supplier_id, "underlying_provider": route.underlying_provider,
            "credential_authority_ref": reference}
        resolver = DeepInfraCredentialResolver(SecretStr(self.token), reference)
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
            await DeepInfraCredentialResolver(None, reference).resolve(binding)
        settings = load_settings({"JOUS_DEEPINFRA_API_KEY": self.token,
            "JOUS_DEEPINFRA_CREDENTIAL_AUTHORITY_REF": reference})
        self.assertNotIn(self.token, repr(settings))
        self.assertNotIn(self.token, settings.model_dump_json())
        with self.assertRaises(ConfigurationError) as error:
            load_settings({"JOUS_DEEPINFRA_API_KEY": self.token})
        self.assertNotIn(self.token, str(error.exception))

    async def test_optional_identity_usage_and_cost_are_not_inferred(self):
        outcome = await DeepInfraAdapter().exercise_offline(self.request,
            httpx.MockTransport(lambda request: httpx.Response(200,
                json={"results": [{"generated_text": "ok"}], "num_input_tokens": 3})),
            self.credential)
        self.assertEqual(outcome.usage_status, "partial")
        self.assertEqual(outcome.usage, {"input_tokens": 3})
        self.assertIsNone(outcome.reported_model_id)
        self.assertIsNone(outcome.reported_provider_id)
        self.assertIsNone(outcome.provider_request_id)
        self.assertIsNone(outcome.finish_reason)
        self.assertNotIn("cost", repr(outcome))

    async def test_model_provider_and_malformed_metadata_fail_boundedly(self):
        cases = (self.body(model="other/model"), self.body(provider="other"),
                 {"results": [{"generated_text": 1}]}, {"results": []},
                 {"results": [{"generated_text": "ok"}], "num_input_tokens": True})
        for payload in cases:
            outcome = await DeepInfraAdapter().exercise_offline(self.request,
                httpx.MockTransport(lambda request, payload=payload: httpx.Response(200, json=payload)),
                self.credential)
            self.assertEqual(outcome.status, "known_error")
            self.assertIn(outcome.error_code, ("metadata_inconsistent", "malformed_response"))
            self.assertIsNone(outcome.response_text)

    async def test_bounded_errors_timeout_ambiguous_5xx_and_no_retry(self):
        adapter = DeepInfraAdapter()
        for code, expected in ((429, "rate_limited"), (400, "supplier_rejected"),
                               (503, "transport_ambiguous"), (408, "provider_timeout")):
            calls = []
            result = await adapter.exercise_offline(self.request,
                httpx.MockTransport(lambda request, code=code: calls.append(request) or httpx.Response(code)),
                self.credential)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result.error_code, expected)
            if code >= 500 or code == 408:
                self.assertEqual(result.status, "unknown")
        calls = []
        def timeout(request):
            calls.append(request)
            raise httpx.ReadTimeout("secret response must not leak")
        result = await adapter.exercise_offline(self.request, httpx.MockTransport(timeout), self.credential)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.error_code, "provider_timeout")
        self.assertEqual(len(calls), 1)
        self.assertNotIn(self.token, repr(result))
        self.assertNotIn("secret response", repr(result))

    def test_local_token_count_remains_provisional_and_route_is_not_production_selectable(self):
        count_value, evidence, _ = count("system text", "user text")
        self.assertGreater(count_value, 0)
        self.assertEqual(REVISION, DEEPINFRA_DIRECT_OFFLINE_ROUTE.local_tokenizer_revision)
        self.assertEqual(evidence["method"], "LOCAL_PROVISIONAL")
        self.assertFalse(DEEPINFRA_DIRECT_OFFLINE_ROUTE.serving_tokenizer_identity_confirmed)
        self.assertEqual(DEEPINFRA_DIRECT_OFFLINE_ROUTE.pre_dispatch_token_authority, "CONDITIONAL")
        self.assertFalse(DEEPINFRA_DIRECT_OFFLINE_ROUTE.admission_ready)
        self.assertFalse(DEEPINFRA_DIRECT_OFFLINE_ROUTE.real_execution_eligible)
        with self.assertRaises(RouteUnavailable):
            resolve(DEEPINFRA_DIRECT_OFFLINE_ROUTE.logical_model_id,
                    DEEPINFRA_DIRECT_OFFLINE_ROUTE.route_id)
        self.assertEqual(render_prompt("s", "u").splitlines()[0], "<|im_start|>system")
