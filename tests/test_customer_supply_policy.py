"""Offline tests for the AUTO.1A provider-neutral eligibility gate."""
from dataclasses import FrozenInstanceError, fields
import ast
from pathlib import Path
import unittest

from jous_api.customer_supply_policy import (
    CommercialEligibilityEvidence,
    CommercialEligibilityStatus,
    CustomerSupplyPolicy,
    EligibilityReason,
    PolicyStatus,
    SupplyAuthority,
    SupplyCandidate,
    SupplyPolicyContractError,
    evaluate_customer_supply,
)


def candidate(authority=SupplyAuthority.CUSTOMER_AUTHORIZED):
    return SupplyCandidate("org-1", "project-1", "text-generation", "jous.text.general.v1",
                           "supplier-1", authority)


def policy(*, allowed=(SupplyAuthority.CUSTOMER_AUTHORIZED,), status=PolicyStatus.ACTIVE,
           version=1, project_id="project-1"):
    return CustomerSupplyPolicy("policy-1", version, "org-1", project_id,
                                "text-generation", status, allowed)


def commercial(for_candidate=None, status=CommercialEligibilityStatus.ELIGIBLE, version=1):
    return CommercialEligibilityEvidence.for_candidate(
        candidate() if for_candidate is None else for_candidate,
        evidence_id="commercial-evidence-1", authority_id="jous-commercial-authority",
        version=version, status=status)


class CustomerSupplyPolicyTests(unittest.TestCase):
    def test_explicitly_permitted_commercially_eligible_supply_passes(self):
        decision = evaluate_customer_supply(candidate(), policy(), commercial())
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.reason_codes, (EligibilityReason.ELIGIBLE,))

    def test_explicit_denial_fails(self):
        denied = evaluate_customer_supply(candidate(), policy(allowed=()), commercial())
        self.assertFalse(denied.eligible)
        self.assertIn(EligibilityReason.SUPPLY_NOT_AUTHORIZED, denied.reason_codes)

    def test_missing_or_unknown_customer_policy_fails_closed(self):
        for snapshot, expected in (
            (None, EligibilityReason.CUSTOMER_POLICY_MISSING),
            (policy(status=PolicyStatus.UNKNOWN), EligibilityReason.CUSTOMER_POLICY_UNKNOWN),
            (policy(status=PolicyStatus.REVOKED), EligibilityReason.CUSTOMER_POLICY_REVOKED),
        ):
            with self.subTest(snapshot=snapshot):
                decision = evaluate_customer_supply(candidate(), snapshot, commercial())
                self.assertFalse(decision.eligible)
                self.assertIn(expected, decision.reason_codes)

    def test_commercial_ineligibility_fails_even_if_technical_evidence_exists(self):
        decision = evaluate_customer_supply(
            candidate(), policy(), commercial(status=CommercialEligibilityStatus.INELIGIBLE))
        self.assertFalse(decision.eligible)
        self.assertIn(EligibilityReason.COMMERCIALLY_INELIGIBLE, decision.reason_codes)
        # Technical evidence is a later, independent gate and is not an input to this evaluator.
        self.assertNotIn("technical_eligible", {field.name for field in fields(SupplyCandidate)})

    def test_technical_or_economic_signals_cannot_override_customer_permission(self):
        denied_policy = policy(allowed=())
        cheaper_and_technically_valid = {"technical_eligible": True, "estimated_cost": "0"}
        denied = evaluate_customer_supply(candidate(), denied_policy, commercial())
        self.assertTrue(cheaper_and_technically_valid["technical_eligible"])
        self.assertEqual(cheaper_and_technically_valid["estimated_cost"], "0")
        self.assertFalse(denied.eligible)
        self.assertIn(EligibilityReason.SUPPLY_NOT_AUTHORIZED, denied.reason_codes)
        with self.assertRaises(TypeError):
            evaluate_customer_supply(candidate(), denied_policy, commercial(), **cheaper_and_technically_valid)

    def test_logical_model_and_supplier_identity_are_separate(self):
        item = candidate()
        self.assertNotEqual(item.logical_model_id, item.supplier_id)
        self.assertIn("logical_model_id", item.evidence())
        self.assertIn("supplier_id", item.evidence())

    def test_customer_authorized_and_jous_qualified_are_distinct_authorities(self):
        customer_candidate = candidate(SupplyAuthority.CUSTOMER_AUTHORIZED)
        jous_candidate = candidate(SupplyAuthority.JOUS_QUALIFIED)
        customer_policy = policy(allowed=(SupplyAuthority.CUSTOMER_AUTHORIZED,))
        self.assertTrue(evaluate_customer_supply(
            customer_candidate, customer_policy, commercial(customer_candidate)).eligible)
        denied = evaluate_customer_supply(
            jous_candidate, customer_policy, commercial(jous_candidate))
        self.assertFalse(denied.eligible)
        self.assertIn(EligibilityReason.SUPPLY_NOT_AUTHORIZED, denied.reason_codes)
        qualified_policy = policy(allowed=(SupplyAuthority.JOUS_QUALIFIED,))
        self.assertTrue(evaluate_customer_supply(
            jous_candidate, qualified_policy, commercial(jous_candidate)).eligible)

    def test_identical_inputs_produce_identical_decision_and_evidence(self):
        first = evaluate_customer_supply(candidate(), policy(), commercial())
        second = evaluate_customer_supply(candidate(), policy(), commercial())
        self.assertEqual(first, second)
        self.assertEqual(first.decision_sha256, second.decision_sha256)

    def test_policy_and_commercial_evidence_changes_are_bound_to_decision(self):
        item = candidate()
        original = evaluate_customer_supply(item, policy(), commercial(item))
        changed_policy = evaluate_customer_supply(item, policy(version=2), commercial(item))
        changed_commercial = evaluate_customer_supply(item, policy(), commercial(item, version=2))
        self.assertNotEqual(original.policy_sha256, changed_policy.policy_sha256)
        self.assertNotEqual(original.decision_sha256, changed_policy.decision_sha256)
        self.assertNotEqual(original.commercial_evidence_sha256,
                            changed_commercial.commercial_evidence_sha256)
        self.assertNotEqual(original.decision_sha256, changed_commercial.decision_sha256)

    def test_scope_mismatch_and_missing_commercial_evidence_fail_closed(self):
        mismatched = evaluate_customer_supply(candidate(), policy(project_id="other"), commercial())
        self.assertFalse(mismatched.eligible)
        self.assertIn(EligibilityReason.CUSTOMER_POLICY_UNKNOWN, mismatched.reason_codes)
        missing = evaluate_customer_supply(candidate(), policy(), None)
        self.assertFalse(missing.eligible)
        self.assertIn(EligibilityReason.COMMERCIAL_EVIDENCE_MISSING, missing.reason_codes)

    def test_commercial_evidence_is_candidate_bound(self):
        wrong_supplier = candidate()
        other = SupplyCandidate(wrong_supplier.organization_id, wrong_supplier.project_id,
                                wrong_supplier.capability_id, wrong_supplier.logical_model_id,
                                "supplier-2", wrong_supplier.authority)
        result = evaluate_customer_supply(wrong_supplier, policy(), commercial(other))
        self.assertFalse(result.eligible)
        self.assertIn(EligibilityReason.COMMERCIAL_EVIDENCE_MISMATCH, result.reason_codes)

    def test_contract_is_immutable_and_provider_neutral(self):
        item = candidate()
        with self.assertRaises(FrozenInstanceError):
            item.supplier_id = "other"
        source = Path(__file__).parents[1] / "services/api/src/jous_api/customer_supply_policy.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        self.assertTrue(set(imported).issubset({"__future__", "dataclasses", "enum", "hashlib", "json", "re"}))
        self.assertFalse(any(name in source.read_text(encoding="utf-8").lower()
                             for name in ("openai", "deepinfra", "huggingface", "vercel", "gsm")))

    def test_contract_rejects_unknown_authority(self):
        with self.assertRaises(SupplyPolicyContractError):
            SupplyCandidate("org-1", "project-1", "capability-1", "model-1", "supplier-1", "PROVIDER")


if __name__ == "__main__":
    unittest.main()
