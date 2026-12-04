"""Focused offline tests for AUTO decision and dispatch continuity."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import unittest

from jous_api.auto_dispatch_continuity import (
    AutoContinuityError, assert_final_dispatch_identity, build_auto_envelope,
    canonical_snapshot_with_auto, validate_dispatch_identity,
    validate_provenance, verify_snapshot_digest,
)
from jous_api.authorized_supply_universe import (
    AuthorizedSupplyMember, AuthorizedSupplyUniverse, CurrentSupplyEvidence,
    SupplyRouteBinding,
)
from jous_api.customer_supply_policy import (
    CommercialEligibilityEvidence, CommercialEligibilityStatus,
    CustomerSupplyPolicy, PolicyStatus, SupplyAuthority, SupplyCandidate,
    evaluate_customer_supply,
)
from jous_api.server_route_selection import RouteSelectionMode, ServerRouteSelector


def member_for(authority=SupplyAuthority.CUSTOMER_AUTHORIZED):
    candidate = SupplyCandidate("org-1", "project-1", "text_generation",
                                "jous.text.general.v1", "supplier-1", authority)
    binding = SupplyRouteBinding(candidate, "route-1", 1)
    policy = CustomerSupplyPolicy("policy-1", 1, "org-1", "project-1",
                                  "text_generation", PolicyStatus.ACTIVE, (authority,))
    commercial = CommercialEligibilityEvidence.for_candidate(
        candidate, evidence_id="commercial-1", authority_id="commercial-authority",
        version=1, status=CommercialEligibilityStatus.ELIGIBLE)
    decision = evaluate_customer_supply(candidate, policy, commercial)
    evidence = CurrentSupplyEvidence("authority-source", 1, decision.candidate_sha256,
                                     policy, commercial, decision)
    source = SimpleNamespace(resolve_current=lambda current: evidence if current == candidate else None)
    universe = AuthorizedSupplyUniverse.build((binding,), source)
    return universe.members[0], universe, source


class AutoDispatchContinuityTests(unittest.TestCase):
    def setUp(self):
        self.member, self.universe, self.source = member_for()
        self.envelope = build_auto_envelope(self.universe.binding_sha256, self.member, 1)
        self.task = SimpleNamespace(organization_id="org-1", project_id="project-1",
                                    logical_model_id="jous.text.general.v1")
        self.decision = {"organization_id": "org-1", "project_id": "project-1",
                         "logical_model_id": "jous.text.general.v1",
                         "selected_route_id": "route-1", "selected_route_version": 1}
        self.route = SimpleNamespace(route_id="route-1", logical_model_id="jous.text.general.v1",
                                     supplier_id="supplier-1", version=1)

    def test_deterministic_envelope_and_snapshot_hash_binding(self):
        self.assertEqual(self.envelope, build_auto_envelope(self.universe.binding_sha256, self.member, 1))
        base = '{"admission_evidence_sha256":"abc","decision_version":"v1"}'
        snapshot, digest = canonical_snapshot_with_auto(base, self.envelope)
        self.assertEqual(verify_snapshot_digest(snapshot, digest)["auto_continuity"], self.envelope)
        changed = snapshot.replace(self.universe.binding_sha256, "0" * 64)
        with self.assertRaises(AutoContinuityError):
            verify_snapshot_digest(changed, digest)

    def test_task_marker_and_envelope_must_be_present_together(self):
        snapshot = {"auto_continuity": self.envelope,
                    "logical_model_id": "jous.text.general.v1",
                    "logical_model_version": 1,
                    "selected": {"route_id": "route-1", "route_version": 1}}
        params = {"selection_mode": "AUTO", "route_id": "route-1",
                  "route_snapshot": {"route_id": "route-1",
                                     "logical_model_id": "jous.text.general.v1",
                                     "supplier_id": "supplier-1"}}
        self.assertIsNotNone(validate_provenance(params, snapshot))
        for params, payload in (({"selection_mode": "AUTO"}, {}), ({}, snapshot),
                                ({"selection_mode": "NON_AUTO"}, {})):
            with self.subTest(params=params, payload=payload), self.assertRaises(AutoContinuityError):
                validate_provenance(params, payload)
        self.assertIsNone(validate_provenance({}, {}))

    def test_snapshot_and_task_route_identity_must_match_member(self):
        payload = {"auto_continuity": self.envelope,
                   "logical_model_id": "jous.text.general.v1",
                   "logical_model_version": 1,
                   "selected": {"route_id": "route-1", "route_version": 1}}
        params = {"selection_mode": "AUTO", "route_id": "route-1",
                  "route_snapshot": {"route_id": "route-1",
                                     "logical_model_id": "jous.text.general.v1",
                                     "supplier_id": "supplier-1"}}
        validate_provenance(params, payload)
        for changed_params, changed_payload in (
            (dict(params, route_id="other-route"), payload),
            ({**params, "route_snapshot": dict(params["route_snapshot"], supplier_id="other")}, payload),
            (params, {**payload, "selected": {"route_id": "other-route", "route_version": 1}}),
            (params, {**payload, "logical_model_version": 2}),
        ):
            with self.subTest(params=changed_params, payload=changed_payload), self.assertRaises(AutoContinuityError):
                validate_provenance(changed_params, changed_payload)

    def test_malformed_unknown_version_and_missing_evidence_fail_closed(self):
        mutations = (
            lambda e: e.update(envelope_version=True),
            lambda e: e.update(envelope_version=99),
            lambda e: e.update(authorized_member_sha256="bad"),
            lambda e: e.pop("member"),
            lambda e: e["member"].pop("policy_sha256"),
            lambda e: e.update(unexpected="value"),
        )
        for mutate in mutations:
            envelope = deepcopy(self.envelope)
            mutate(envelope)
            payload = {"auto_continuity": envelope,
                       "logical_model_id": "jous.text.general.v1",
                       "logical_model_version": 1,
                       "selected": {"route_id": "route-1", "route_version": 1}}
            params = {"selection_mode": "AUTO", "route_id": "route-1",
                      "route_snapshot": {"route_id": "route-1",
                                         "logical_model_id": "jous.text.general.v1",
                                         "supplier_id": "supplier-1"}}
            with self.subTest(envelope=envelope), self.assertRaises(AutoContinuityError):
                validate_provenance(params, payload)

    def test_member_evidence_digest_binds_every_authority_dimension(self):
        changes = (
            ("organization_id", "org-2"), ("project_id", "project-2"),
            ("capability_id", "other-capability"), ("logical_model_id", "other.model"),
            ("supplier_id", "other-supplier"), ("supply_authority", "JOUS_QUALIFIED"),
            ("route_id", "other-route"), ("route_version", 2),
            ("authority_source_id", "other-source"), ("authority_source_version", 2),
            ("policy_id", "other-policy"), ("policy_version", 2),
            ("policy_sha256", "a" * 64), ("commercial_evidence_id", "other-commercial"),
            ("commercial_authority_id", "other-commercial-authority"),
            ("commercial_evidence_version", 2), ("commercial_evidence_sha256", "b" * 64),
            ("candidate_sha256", "c" * 64), ("eligibility_decision_sha256", "d" * 64),
        )
        for field, value in changes:
            envelope = deepcopy(self.envelope)
            envelope["member"][field] = value
            with self.subTest(field=field), self.assertRaises(AutoContinuityError):
                validate_provenance({"selection_mode": "AUTO"}, {"auto_continuity": envelope})

    def test_authority_classes_are_not_substitutable(self):
        selector = ServerRouteSelector(mode=RouteSelectionMode.AUTO,
                                       supply_authority_source=self.source)
        selector.validate_dispatch_member(self.member)
        with self.assertRaises(ValueError):
            selector.validate_dispatch_member(self.member, 2)
        with self.assertRaises(ValueError):
            selector.validate_dispatch_member(replace(
                self.member, supply_authority=SupplyAuthority.JOUS_QUALIFIED))
        qualified, _, qualified_source = member_for(SupplyAuthority.JOUS_QUALIFIED)
        other = ServerRouteSelector(mode=RouteSelectionMode.AUTO,
                                    supply_authority_source=qualified_source)
        with self.assertRaises(ValueError):
            other.validate_dispatch_member(self.member)
        other.validate_dispatch_member(qualified)

    def test_missing_or_changed_current_authority_fails_closed(self):
        unavailable = ServerRouteSelector(mode=RouteSelectionMode.AUTO)
        with self.assertRaises(ValueError):
            unavailable.validate_dispatch_member(self.member)
        changed = SimpleNamespace(resolve_current=lambda candidate: None)
        stale = ServerRouteSelector(mode=RouteSelectionMode.AUTO,
                                    supply_authority_source=changed)
        with self.assertRaises(ValueError):
            stale.validate_dispatch_member(self.member)
        changed_policy = replace(
            self.source.resolve_current(self.member.route_binding.candidate).policy,
            version=2,
        )
        current_evidence = self.source.resolve_current(self.member.route_binding.candidate)
        changed_decision = evaluate_customer_supply(
            self.member.route_binding.candidate, changed_policy, current_evidence.commercial)
        changed_evidence = CurrentSupplyEvidence(
            current_evidence.authority_source_id, current_evidence.authority_source_version,
            changed_decision.candidate_sha256, changed_policy,
            current_evidence.commercial, changed_decision)
        changed_source = SimpleNamespace(resolve_current=lambda candidate: changed_evidence)
        changed = ServerRouteSelector(mode=RouteSelectionMode.AUTO,
                                      supply_authority_source=changed_source)
        with self.assertRaises(ValueError):
            changed.validate_dispatch_member(self.member)

    def test_dispatch_identity_mismatches_fail_closed(self):
        validate_dispatch_identity(self.member, self.task, self.decision, self.route)
        for changes in (
            {"selected_route_id": "route-2"}, {"selected_route_version": 2},
            {"logical_model_id": "other.model"}, {"organization_id": "org-2"},
            {"project_id": "project-2"},
        ):
            with self.subTest(changes=changes), self.assertRaises(AutoContinuityError):
                validate_dispatch_identity(self.member, self.task,
                                           dict(self.decision, **changes), self.route)
        routes = (
            SimpleNamespace(route_id="route-2", logical_model_id="jous.text.general.v1", supplier_id="supplier-1", version=1),
            SimpleNamespace(route_id="route-1", logical_model_id="jous.text.general.v1", supplier_id="supplier-2", version=1),
            SimpleNamespace(route_id="route-1", logical_model_id="other.model", supplier_id="supplier-1", version=1),
            SimpleNamespace(route_id="route-1", logical_model_id="jous.text.general.v1", supplier_id="supplier-1", version=2),
        )
        for route in routes:
            with self.subTest(route=route), self.assertRaises(AutoContinuityError):
                assert_final_dispatch_identity(self.member, self.task, self.decision, route)

    def test_one_authority_lookup_then_local_final_identity_check(self):
        calls = []
        counted = SimpleNamespace(resolve_current=lambda candidate:
            calls.append(candidate) or self.source.resolve_current(candidate))
        selector = ServerRouteSelector(mode=RouteSelectionMode.AUTO,
                                       supply_authority_source=counted)
        selector.validate_dispatch_member(self.member)
        self.assertEqual(calls, [self.member.route_binding.candidate])
        assert_final_dispatch_identity(self.member, self.task, self.decision, self.route)
        self.assertEqual(len(calls), 1)

    def test_task_selection_marker_accepts_only_server_auto_value(self):
        from jous_api.task_context import _server_selection_mode
        self.assertEqual(_server_selection_mode({}, {"selection_mode": "AUTO"}),
                         {"selection_mode": "AUTO"})
        with self.assertRaises(ValueError):
            _server_selection_mode({}, {"selection_mode": "NON_AUTO"})


if __name__ == "__main__":
    unittest.main()
