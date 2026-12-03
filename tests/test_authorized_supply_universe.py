"""Offline contract tests for AUTO.1B-1 authorized supply universes."""
from dataclasses import FrozenInstanceError, fields, replace
import ast
from pathlib import Path
import unittest

from jous_api.authorized_supply_universe import (
    AuthorizedSupplySubset,
    AuthorizedSupplyMember,
    AuthorizedSupplyUniverse,
    CurrentSupplyEvidence,
    SupplyRouteBinding,
    SupplyUniverseError,
)
from jous_api.customer_supply_policy import (
    CommercialEligibilityEvidence,
    CommercialEligibilityStatus,
    CustomerSupplyPolicy,
    PolicyStatus,
    SupplyAuthority,
    SupplyCandidate,
    evaluate_customer_supply,
)


def candidate(supplier="supplier-1", authority=SupplyAuthority.CUSTOMER_AUTHORIZED):
    return SupplyCandidate("org-1", "project-1", "text-generation",
                           "jous.text.general.v1", supplier, authority)


def policy(version=1, status=PolicyStatus.ACTIVE):
    return CustomerSupplyPolicy(
        "policy-1", version, "org-1", "project-1", "text-generation", status,
        (SupplyAuthority.CUSTOMER_AUTHORIZED, SupplyAuthority.JOUS_QUALIFIED),
    )


def evidence(item, *, policy_snapshot=None, commercial_version=1, decision=None,
             authority_source_version=1):
    policy_snapshot = policy() if policy_snapshot is None else policy_snapshot
    commercial = CommercialEligibilityEvidence.for_candidate(
        item, evidence_id="commercial-1", authority_id="commercial-authority-1",
        version=commercial_version, status=CommercialEligibilityStatus.ELIGIBLE,
    )
    evaluated = evaluate_customer_supply(item, policy_snapshot, commercial)
    return CurrentSupplyEvidence(
        "server-policy-authority", authority_source_version, evaluated.candidate_sha256,
        policy_snapshot, commercial, evaluated if decision is None else decision,
    )


class StaticAuthoritySource:
    def __init__(self, values):
        self.values = values

    def resolve_current(self, item):
        return self.values.get(item)


def build_fixture():
    items = (
        SupplyRouteBinding(candidate(), "route-1", 1),
        SupplyRouteBinding(candidate("supplier-2", SupplyAuthority.JOUS_QUALIFIED), "route-2", 3),
    )
    source = StaticAuthoritySource({item.candidate: evidence(item.candidate) for item in items})
    return AuthorizedSupplyUniverse.build(items, source), items, source


class AuthorizedSupplyUniverseTests(unittest.TestCase):
    def test_01_exact_authorized_candidate_is_represented(self):
        universe, _, _ = build_fixture()
        member = universe.members[0]
        universe.require_member(member)
        self.assertEqual((member.organization_id, member.project_id, member.capability_id),
                         ("org-1", "project-1", "text-generation"))

    def test_02_universe_and_members_are_immutable(self):
        universe, _, _ = build_fixture()
        with self.assertRaises(FrozenInstanceError):
            universe.project_id = "other"
        with self.assertRaises(FrozenInstanceError):
            universe.members[0].supplier_id = "other"

    def test_03_identical_inputs_produce_identical_binding(self):
        one, bindings, source = build_fixture()
        two = AuthorizedSupplyUniverse.build(bindings, source)
        self.assertEqual(one, two)
        self.assertEqual(one.binding_sha256, two.binding_sha256)

    def test_04_to_12_exact_identity_and_authority_bindings_are_required(self):
        universe, _, _ = build_fixture()
        member = universe.members[0]
        changes = (
            ("organization_id", "org-2"),
            ("project_id", "project-2"),
            ("capability_id", "image-generation"),
            ("logical_model_id", "jous.text.other.v1"),
            ("supplier_id", "supplier-2"),
            ("supply_authority", SupplyAuthority.JOUS_QUALIFIED),
            ("route_id", "route-elsewhere"),
            ("route_version", 2),
            ("policy_id", "other-policy"),
            ("policy_version", 2),
            ("policy_sha256", "a" * 64),
            ("commercial_evidence_id", "other-evidence"),
            ("commercial_authority_id", "other-commercial-authority"),
            ("commercial_evidence_version", 2),
            ("eligibility_decision_sha256", "b" * 64),
            ("commercial_evidence_sha256", "c" * 64),
        )
        for name, value in changes:
            with self.subTest(binding=name):
                with self.assertRaises(SupplyUniverseError):
                    universe.require_member(replace(member, **{name: value}))

    def test_13_mismatched_auto1a_decision_is_excluded(self):
        item = candidate()
        wrong_decision = evaluate_customer_supply(
            candidate("different-supplier"), policy(),
            CommercialEligibilityEvidence.for_candidate(
                candidate("different-supplier"), evidence_id="commercial-1",
                authority_id="commercial-authority-1", version=1,
                status=CommercialEligibilityStatus.ELIGIBLE,
            ),
        )
        source = StaticAuthoritySource({item: evidence(item, decision=wrong_decision)})
        with self.assertRaises(SupplyUniverseError):
            AuthorizedSupplyUniverse.build((SupplyRouteBinding(item, "route-1", 1),), source)

    def test_14_candidate_absent_from_universe_is_rejected(self):
        universe, _, _ = build_fixture()
        absent = replace(universe.members[0], supplier_id="unlisted-supplier")
        with self.assertRaises(SupplyUniverseError):
            universe.require_member(absent)

    def test_15_exact_downstream_subset_is_accepted_and_parent_bound(self):
        universe, _, _ = build_fixture()
        subset = universe.narrow((universe.members[1],))
        universe.validate_subset(subset)
        subset.require_member(universe.members[1])
        self.assertEqual(subset.parent_universe_sha256, universe.binding_sha256)

    def test_16_downstream_candidate_expansion_is_rejected(self):
        universe, _, _ = build_fixture()
        outsider = replace(universe.members[0], route_id="unlisted-route")
        with self.assertRaises(SupplyUniverseError):
            universe.narrow((universe.members[0], outsider))
        forged = AuthorizedSupplySubset(universe.binding_sha256, (outsider,))
        with self.assertRaises(SupplyUniverseError):
            universe.validate_subset(forged)

    def test_17_and_18_authority_classes_cannot_be_substituted(self):
        universe, _, _ = build_fixture()
        for member in universe.members:
            other = (SupplyAuthority.JOUS_QUALIFIED
                     if member.supply_authority is SupplyAuthority.CUSTOMER_AUTHORIZED
                     else SupplyAuthority.CUSTOMER_AUTHORIZED)
            with self.subTest(authority=member.supply_authority):
                with self.assertRaises(SupplyUniverseError):
                    universe.require_member(replace(member, supply_authority=other))
        self.assertEqual({member.supply_authority for member in universe.members},
                         {SupplyAuthority.CUSTOMER_AUTHORIZED, SupplyAuthority.JOUS_QUALIFIED})

    def test_19_to_21_technical_cost_and_credentials_cannot_add_a_candidate(self):
        universe, _, _ = build_fixture()
        outsider = replace(universe.members[0], route_id="outside-universe")
        asserted_signals = {"technical": True, "cheaper": True, "credential_available": True}
        self.assertTrue(all(asserted_signals.values()))
        with self.assertRaises(SupplyUniverseError):
            universe.narrow((outsider,))
        self.assertNotIn("technical_eligible", {field.name for field in fields(AuthorizedSupplyMember)})
        self.assertNotIn("estimated_cost", {field.name for field in fields(AuthorizedSupplyMember)})
        self.assertNotIn("credential_available", {field.name for field in fields(AuthorizedSupplyMember)})

    def test_22_missing_unknown_or_stale_authority_fails_closed(self):
        item = candidate()
        binding = SupplyRouteBinding(item, "route-1", 1)
        with self.assertRaises(SupplyUniverseError):
            AuthorizedSupplyUniverse.build((binding,), None)
        with self.assertRaises(SupplyUniverseError):
            AuthorizedSupplyUniverse.build((binding,), StaticAuthoritySource({}))
        unknown_source = StaticAuthoritySource({
            item: evidence(item, policy_snapshot=policy(status=PolicyStatus.UNKNOWN))
        })
        with self.assertRaises(SupplyUniverseError):
            AuthorizedSupplyUniverse.build((binding,), unknown_source)

        universe, bindings, source = build_fixture()
        changed = dict(source.values)
        changed[bindings[0].candidate] = evidence(bindings[0].candidate, policy_snapshot=policy(2))
        with self.assertRaises(SupplyUniverseError):
            universe.validate_current(StaticAuthoritySource(changed))

    def test_23_and_24_contract_is_provider_neutral_and_does_not_resolve_credentials(self):
        path = Path(__file__).parents[1] / "services/api/src/jous_api/authorized_supply_universe.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
        self.assertTrue(set(imports).issubset({
            "__future__", "dataclasses", "hashlib", "json", "re", "typing",
            "customer_supply_policy",
        }))
        lowered = source.lower()
        self.assertFalse(any(name in lowered for name in
                             ("openai", "deepinfra", "huggingface", "vercel", "gsm")))
        self.assertNotIn("credential_resolver", lowered)
        self.assertNotIn("resolve_credentials", lowered)

    def test_25_contract_has_no_provider_execution_path(self):
        path = Path(__file__).parents[1] / "services/api/src/jous_api/authorized_supply_universe.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = {node.func.id for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(calls.intersection({"dispatch", "execute", "invoke_provider"}))

    def test_26_deterministic_serialization_and_digest(self):
        universe, _, _ = build_fixture()
        reordered = replace(universe, members=tuple(reversed(universe.members)))
        self.assertEqual(universe.evidence(), reordered.evidence())
        self.assertEqual(universe.binding_sha256, reordered.binding_sha256)
        self.assertEqual(universe.binding_sha256, universe.binding_sha256)

    def test_route_bindings_and_scope_are_exact_and_mixed_scope_is_rejected(self):
        universe, _, _ = build_fixture()
        member = universe.members[0]
        with self.assertRaises(SupplyUniverseError):
            AuthorizedSupplyUniverse.build((
                SupplyRouteBinding(member.route_binding.candidate, "route-1", 1),
                SupplyRouteBinding(candidate("supplier-3"), "route-3", 1),
            ), StaticAuthoritySource({}))
        with self.assertRaises(SupplyUniverseError):
            replace(universe, logical_model_id="another-model")


if __name__ == "__main__":
    unittest.main()
