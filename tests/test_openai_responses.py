"""Offline tests for the exact-route OpenAI Responses transport."""
import json
import unittest
from datetime import datetime, timezone

import httpx
from jous_supply.contracts import ExecutionRequest, ResolvedSupplierCredential
from jous_supply.openai_responses import (
    OPENAI_MODEL_ID, OPENAI_RESPONSES_URL, OPENAI_ROUTE_ID,
    OpenAIResponsesAdapter, normalize_response,
)
from jous_api.openai_responses_credentials import (
    OpenAIResponsesCredentialResolver, OpenAIResponsesExecutionAuthorization,
)
from uuid import uuid4
from types import SimpleNamespace


class OpenAIResponsesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.started = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.request = ExecutionRequest(
            "system text", "user text", self.started,
            route_id=OPENAI_ROUTE_ID, supplier_id="openai",
            supplier_native_model_id=OPENAI_MODEL_ID, underlying_provider="openai")
        self.credential = ResolvedSupplierCredential(
            "customer-provider-connection:abc:v2", "openai", "openai", "SYNTHETIC_SENTINEL")

    async def test_fixed_request_payload_and_usage_mapping(self):
        captured = {}

        async def handler(request):
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content)
            captured["authorization"] = request.headers["authorization"]
            return httpx.Response(200, headers={"x-request-id": "req_synthetic"}, json={
                "id": "resp_synthetic", "model": OPENAI_MODEL_ID, "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "answer"}]}],
                "usage": {"input_tokens": 12, "input_tokens_details": {"cached_tokens": 3},
                          "output_tokens": 4, "output_tokens_details": {"reasoning_tokens": 1},
                          "total_tokens": 16},
            })

        outcome = await OpenAIResponsesAdapter(transport=httpx.MockTransport(handler),
            clock=lambda: self.started).execute(self.request, self.credential)
        self.assertEqual(captured["url"], OPENAI_RESPONSES_URL)
        self.assertEqual(captured["authorization"], "Bearer SYNTHETIC_SENTINEL")
        self.assertEqual(captured["body"]["model"], OPENAI_MODEL_ID)
        self.assertEqual(captured["body"]["max_output_tokens"], 1024)
        self.assertIs(captured["body"]["store"], False)
        self.assertIs(captured["body"]["stream"], False)
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(outcome.response_text, "answer")
        self.assertEqual(outcome.provider_response_id, "resp_synthetic")
        self.assertEqual(outcome.provider_request_id, "req_synthetic")
        self.assertEqual(outcome.usage, {"input_tokens": 12, "cached_input_tokens": 3,
            "output_tokens": 4, "reasoning_tokens": 1, "total_tokens": 16})

    async def test_wrong_route_is_not_dispatched(self):
        called = False

        async def handler(request):
            nonlocal called
            called = True
            return httpx.Response(500)

        request = ExecutionRequest("s", "u", self.started, route_id="wrong",
            supplier_id="openai", supplier_native_model_id=OPENAI_MODEL_ID,
            underlying_provider="openai")
        outcome = await OpenAIResponsesAdapter(transport=httpx.MockTransport(handler),
            clock=lambda: self.started).execute(request, self.credential)
        self.assertEqual(outcome.error_code, "not_dispatched")
        self.assertFalse(called)

    async def test_cached_tokens_are_not_fabricated_and_inconsistent_usage_rejected(self):
        base = {"id": "resp", "model": OPENAI_MODEL_ID, "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                "usage": {"input_tokens": 4, "output_tokens": 2, "total_tokens": 6}}
        result = normalize_response(json.dumps(base).encode(), started=self.started,
                                    received=self.started)
        self.assertEqual(result.usage_status, "available")
        self.assertNotIn("cached_input_tokens", result.usage)
        base["usage"]["input_tokens_details"] = {"cached_tokens": 5}
        rejected = normalize_response(json.dumps(base).encode(), started=self.started,
                                      received=self.started)
        self.assertEqual(rejected.error_code, "malformed_response")

    async def test_rate_limit_is_sanitized_and_not_retried(self):
        calls = 0

        async def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(429, text="SYNTHETIC_SENTINEL upstream detail")

        outcome = await OpenAIResponsesAdapter(transport=httpx.MockTransport(handler),
            clock=lambda: self.started).execute(self.request, self.credential)
        self.assertEqual(calls, 1)
        self.assertEqual(outcome.error_code, "rate_limited")
        self.assertNotIn("SYNTHETIC_SENTINEL", repr(outcome))

    async def test_ambiguous_transport_failure_is_unknown(self):
        async def handler(request):
            raise httpx.ReadTimeout("SYNTHETIC_SENTINEL")

        outcome = await OpenAIResponsesAdapter(transport=httpx.MockTransport(handler),
            clock=lambda: self.started).execute(self.request, self.credential)
        self.assertEqual(outcome.status, "unknown")
        self.assertEqual(outcome.error_code, "transport_ambiguous")
        self.assertNotIn("SYNTHETIC_SENTINEL", repr(outcome))

    async def test_resolver_requires_exact_active_response_capability_and_version(self):
        now = self.started
        org, task, claim, connection_id, grant_id = (uuid4() for _ in range(5))
        authorization = OpenAIResponsesExecutionAuthorization(
            org, task, claim, connection_id, "openai", "API_KEY", 7, grant_id, 3,
            "jous.openai.data-transmission.v1", OPENAI_ROUTE_ID, 1, OPENAI_MODEL_ID,
            b"r" * 32, b"c" * 32, b"a" * 32,
            f"customer-provider-connection:{connection_id}:v7", issued_at=now,
            expires_at=now.replace(second=now.second + 10))

        class Authority:
            calls = []
            async def resolve_openai_responses_version(self, auth, handle, *, now):
                self.calls.append((auth.credential_version, handle))
                return "SYNTHETIC_SENTINEL"

        authority = Authority()
        resolver = OpenAIResponsesCredentialResolver(authority, clock=lambda: now)
        conn = SimpleNamespace(id=connection_id, organization_id=org, provider_id="openai",
            authorization_type="API_KEY", status="ACTIVE", credential_version=7, secret_handle=uuid4())
        resolved = await resolver.resolve_for_openai_responses(authorization, conn)
        self.assertEqual(resolved.secret, "SYNTHETIC_SENTINEL")
        self.assertEqual(authority.calls, [(7, conn.secret_handle)])
        with self.assertRaises(Exception):
            await resolver.resolve_for_openai_responses(authorization,
                SimpleNamespace(**{**vars(conn), "credential_version": 8}))


if __name__ == "__main__":
    unittest.main()
