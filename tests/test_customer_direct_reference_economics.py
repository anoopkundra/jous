"""Offline contract tests for the narrow OpenAI CUSTOMER_DIRECT economics slice."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from pathlib import Path
import unittest
from types import SimpleNamespace
from uuid import uuid4

from jous_api.economic_dispatch_authorization import (
    DispatchAuthorization, _AUTHORIZE_CUSTOMER_DIRECT_SQL, _AUTHORIZE_SQL,
    CustomerDirectDispatchAuthorizationRequest, _valid_customer_direct_request,
)
from jous_api.openai_route_qualification import (
    OPENAI_ROUTE_QUALIFICATION, openai_reference_pricing_is_qualified,
    qualify_customer_direct_candidate,
)
from jous_api.route_economics import ContractError, LogicalModelVersion, PricingVersion, evaluate_route
from jous_api.route_economics_validation import EXPECTED_CONSTRAINTS, _customer_direct_pricing_check_asts
from jous_api.task_context import canonical


NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def published_pricing(**changes):
    values = dict(
        pricing_version_id="openai-reference-v1",
        route_id=OPENAI_ROUTE_QUALIFICATION.route_id, route_version=1,
        service_tier="standard", currency="USD",
        input_price_per_1m=Decimal("2.000000000000"),
        cached_input_price_per_1m=Decimal("0.100000000000"),
        output_price_per_1m=Decimal("10.000000000000"),
        provider_request_fee=None, gateway_request_fee=None,
        fee_basis_verified=True, source_type="provider_published",
        source_evidence_id="official-openai-pricing-review-v1",
        reviewed_at=NOW - timedelta(days=1), effective_from=NOW - timedelta(days=1),
        valid_until=NOW + timedelta(days=30), status="approved",
        billing_basis="openai_input_cached_output_reference_v1",
        provider_fee_applicable=False, gateway_fee_applicable=False,
    )
    values.update(changes)
    return PricingVersion(**values)


def openai_evidence(*, org_id, connection, grant, pricing):
    request_digest = hashlib.sha256(b"server-canonical-request").hexdigest()
    context_digest = hashlib.sha256(b"server-context").hexdigest()
    evidence = {
        "schema_version": 1,
        "authority_type": "PROVIDER_COUNT",
        "authority_id": "openai_responses_input_count",
        "authority_version": 1,
        "compatibility": {
            "provider_id": "openai",
            "provider_model_id": "gpt-6.2-sol",
            "logical_capability": "jous.text.general.v1",
            "route_id": OPENAI_ROUTE_QUALIFICATION.route_id,
            "route_version": 1,
        },
        "context_sha256": context_digest,
        "context_bound": {"value": 42, "unit": "input_tokens"},
        "evidence_provenance": {
            "operation": "OPENAI_INPUT_COUNT",
            "provider_count": 42,
            "connection_id": str(connection.id),
            "credential_version": connection.credential_version,
            "transmission_authorization_id": str(grant.id),
            "transmission_authorization_version": grant.authorization_version,
            "verification_status": "VERIFIED",
            "request_sha256": request_digest,
        },
    }
    evidence["evidence_sha256"] = hashlib.sha256(canonical(evidence)).hexdigest()
    return evidence


class OpenAICustomerDirectQualificationTests(unittest.TestCase):
    def setUp(self):
        self.org = uuid4()
        self.connection = SimpleNamespace(
            id=uuid4(), organization_id=self.org, provider_id="openai",
            authorization_type="API_KEY", status="ACTIVE", credential_version=3,
        )
        self.grant = SimpleNamespace(
            id=uuid4(), organization_id=self.org, connection_id=self.connection.id,
            provider_id="openai", authorization_version=4, revoked_at=None,
            policy_version="jous.openai.data-transmission.v1",
            purposes=frozenset({"OPENAI_INPUT_COUNT"}),
        )
        self.pricing = published_pricing()
        self.evidence = openai_evidence(
            org_id=self.org, connection=self.connection, grant=self.grant, pricing=self.pricing)

    def qualify(self, **changes):
        values = dict(organization_id=self.org, connections=[self.connection], grant=self.grant,
                      pricing=self.pricing, admission_evidence=self.evidence, at=NOW)
        values.update(changes)
        return qualify_customer_direct_candidate(**values)

    def test_route_contract_pins_distinct_jous_capability_and_provider_model(self):
        route = OPENAI_ROUTE_QUALIFICATION
        self.assertEqual(route.logical_capability, "jous.text.general.v1")
        self.assertEqual(route.provider_id, "openai")
        self.assertEqual(route.provider_model_id, "gpt-6.2-sol")
        self.assertEqual(route.route_id, "openai.gpt-6-2-sol.customer-direct.v1")
        self.assertEqual((route.context_capacity, route.output_allowance, route.maximum_input_count),
                         (32768, 1024, 31744))
        route.assert_runtime_gated()
        self.assertTrue(route.dispatchable)

    def test_only_exact_active_effective_published_pricing_qualifies(self):
        self.assertTrue(openai_reference_pricing_is_qualified(self.pricing, at=NOW))
        for changed in (
            {"input_price_per_1m": Decimal("3")},
            {"cached_input_price_per_1m": Decimal("0.2")},
            {"output_price_per_1m": Decimal("11")},
            {"status": "pending"},
            {"revoked": True},
        ):
            with self.subTest(changed=changed):
                self.assertFalse(openai_reference_pricing_is_qualified(
                    replace(self.pricing, **changed), at=NOW))
        with self.assertRaises(ContractError):
            replace(self.pricing, source_type="manual_review")

    def test_candidate_binding_requires_one_connection_grant_evidence_and_price(self):
        result = self.qualify()
        self.assertEqual(result.cost_bearer, "CUSTOMER_DIRECT")
        self.assertEqual(result.account_owner, "CUSTOMER")
        self.assertIsNone(result.supplier_payable)
        self.assertIsNone(result.jous_supplier_accrual)
        self.assertEqual(result.credential_version, 3)
        self.assertEqual(result.pricing_version_id, self.pricing.pricing_version_id)
        self.assertFalse(result.dispatchable)

    def test_ambiguous_inactive_cross_tenant_or_unpriced_binding_denies(self):
        with self.assertRaises(ValueError):
            self.qualify(connections=[self.connection, self.connection])
        with self.assertRaises(ValueError):
            self.qualify(connections=[SimpleNamespace(**{**vars(self.connection), "status": "REVOKED"})])
        with self.assertRaises(ValueError):
            self.qualify(connections=[SimpleNamespace(**{**vars(self.connection), "organization_id": uuid4()})])
        revoked = SimpleNamespace(**{**vars(self.grant), "revoked_at": NOW})
        with self.assertRaises(ValueError):
            self.qualify(grant=revoked)
        wrong_purpose = SimpleNamespace(**{**vars(self.grant),
                                           "purposes": frozenset({"OPENAI_RESPONSES_EXECUTION"})})
        with self.assertRaises(ValueError):
            self.qualify(grant=wrong_purpose)

    def test_evidence_mutation_and_connection_or_version_substitution_deny(self):
        mutated = dict(self.evidence)
        mutated["compatibility"] = {**mutated["compatibility"], "provider_model_id": "other-model"}
        with self.assertRaises(ValueError):
            self.qualify(admission_evidence=mutated)
        other_connection = SimpleNamespace(**{**vars(self.connection), "id": uuid4()})
        with self.assertRaises(ValueError):
            self.qualify(connections=[other_connection])
        with self.assertRaises(ValueError):
            self.qualify(connections=[SimpleNamespace(**{**vars(self.connection), "credential_version": 4})])

    def test_route_candidate_has_exact_published_reference_pricing_and_exact_dispatch_registration(self):
        route = OPENAI_ROUTE_QUALIFICATION.route_version_contract()
        model = LogicalModelVersion(
            logical_model_id="jous.text.general.v1", version=1, display_name="Jous text",
            model_authority_id="jous.text.general.v1", required_capabilities=("text_generation",),
            context_capacity=32768, max_output_allowance=1024, status="approved")
        result = evaluate_route(route, model, decision_time=NOW, input_token_bound=31744,
                                output_allowance=1024, pricing=self.pricing)
        self.assertTrue(result.economic_eligible)
        self.assertTrue(result.operational_eligible)
        self.assertTrue(result.eligible)
        self.assertEqual(result.pricing_version_id, self.pricing.pricing_version_id)
        # Cached usage is unknown before execution, so the upper-bound estimate
        # uses the ordinary input price without claiming a cached discount.
        self.assertEqual(result.estimated_cost, Decimal("0.073728"))
        from jous_supply.registry import resolve, OPENAI_CUSTOMER_DIRECT_ROUTE, require_real_eligibility
        from jous_api.supplier_dispatch import AdapterRegistration, SupplierAdapterRegistry
        self.assertEqual(resolve("jous.text.general.v1", OPENAI_ROUTE_QUALIFICATION.route_id),
                         OPENAI_CUSTOMER_DIRECT_ROUTE)
        from jous_supply.openai_responses import OpenAIResponsesAdapter
        adapter = OpenAIResponsesAdapter(transport=object())
        registry = SupplierAdapterRegistry((AdapterRegistration(
            OPENAI_CUSTOMER_DIRECT_ROUTE.route_id,
            OPENAI_CUSTOMER_DIRECT_ROUTE.supplier_id,
            OPENAI_CUSTOMER_DIRECT_ROUTE.underlying_provider, adapter),))
        self.assertIs(registry.resolve(OPENAI_CUSTOMER_DIRECT_ROUTE), adapter)
        require_real_eligibility(OPENAI_CUSTOMER_DIRECT_ROUTE)
        self.assertTrue(OPENAI_ROUTE_QUALIFICATION.dispatchable)


class CustomerDirectE1CAndMigrationTests(unittest.TestCase):
    def test_customer_direct_e1c_is_additive_and_binds_all_safe_authority(self):
        jous_sql = str(_AUTHORIZE_SQL)
        direct_sql = str(_AUTHORIZE_CUSTOMER_DIRECT_SQL)
        self.assertIn("a.account_owner='JOUS'", jous_sql)
        self.assertIn("a.cost_bearer='JOUS_BORNE'", jous_sql)
        self.assertIn("a.account_owner='CUSTOMER'", direct_sql)
        self.assertIn("a.cost_bearer='CUSTOMER_DIRECT'", direct_sql)
        for required in (
            "c.organization_id=t.organization_id", "c.provider_id='openai'",
            "c.authorization_type='API_KEY'", "c.status='ACTIVE'",
            "c.credential_version=:credential_version", "x.allow_input_count",
            "x.allow_responses_execution",
            "x.revoked_at IS NULL", "d.selected_route_id='openai.gpt-6-2-sol.customer-direct.v1'",
            "d.logical_model_id='jous.text.general.v1'", "p.cached_input_price_per_1m=0.100000000000",
            "t.token_bound_evidence->>'request_sha256'=encode(:request_sha256,'hex')",
            "t.context_sha256=:context_sha256",
            "t.dispatch_deadline_at > pg_catalog.statement_timestamp()",
        ):
            self.assertIn(required, direct_sql)
        self.assertNotIn("t.request_sha256=:request_sha256", direct_sql)
        denied = DispatchAuthorization(False, "customer_direct_denied", None,
                                       "openai.gpt-6-2-sol.customer-direct.v1", 1,
                                       "openai", "openai")
        with self.assertRaises(ValueError):
            denied.resolver_binding()

    def test_customer_direct_request_is_strict_and_dispatch_result_cannot_resolve_secret(self):
        values = dict(
            task_id=uuid4(), organization_id=uuid4(), project_id=uuid4(), actor_user_id=uuid4(),
            dispatch_claim_id=uuid4(), funding_authority_id=uuid4(), funding_authority_version=1,
            funding_authority_digest=b"f" * 32,
            route_id="openai.gpt-6-2-sol.customer-direct.v1", route_version=1,
            provider_connection_id=uuid4(), credential_version=3,
            transmission_authorization_id=uuid4(), transmission_authorization_version=2,
            pricing_version_id="openai-price-v1", request_sha256=b"r" * 32,
            context_sha256=b"c" * 32, admission_evidence_sha256=b"a" * 32,
        )
        request = CustomerDirectDispatchAuthorizationRequest(**values)
        self.assertTrue(_valid_customer_direct_request(request))
        self.assertFalse(_valid_customer_direct_request(
            replace(request, route_id="another-route")))
        self.assertFalse(_valid_customer_direct_request(
            replace(request, credential_version=0)))
        self.assertFalse(_valid_customer_direct_request(
            replace(request, admission_evidence_sha256=b"short")))

    def test_migration_is_additive_and_processor_reads_only_safe_metadata(self):
        path = ROOT / "services/api/migrations/versions/0016_customer_direct_reference_pricing.py"
        source = path.read_text(encoding="utf-8")
        self.assertIn('revision = "0016_customer_direct_pricing"', source)
        self.assertIn('down_revision = "0015_openai_data_transmission"', source)
        self.assertIn("ADD COLUMN cached_input_price_per_1m numeric(20,12)", source)
        self.assertIn("openai_input_cached_output_reference_v1", source)
        self.assertIn("input_price_per_1m=2.000000000000", source)
        self.assertIn("cached_input_price_per_1m=0.100000000000", source)
        self.assertIn("output_price_per_1m=10.000000000000", source)
        self.assertIn("provider_published", source)
        self.assertIn("allow_input_count", source)
        self.assertNotIn("secret_handle", source)
        self.assertNotIn("secret_resource", source)
        self.assertNotIn("INSERT INTO public.route_pricing_versions", source)
        self.assertNotIn("SECURITY DEFINER", source.upper())
        self.assertNotIn("ck_route_pricing_cached_reference",
                         EXPECTED_CONSTRAINTS["route_pricing_versions"])
        self.assertEqual(set(_customer_direct_pricing_check_asts()), {
            ("route_pricing_versions", "ck_route_pricing_billing"),
            ("route_pricing_versions", "ck_route_pricing_cached_reference"),
        })


if __name__ == "__main__":
    unittest.main()
