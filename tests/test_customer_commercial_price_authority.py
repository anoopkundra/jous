from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import unittest
from uuid import uuid4

from jous_api.customer_commercial_price_authority import (
    CommercialAuthorityKind, CommercialEvidenceType, CustomerCommercialPriceVersion,
    PriceAuthorityError, PriceAuthorityEvent, PriceEventKind, PriceIdentity,
    select_price_version, validate_price_for_dispatch,
)

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ORG, PROJECT = str(uuid4()), str(uuid4())


def version(*, project_id=None, supply="CUSTOMER_AUTHORIZED", authority_id=None,
            version_number=1, effective_from=None, valid_until=None, evidence_type=None, **changes):
    kind = (CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS if supply == "CUSTOMER_AUTHORIZED"
            else CommercialAuthorityKind.JOUS_CUSTOMER_OFFER)
    default_evidence = (CommercialEvidenceType.CUSTOMER_ACCOUNT_TERMS if supply == "CUSTOMER_AUTHORIZED"
                       else CommercialEvidenceType.JOUS_APPROVED_OFFER)
    values = dict(
        identity=PriceIdentity(authority_id or str(uuid4()), version_number, ORG, project_id,
            "jous.text.general.v1", 1, "supplier-a", "route-a", 1, supply, kind),
        service_tier="standard", billing_basis="token_linear_customer_price_v1", currency="USD",
        input_rate_per_million=Decimal("2.000000000000"),
        output_rate_per_million=Decimal("10.000000000000"),
        cached_input_rate_per_million=Decimal("0.100000000000"), request_fee_usd=Decimal("0.0005"),
        request_fee_applicable=True, fee_basis_verified=True, source_id="reviewed-source-v1",
        source_version="1", evidence_reference="evidence-ref", evidence_digest="a" * 64,
        evidence_type=evidence_type or default_evidence, approved=True, approved_by="admin-1",
        approved_at=NOW - timedelta(days=1), effective_from=effective_from or NOW - timedelta(hours=1),
        valid_until=valid_until, created_at=NOW - timedelta(days=1),
    )
    values.update(changes)
    return CustomerCommercialPriceVersion(**values)


class CustomerCommercialPriceAuthorityTests(unittest.TestCase):
    def select(self, versions, **changes):
        args = dict(organization_id=ORG, project_id=PROJECT, logical_model_id="jous.text.general.v1",
            logical_model_version=1, supplier_id="supplier-a", route_id="route-a", route_version=1,
            supply_authority="CUSTOMER_AUTHORIZED", service_tier="standard", at=NOW)
        args.update(changes)
        return select_price_version(versions, **args)

    def test_exact_decimal_cepc_and_cached_input_is_conservative(self):
        p = version()
        self.assertEqual(p.cepc(1000, 1000), Decimal("0.0125"))
        p_no_cache = version(cached_input_rate_per_million=Decimal("0"))
        self.assertEqual(p.cepc(1000, 1000), p_no_cache.cepc(1000, 1000))
        with self.assertRaises(PriceAuthorityError):
            p.cepc(1.0, 2)

    def test_fee_must_be_verified_and_exact(self):
        with self.assertRaises(PriceAuthorityError):
            version(fee_basis_verified=False)
        with self.assertRaises(PriceAuthorityError):
            version(input_rate_per_million=1.0)

    def test_public_reference_alone_is_not_customer_price_authority(self):
        with self.assertRaises(PriceAuthorityError):
            version(evidence_type=CommercialEvidenceType.PUBLIC_REFERENCE_ONLY)

    def test_customer_terms_and_jous_offer_are_distinct(self):
        direct = version()
        jous = version(supply="JOUS_QUALIFIED")
        self.assertNotEqual(direct.identity.authority_kind, jous.identity.authority_kind)
        self.assertNotEqual(direct.identity.supply_authority, jous.identity.supply_authority)
        with self.assertRaises(PriceAuthorityError):
            version(supply="JOUS_QUALIFIED", evidence_type=CommercialEvidenceType.CUSTOMER_ACCOUNT_TERMS)

    def test_scope_binding_and_project_precedence(self):
        org = version(authority_id="org", input_rate_per_million=Decimal("5"))
        proj = version(authority_id="project", project_id=PROJECT, input_rate_per_million=Decimal("2"))
        self.assertEqual(self.select([org, proj]).identity.authority_id, "project")
        self.assertEqual(self.select([org], project_id="other-project").identity.authority_id, "org")
        with self.assertRaises(PriceAuthorityError):
            self.select([org], organization_id="other-org")

    def test_equal_scope_ambiguity_fails_closed(self):
        a, b = version(authority_id="a"), version(authority_id="b")
        with self.assertRaises(PriceAuthorityError):
            self.select([a, b])

    def test_model_supplier_route_and_supply_authority_are_bound(self):
        p = version()
        for kwargs in ({"logical_model_id": "other"}, {"logical_model_version": 2},
                       {"supplier_id": "other"}, {"route_id": "other"}, {"route_version": 2}):
            with self.subTest(kwargs=kwargs), self.assertRaises(PriceAuthorityError):
                self.select([p], **kwargs)
        with self.assertRaises(PriceAuthorityError):
            self.select([p], supply_authority="JOUS_QUALIFIED")

    def test_only_usd_linear_supported(self):
        for change in ({"currency": "EUR"}, {"billing_basis": "volume_tier_v1"}):
            with self.subTest(change=change), self.assertRaises(PriceAuthorityError):
                version(**change)

    def test_effective_interval_and_approval_are_required(self):
        with self.assertRaises(PriceAuthorityError):
            version(approved=False)
        with self.assertRaises(PriceAuthorityError):
            self.select([version(effective_from=NOW + timedelta(days=1))])
        expired = version(valid_until=NOW - timedelta(seconds=1))
        with self.assertRaises(PriceAuthorityError):
            self.select([expired])

    def test_digest_is_deterministic_and_binds_schedule(self):
        p = version(authority_id="stable")
        self.assertEqual(p.authority_digest, version(authority_id="stable").authority_digest)
        with self.assertRaises(PriceAuthorityError):
            replace(p, authority_digest="b" * 64)
        with self.assertRaises(FrozenInstanceError):
            p.service_tier = "other"

    def test_new_version_does_not_invalidate_old_without_event(self):
        old = version(authority_id="schedule", version_number=1)
        new = version(authority_id="schedule", version_number=2, effective_from=NOW)
        self.assertIs(self.select([old, new], at=NOW - timedelta(minutes=1)), old)

    def test_supersession_blocks_new_selection_but_honors_prior_decision(self):
        old = version(authority_id="schedule", version_number=1, valid_until=NOW + timedelta(days=3))
        new = version(authority_id="schedule", version_number=2, effective_from=NOW)
        event = PriceAuthorityEvent("event", PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION,
            "schedule", 1, old.authority_digest, NOW - timedelta(minutes=1), "supersession", "b" * 64,
            "schedule", 2, new.authority_digest, NOW, NOW + timedelta(days=1))
        self.assertIs(self.select([old, new], at=NOW - timedelta(seconds=1), events=[event]), old)
        self.assertIs(self.select([old, new], at=NOW, events=[event]), new)
        validate_price_for_dispatch(old, at=NOW + timedelta(hours=1), events=[event],
                                    selected_at=NOW - timedelta(seconds=1), versions=[old, new])
        with self.assertRaises(PriceAuthorityError):
            validate_price_for_dispatch(old, at=NOW + timedelta(days=2), events=[event],
                                        selected_at=NOW - timedelta(seconds=1), versions=[old, new])

    def test_supersession_with_missing_or_mismatched_replacement_fails_closed(self):
        old = version(authority_id="schedule", version_number=1)
        replacement = version(authority_id="schedule", version_number=2, effective_from=NOW)
        event = PriceAuthorityEvent("event", PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION,
            "schedule", 1, old.authority_digest, NOW - timedelta(minutes=1), "supersession", "b" * 64,
            "schedule", 2, replacement.authority_digest, NOW, NOW + timedelta(days=1))
        with self.assertRaises(PriceAuthorityError):
            self.select([old], at=NOW, events=[event])
        changed = version(authority_id="schedule", version_number=2, effective_from=NOW)
        changed = replace(changed, identity=replace(changed.identity, route_id="different-route"),
                          authority_digest=None)
        with self.assertRaises(PriceAuthorityError):
            self.select([old, changed], at=NOW, events=[event])

    def test_honor_deadline_must_not_exceed_original_validity(self):
        old = version(authority_id="schedule", version_number=1, valid_until=NOW + timedelta(hours=1))
        new = version(authority_id="schedule", version_number=2, effective_from=NOW)
        event = PriceAuthorityEvent("event", PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION,
            "schedule", 1, old.authority_digest, NOW, "supersession", "b" * 64,
            "schedule", 2, new.authority_digest, NOW, NOW + timedelta(hours=2))
        with self.assertRaises(PriceAuthorityError):
            validate_price_for_dispatch(old, at=NOW, events=[event], selected_at=NOW - timedelta(seconds=1),
                                        versions=[old, new])

    def test_revocation_immediately_denies_without_fallback(self):
        p = version()
        revoke = PriceAuthorityEvent("revoke", PriceEventKind.REVOKED, p.identity.authority_id,
            p.identity.version, p.authority_digest, NOW, "withdrawal", "d" * 64)
        with self.assertRaises(PriceAuthorityError):
            self.select([p], events=[revoke])
        with self.assertRaises(PriceAuthorityError):
            validate_price_for_dispatch(p, at=NOW, events=[revoke], selected_at=NOW - timedelta(seconds=1))

    def test_migration_encodes_distinct_cepc_binding_and_no_runtime_writes(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        self.assertIn('revision = "0018_customer_commercial_price_authority"', migration)
        self.assertIn('down_revision = "0017_processor_cached_input_acl"', migration)
        for sql in ("ENABLE ROW LEVEL SECURITY", "FORCE ROW LEVEL SECURITY", "REVOKE ALL ON TABLE",
                    "GRANT SELECT (", "GRANT INSERT (customer_price_authority_id", "ck_route_decisions_customer_price_binding"):
            self.assertIn(sql, migration)
        self.assertNotIn("ADD COLUMN estimated_cost_usd", migration)
        self.assertNotIn("GRANT INSERT ON public.customer_commercial_price_versions", migration)
        self.assertNotIn("jous_economic_processor", migration.split("GRANT SELECT (authority_id", 1)[-1].split("CREATE FUNCTION", 1)[0])

    def test_route_decision_binding_is_nullable_atomic_immutable_and_separate(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        self.assertIn("customer_price_authority_id uuid NULL", migration)
        self.assertIn("customer_price_authority_version integer NULL", migration)
        self.assertIn("customer_price_authority_digest bytea NULL", migration)
        self.assertIn("customer_effective_cost_usd numeric(38,18) NULL", migration)
        self.assertIn("fk_route_decisions_customer_price", migration)
        self.assertIn("RouteDecision customer price binding is immutable", migration)
        self.assertIn("NEW.decision_snapshot::jsonb -> 'auto_continuity'", migration)
        self.assertIn("member->>'supply_authority'", migration)
        self.assertNotIn("ADD COLUMN estimated_cost_usd", migration)
        self.assertNotIn("DROP COLUMN estimated_cost_usd", migration)

    def test_cepc_route_decision_requires_canonical_auto_envelope_and_member(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        guard = migration.split("CREATE FUNCTION public.validate_route_decision_customer_price()", 1)[1].split("$function$\"\"\"", 1)[0]
        self.assertLess(guard.index("IF NEW.customer_price_authority_id IS NULL THEN RETURN NEW"),
                        guard.index("envelope := NEW.decision_snapshot"))
        for fragment in (
            "jsonb_typeof(envelope) IS DISTINCT FROM 'object'",
            "envelope->>'selection_mode' IS DISTINCT FROM 'AUTO'",
            "envelope->>'envelope_version' IS DISTINCT FROM '1'",
            "jsonb_typeof(envelope->'member') IS DISTINCT FROM 'object'",
            "jsonb_object_length(member)<>19",
            "CEPC RouteDecision requires canonical AUTO continuity evidence",
            "CEPC RouteDecision AUTO member evidence is malformed",
        ):
            self.assertIn(fragment, guard)

    def test_cepc_authority_must_match_every_overlapping_auto_member_identity(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        guard = migration.split("CREATE FUNCTION public.validate_route_decision_customer_price()", 1)[1].split("$function$\"\"\"", 1)[0]
        for fragment in (
            "member->>'organization_id' IS DISTINCT FROM NEW.organization_id::text",
            "member->>'project_id' IS DISTINCT FROM NEW.project_id::text",
            "member->>'logical_model_id' IS DISTINCT FROM NEW.logical_model_id",
            "envelope->>'logical_model_version')::integer IS DISTINCT FROM NEW.logical_model_version",
            "member->>'supplier_id' IS DISTINCT FROM p.supplier_id",
            "member->>'route_id' IS DISTINCT FROM p.route_id",
            "member->>'route_version')::integer IS DISTINCT FROM p.route_version",
            "member->>'supply_authority' IS DISTINCT FROM p.supply_authority",
            "p.route_id IS DISTINCT FROM NEW.selected_route_id",
            "p.route_version IS DISTINCT FROM NEW.selected_route_version",
            "p.service_tier IS DISTINCT FROM NEW.service_tier",
            "AND authority_version=NEW.customer_price_authority_version AND authority_digest=NEW.customer_price_authority_digest",
        ):
            self.assertIn(fragment, guard)

    def test_commercial_price_cannot_create_auto_permission_and_legacy_null_decision_is_compatible(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        guard = migration.split("CREATE FUNCTION public.validate_route_decision_customer_price()", 1)[1].split("$function$\"\"\"", 1)[0]
        binding = migration.split("ck_route_decisions_customer_price_binding CHECK", 1)[1].split("\"", 1)[0]
        self.assertIn("customer_price_authority_id IS NULL AND customer_price_authority_version IS NULL", binding)
        self.assertIn("customer_price_authority_digest IS NULL AND customer_effective_cost_usd IS NULL", binding)
        self.assertIn("IF NEW.customer_price_authority_id IS NULL THEN RETURN NEW", guard)
        self.assertIn("member->>'supplier_id' IS DISTINCT FROM p.supplier_id", guard)
        self.assertIn("member->>'supply_authority' IS DISTINCT FROM p.supply_authority", guard)
        self.assertIn("CEPC RouteDecision requires canonical AUTO continuity evidence", guard)

    def test_authority_tables_are_read_only_for_runtime_and_unavailable_to_public_roles(self):
        migration = (Path(__file__).resolve().parents[1] / "services/api/migrations/versions/0018_customer_commercial_price_authority.py").read_text()
        for role in ("PUBLIC", "anon", "authenticated", "service_role", "jous_runtime", "jous_security_reader", "jous_economic_processor"):
            self.assertIn(role, migration)
        self.assertIn("customer_commercial_price_versions_immutable", migration)
        self.assertIn("customer_commercial_price_events_immutable", migration)
        self.assertIn("uq_customer_price_single_supersession", migration)
        self.assertIn("uq_customer_price_single_revocation", migration)
        self.assertNotIn("GRANT UPDATE ON public.customer_commercial_price_versions", migration)
        self.assertNotIn("GRANT DELETE ON public.customer_commercial_price_events", migration)

    def test_authority_foundation_does_not_rank_or_dispatch_routes(self):
        source = (Path(__file__).resolve().parents[1] / "services/api/src/jous_api/customer_commercial_price_authority.py").read_text()
        self.assertNotIn("decide_routes", source)
        self.assertNotIn("ServerRouteSelector", source)
        self.assertNotIn("from .credential", source)
        self.assertNotIn("httpx", source)
        self.assertNotIn("requests", source)


if __name__ == "__main__":
    unittest.main()
