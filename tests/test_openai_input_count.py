import copy
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx

from jous_api.admission_authority import qwen_evidence
from jous_api.openai_input_count import (
    OPENAI_AUTHORITY_ID, OPENAI_COUNT_OPERATION, OPENAI_COUNT_URL,
    OpenAIInputCountAdmissionAuthority, OpenAIInputCountPreflightAuthorizer,
    OpenAIInputCountRoute, OpenAIResponsesInputCountHTTPClient,
    OpenAIResponsesTextRequest, verify_openai_input_count_evidence,
)
from jous_supply.registry import HF_ROUTE
from jous_api.openai_route_qualification import (
    CustomerDirectQualificationBinding, OPENAI_ROUTE_QUALIFICATION,
)

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
MODEL = "openai-model-test-only"
ROUTE = OpenAIInputCountRoute(
    route_id="test-only-openai-route", route_version=1,
    logical_capability="jous.text.general.v1", logical_model_id="jous.text.general.v1",
    provider_model_id=MODEL,
    logical_model_version=1, provider_id="openai",
    request_format_id="responses-system-user-text-v1",
    admission_version="test-only-v1", context_capacity=8192, output_allowance=512,
)


class FakeResolver:
    def __init__(self, secret="JOUS_TEST_SECRET_DO_NOT_USE_OPENAI"):
        self.secret = secret
        self.calls = []

    async def resolve_for_openai_input_count(self, authorization, *, connection, now):
        self.calls.append((authorization, connection, now))
        if (authorization.operation != OPENAI_COUNT_OPERATION or connection.status != "ACTIVE"
                or connection.organization_id != authorization.organization_id
                or connection.id != authorization.connection_id
                or connection.credential_version != authorization.credential_version):
            raise ValueError("OpenAI input-count preflight denied")
        return self.secret


class FakeCountClient:
    def __init__(self, result=19, error=None):
        self.result, self.error, self.calls = result, error, []

    async def count(self, request, *, credential):
        self.calls.append((request, credential))
        if self.error:
            raise self.error
        return self.result


class OpenAIInputCountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.organization_id = uuid4()
        self.connection = SimpleNamespace(
            id=uuid4(), organization_id=self.organization_id, provider_id="openai",
            authorization_type="API_KEY", status="ACTIVE", credential_version=3,
        )
        self.context_sha = b"c" * 32
        self.request = OpenAIResponsesTextRequest(MODEL, "server system", "customer input", 512)
        self.transmission = SimpleNamespace(
            id=uuid4(), organization_id=self.organization_id, connection_id=self.connection.id,
            provider_id="openai", authorization_version=1,
            policy_version="jous.openai.data-transmission.v1",
            purposes=frozenset({"OPENAI_INPUT_COUNT"}), revoked_at=None)
        self.authorizer = OpenAIInputCountPreflightAuthorizer(b"k" * 32)
        self.grant = self.authorizer.issue(
            organization_id=self.organization_id, connection=self.connection,
            request=self.request, route=ROUTE, transmission_authorization=self.transmission,
            context_sha256=self.context_sha, now=NOW)
        self.resolver = FakeResolver()
        self.client = FakeCountClient()
        self.authority = OpenAIInputCountAdmissionAuthority(
            client=self.client, credential_resolver=self.resolver,
            preflight_authorizer=self.authorizer, clock=lambda: NOW)

    def changed_connection(self, **changes):
        values = vars(self.connection).copy()
        values.update(changes)
        return SimpleNamespace(**values)

    async def test_valid_count_yields_separate_verified_typed_evidence(self):
        result = await self.authority.admit(
            organization_id=self.organization_id, connection=self.connection,
            authorization=self.grant, transmission_authorization=self.transmission,
            request=self.request, route=ROUTE,
            context_sha256=self.context_sha)
        self.assertEqual(result.context_admission.value, 19)
        self.assertEqual(result.context_admission.unit, "input_tokens")
        self.assertEqual(result.context_admission.status, "VERIFIED")
        self.assertEqual(result.economic_quantity.value, 19)
        self.assertEqual(result.economic_quantity.unit, "input_tokens")
        self.assertEqual(result.economic_quantity.status, "VERIFIED")
        self.assertIsNot(result.context_admission, result.economic_quantity)
        self.assertEqual(result.generic_evidence["authority_id"], OPENAI_AUTHORITY_ID)
        compatibility = result.generic_evidence["compatibility"]
        self.assertEqual(compatibility["logical_capability"], "jous.text.general.v1")
        self.assertEqual(compatibility["logical_model_id"], "jous.text.general.v1")
        self.assertEqual(compatibility["provider_model_id"], MODEL)
        self.assertEqual(result.persistence_evidence["model_id"], MODEL)
        self.assertEqual(result.generic_evidence["authority_type"], "PROVIDER_COUNT")
        self.assertNotIn("qwen", json.dumps(result.generic_evidence).lower())
        self.assertIsNone(result.persistence_evidence.get("tokenizer_manifest_sha256"))
        self.assertEqual(result.generic_evidence_sha256.hex(), result.generic_evidence["evidence_sha256"])
        self.assertEqual(self.client.calls[0][1], self.resolver.secret)
        self.assertEqual(self.request.canonical_bytes(), result.count_request.canonical_bytes())
        count_body = json.loads(self.request.canonical_bytes())
        response_body = self.request.responses_payload()
        self.assertNotIn("max_output_tokens", count_body)
        self.assertEqual(response_body["input"], count_body["input"])
        self.assertEqual(response_body["model"], count_body["model"])
        self.assertEqual(response_body["max_output_tokens"], self.request.max_output_tokens)
        self.assertEqual(self.resolver.calls[0][0].credential_version, 3)

    async def test_evidence_is_bound_to_model_route_request_context_and_preflight(self):
        result = await self.authority.admit(
            organization_id=self.organization_id, connection=self.connection,
            authorization=self.grant, transmission_authorization=self.transmission,
            request=self.request, route=ROUTE,
            context_sha256=self.context_sha)
        verified = verify_openai_input_count_evidence(
            evidence=result.generic_evidence, request=self.request, route=ROUTE,
            context_sha256=self.context_sha, authorization=self.grant,
            transmission_authorization=self.transmission,
            preflight_authorizer=self.authorizer, connection=self.connection,
            organization_id=self.organization_id, now=NOW)
        self.assertEqual(verified, result.generic_evidence)
        for changes in (
            {"request": replace(self.request, user="changed")},
            {"route": replace(ROUTE, route_id="other-test-route")},
            {"route": replace(ROUTE, logical_model_id="another-model")},
            {"context_sha256": b"x" * 32},
        ):
            values = {"request": self.request, "route": ROUTE, "context_sha256": self.context_sha}
            values.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify_openai_input_count_evidence(
                    evidence=result.generic_evidence, authorization=self.grant,
                    transmission_authorization=self.transmission,
                    preflight_authorizer=self.authorizer, connection=self.connection,
                    organization_id=self.organization_id, now=NOW, **values)
        bad = copy.deepcopy(result.generic_evidence)
        bad["evidence_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            verify_openai_input_count_evidence(
                evidence=bad, request=self.request, route=ROUTE, context_sha256=self.context_sha,
                authorization=self.grant, transmission_authorization=self.transmission,
                preflight_authorizer=self.authorizer,
                connection=self.connection, organization_id=self.organization_id, now=NOW)

    async def test_wrong_version_tenant_model_status_and_expiry_fail_before_count(self):
        cases = (
            (self.organization_id, self.changed_connection(credential_version=4), self.request, ROUTE, self.context_sha, NOW),
            (uuid4(), self.connection, self.request, ROUTE, self.context_sha, NOW),
            (self.organization_id, self.changed_connection(provider_id="openrouter"), self.request,
             ROUTE, self.context_sha, NOW),
            (self.organization_id, self.connection, replace(self.request, model_id="other"), ROUTE, self.context_sha, NOW),
            (self.organization_id, self.connection, self.request,
             replace(ROUTE, route_version=2), self.context_sha, NOW),
            (self.organization_id, self.connection, replace(self.request, max_output_tokens=513),
             ROUTE, self.context_sha, NOW),
            (self.organization_id, self.changed_connection(status="REVOKED"), self.request, ROUTE, self.context_sha, NOW),
            (self.organization_id, self.changed_connection(status="INVALID"), self.request, ROUTE, self.context_sha, NOW),
        )
        for org, connection, request, route, context, _now in cases:
            with self.subTest(org=org, connection=connection, request=request):
                with self.assertRaises(ValueError):
                    await self.authority.admit(organization_id=org, connection=connection,
                        authorization=self.grant, transmission_authorization=self.transmission,
                        request=request, route=route,
                        context_sha256=context)
        for connection, grant in (
            (self.changed_connection(id=uuid4()), self.transmission),
            (self.connection, SimpleNamespace(**(vars(self.transmission) | {"authorization_version": 2}))),
        ):
            with self.subTest(connection=connection, transmission=grant), self.assertRaises(ValueError):
                self.authorizer.verify(self.grant, organization_id=self.organization_id,
                    connection=connection, request=self.request,
                    transmission_authorization=grant, route=ROUTE,
                    context_sha256=self.context_sha, now=NOW)
        expired_authority = OpenAIInputCountAdmissionAuthority(
            client=self.client, credential_resolver=self.resolver,
            preflight_authorizer=self.authorizer,
            clock=lambda: NOW + timedelta(seconds=31))
        with self.assertRaises(ValueError):
            await expired_authority.admit(organization_id=self.organization_id,
                connection=self.connection, authorization=self.grant,
                transmission_authorization=self.transmission, request=self.request,
                route=ROUTE, context_sha256=self.context_sha)
        self.assertEqual(self.resolver.calls, [])
        self.assertEqual(self.client.calls, [])

    async def test_context_capacity_includes_separate_output_allowance(self):
        client = FakeCountClient(result=8000)
        authority = OpenAIInputCountAdmissionAuthority(
            client=client, credential_resolver=FakeResolver(),
            preflight_authorizer=self.authorizer, clock=lambda: NOW)
        with self.assertRaisesRegex(ValueError, "exceeds admitted context"):
            await authority.admit(organization_id=self.organization_id,
                connection=self.connection, authorization=self.grant,
                transmission_authorization=self.transmission, request=self.request,
                route=ROUTE, context_sha256=self.context_sha)

    async def test_count_failure_or_bad_count_never_returns_admission(self):
        for value in (-1, True, 1.5, None):
            client = FakeCountClient(result=value)
            authority = OpenAIInputCountAdmissionAuthority(
                client=client, credential_resolver=FakeResolver(),
                preflight_authorizer=self.authorizer, clock=lambda: NOW)
            with self.subTest(value=value), self.assertRaises(ValueError):
                await authority.admit(organization_id=self.organization_id,
                    connection=self.connection, authorization=self.grant,
                    transmission_authorization=self.transmission,
                    request=self.request, route=ROUTE, context_sha256=self.context_sha)
        failing = OpenAIInputCountAdmissionAuthority(
            client=FakeCountClient(error=RuntimeError("sensitive upstream text")),
            credential_resolver=FakeResolver(), preflight_authorizer=self.authorizer,
            clock=lambda: NOW)
        with self.assertRaisesRegex(RuntimeError, "OpenAI input count unavailable") as error:
            await failing.admit(organization_id=self.organization_id,
                connection=self.connection, authorization=self.grant,
                transmission_authorization=self.transmission, request=self.request,
                route=ROUTE, context_sha256=self.context_sha)
        self.assertNotIn("sensitive upstream text", str(error.exception))

        class FailingResolver:
            async def resolve_for_openai_input_count(self, *_args, **_kwargs):
                raise RuntimeError("JOUS_TEST_SECRET_DO_NOT_USE resolver detail")

        failing_resolver = OpenAIInputCountAdmissionAuthority(
            client=FakeCountClient(), credential_resolver=FailingResolver(),
            preflight_authorizer=self.authorizer, clock=lambda: NOW)
        with self.assertRaisesRegex(RuntimeError, "OpenAI input count unavailable") as error:
            await failing_resolver.admit(organization_id=self.organization_id,
                connection=self.connection, authorization=self.grant,
                transmission_authorization=self.transmission, request=self.request,
                route=ROUTE, context_sha256=self.context_sha)
        self.assertNotIn("JOUS_TEST_SECRET_DO_NOT_USE", str(error.exception))
        self.assertEqual(self.client.calls, [])
        self.assertNotIn("customer input", repr(self.request))
        self.assertNotIn("server system", repr(self.request))

    async def test_grant_is_count_only_and_resolver_has_no_generic_resolve(self):
        self.assertEqual(self.grant.operation, OPENAI_COUNT_OPERATION)
        self.assertFalse(hasattr(self.resolver, "resolve"))
        altered = replace(self.grant, operation="OPENAI_RESPONSES")
        with self.assertRaises(ValueError):
            self.authorizer.verify(altered, organization_id=self.organization_id,
                connection=self.connection, request=self.request,
                transmission_authorization=self.transmission, route=ROUTE,
                context_sha256=self.context_sha, now=NOW)
        self.assertEqual(self.client.calls, [])

    async def test_transmission_authority_is_purpose_version_and_tenant_bound(self):
        from jous_api.provider_data_transmission import require_transmission_authorization
        for changes in (
            {"purposes": frozenset({"OPENAI_RESPONSES_EXECUTION"})},
            {"organization_id": uuid4()},
            {"connection_id": uuid4()},
            {"revoked_at": NOW},
            {"policy_version": "unknown"},
        ):
            altered = SimpleNamespace(**(vars(self.transmission) | changes))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                require_transmission_authorization(altered, organization_id=self.organization_id,
                    connection=self.connection, purpose="OPENAI_INPUT_COUNT")
        execution_only = SimpleNamespace(**(vars(self.transmission) | {
            "purposes": frozenset({"OPENAI_RESPONSES_EXECUTION"})}))
        with self.assertRaises(ValueError):
            require_transmission_authorization(execution_only, organization_id=self.organization_id,
                connection=self.connection, purpose="OPENAI_INPUT_COUNT")
        both = SimpleNamespace(**(vars(self.transmission) | {
            "purposes": frozenset({"OPENAI_INPUT_COUNT", "OPENAI_RESPONSES_EXECUTION"})}))
        with self.assertRaises(ValueError):
            require_transmission_authorization(self.transmission, organization_id=self.organization_id,
                connection=self.connection, purpose="OPENAI_RESPONSES_EXECUTION")
        require_transmission_authorization(both, organization_id=self.organization_id,
            connection=self.connection, purpose="OPENAI_RESPONSES_EXECUTION")

    def test_production_route_is_qualified_but_permanently_non_dispatchable_here(self):
        route = OPENAI_ROUTE_QUALIFICATION
        self.assertEqual(route.logical_capability, "jous.text.general.v1")
        self.assertEqual(route.logical_model_id, "jous.text.general.v1")
        self.assertEqual(route.provider_model_id, "gpt-6.2-sol")
        self.assertEqual(route.context_capacity, 32768)
        self.assertEqual(route.output_allowance, 1024)
        self.assertEqual(route.maximum_input_count, 31744)
        self.assertEqual(route.economic_mode, "CUSTOMER_DIRECT")
        self.assertFalse(route.production_executable)
        self.assertFalse(route.real_execution_eligible)
        self.assertFalse(route.dispatchable)
        route.assert_non_dispatchable()
        from jous_supply.contracts import RouteUnavailable
        from jous_supply.registry import resolve
        with self.assertRaises(RouteUnavailable):
            resolve(route.logical_model_id, route.route_id)
        self.assertEqual(OPENAI_ROUTE_QUALIFICATION.input_count_route().logical_model_id,
                         "jous.text.general.v1")
        binding = CustomerDirectQualificationBinding(
            self.organization_id, route.route_id, route.route_version, route.logical_capability,
            self.connection.id, "openai", route.provider_model_id, "API_KEY", 3,
            self.transmission.id, 1, None, b"e" * 32, b"r" * 32, b"c" * 32)
        self.assertEqual(binding.cost_bearer, "CUSTOMER_DIRECT")
        self.assertEqual(binding.account_owner, "CUSTOMER")
        self.assertIsNone(binding.supplier_payable)
        self.assertIsNone(binding.jous_supplier_accrual)
        self.assertFalse(binding.economically_eligible)
        self.assertFalse(binding.dispatchable)
        with self.assertRaises(ValueError):
            replace(binding, credential_version=4, dispatchable=True)

    async def test_revoked_transmission_grant_denies_before_credential_resolution(self):
        revoked = SimpleNamespace(**(vars(self.transmission) | {"revoked_at": NOW}))
        with self.assertRaises(ValueError):
            await self.authority.admit(organization_id=self.organization_id,
                connection=self.connection, authorization=self.grant,
                transmission_authorization=revoked, request=self.request,
                route=ROUTE, context_sha256=self.context_sha)
        self.assertEqual(self.resolver.calls, [])
        self.assertEqual(self.client.calls, [])

    async def test_fake_http_transport_uses_fixed_tls_origin_and_strict_response(self):
        seen = []
        async def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"object": "response.input_tokens", "input_tokens": 7})
        transport = httpx.MockTransport(handler)
        client = OpenAIResponsesInputCountHTTPClient(transport=transport)
        self.assertEqual(await client.count(self.request, credential="JOUS_TEST_SECRET_DO_NOT_USE"), 7)
        self.assertEqual(str(seen[0].url), OPENAI_COUNT_URL)
        self.assertEqual(seen[0].headers["authorization"], "Bearer JOUS_TEST_SECRET_DO_NOT_USE")
        self.assertEqual(seen[0].content, self.request.canonical_bytes())

        async def malformed(_request):
            return httpx.Response(200, json={"object": "other", "input_tokens": -1})
        with self.assertRaisesRegex(RuntimeError, "OpenAI input count unavailable"):
            await OpenAIResponsesInputCountHTTPClient(
                transport=httpx.MockTransport(malformed)).count(self.request, credential="synthetic")

        async def error_with_sensitive_detail(_request):
            raise RuntimeError("JOUS_TEST_SECRET_DO_NOT_USE upstream body")
        with self.assertRaisesRegex(RuntimeError, "OpenAI input count unavailable") as error:
            await OpenAIResponsesInputCountHTTPClient(
                transport=httpx.MockTransport(error_with_sensitive_detail)).count(
                    self.request, credential="synthetic")
        self.assertNotIn("JOUS_TEST_SECRET_DO_NOT_USE", str(error.exception))

    def test_qwen_authority_contract_remains_unchanged(self):
        def counter(system, user):
            n = len((system + user).encode())
            return n, {"input_token_upper_bound": n}, b"m" * 32
        from jous_api.admission_authority import qwen_evidence
        result = qwen_evidence("system", "user", b"c" * 32, HF_ROUTE, counter)
        self.assertEqual(result.context_admission.authority_id, "hf_qwen3_tokenizer")
        self.assertEqual(result.generic_evidence["authority_type"], "LOCAL_TOKENIZER")


if __name__ == "__main__":
    unittest.main()
