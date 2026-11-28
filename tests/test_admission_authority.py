import copy
import unittest
from dataclasses import replace

from jous_api.admission_authority import qwen_evidence, verify_qwen_evidence, EconomicQuantity
from jous_api.route_economics import evaluate_route, ReasonCode
from jous_supply.registry import HF_ROUTE


def legacy_bound(system, user):
    value = len((system + user).encode("utf-8"))
    evidence = {
        "schema_version": 1, "asset_revision": "pinned-qwen-revision",
        "asset_hashes": {"tokenizer.json": "a" * 64},
        "method": "LOCAL_PROVISIONAL", "template_branch": "system-user-no-tools-nonthinking-v1",
        "input_token_upper_bound": value, "context_capacity": 32768,
        "output_allowance": 1024, "safety_margin": 3277,
        "hosted_authority_state": "HOSTED_TOKEN_TEMPLATE_AUTHORITY_UNRESOLVED",
    }
    return value, evidence, b"m" * 32


class AdmissionAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.system, self.user = "system", "request"
        self.context = b"c" * 32
        self.result = qwen_evidence(self.system, self.user, self.context, HF_ROUTE, legacy_bound)

    def verify(self, generic=None, route=HF_ROUTE, context=None, system=None, user=None):
        return verify_qwen_evidence(
            self.result.generic_evidence if generic is None else generic,
            self.result.legacy_evidence,
            system=self.system if system is None else system,
            user=self.user if user is None else user,
            context_sha256=self.context if context is None else context,
            manifest=self.result.tokenizer_manifest_sha256,
            route=route,
        )

    def test_qwen_wrap_is_deterministic_and_keeps_legacy_evidence(self):
        again = qwen_evidence(self.system, self.user, self.context, HF_ROUTE, legacy_bound)
        self.assertEqual(self.result.legacy_evidence, again.legacy_evidence)
        self.assertEqual(self.result.generic_evidence, again.generic_evidence)
        self.assertEqual(self.result.generic_evidence["context_bound"]["value"],
                         self.result.generic_evidence["economic_quantity"]["value"])
        self.assertEqual(self.result.generic_evidence["context_bound"]["unit"],
                         self.result.generic_evidence["economic_quantity"]["unit"])
        self.assertEqual(len(self.result.generic_evidence_sha256), 32)
        self.assertEqual(self.verify(), self.result.generic_evidence)

    def test_authority_compatibility_and_digest_tampering_fail_closed(self):
        mutations = (
            {"authority_type": "PROVIDER_COUNT"},
            {"authority_version": 2},
            {"authority_id": "other-authority"},
            {"compatibility": {**self.result.generic_evidence["compatibility"],
                                "logical_model_id": "other.model"}},
            {"compatibility": {**self.result.generic_evidence["compatibility"],
                                "logical_capability": "other.capability"}},
            {"compatibility": {**self.result.generic_evidence["compatibility"],
                                "request_format_id": "other-format"}},
            {"compatibility": {**self.result.generic_evidence["compatibility"],
                                "route_admission_version": "other-version"}},
            {"request_context_sha256": "0" * 64},
            {"context_sha256": "0" * 64},
            {"evidence_sha256": "0" * 64},
            {"context_bound": {"value": self.result.bound_value, "unit": "bytes"}},
        )
        for change in mutations:
            with self.subTest(change=change):
                altered = copy.deepcopy(self.result.generic_evidence)
                altered.update(change)
                with self.assertRaises(ValueError):
                    self.verify(altered)

    def test_qwen_authority_cannot_be_reused_for_another_route_or_context(self):
        wrong_route = replace(HF_ROUTE, route_id="openai-route", underlying_provider="OpenAI")
        with self.assertRaises(ValueError):
            self.verify(route=wrong_route)
        with self.assertRaises(ValueError):
            self.verify(context=b"x" * 32)
        with self.assertRaises(ValueError):
            self.verify(user="different request")

    def test_browser_task_contract_rejects_client_authored_authority(self):
        from pydantic import ValidationError
        from jous_api.task_api import SubmitTask
        with self.assertRaises(ValidationError):
            SubmitTask.model_validate({
                "prompt": "hello", "logical_model_id": HF_ROUTE.logical_model_id,
                "route_id": HF_ROUTE.route_id, "client_request_id": "00000000-0000-0000-0000-000000000001",
                "admission_authority": self.result.generic_evidence,
            })

    def test_unverified_or_wrong_unit_economic_quantity_fails_closed(self):
        from test_route_economics import NOW, model, pricing, route
        quantity = EconomicQuantity(12, "input_tokens", "qwen", 1, "PROVISIONAL")
        denied = evaluate_route(route(), model(), decision_time=NOW, input_token_bound=12,
            output_allowance=20, economic_quantity=quantity, pricing=pricing())
        self.assertFalse(denied.economic_eligible)
        self.assertIn(ReasonCode.ECONOMIC_QUANTITY_UNAVAILABLE.value, denied.economic_reason_codes)
        missing = evaluate_route(route(), model(), decision_time=NOW, input_token_bound=12,
            output_allowance=20, economic_quantity=None, pricing=pricing())
        self.assertFalse(missing.economic_eligible)
        self.assertIsNone(missing.estimated_cost)

    def test_explicit_verified_qwen_quantity_preserves_current_estimate(self):
        from test_route_economics import NOW, model, pricing, route
        baseline = evaluate_route(route(), model(), decision_time=NOW, input_token_bound=12,
            output_allowance=20, pricing=pricing())
        separate = evaluate_route(route(), model(), decision_time=NOW, input_token_bound=12,
            output_allowance=20, economic_quantity=EconomicQuantity(12, "input_tokens", "qwen", 1, "VERIFIED"),
            pricing=pricing())
        self.assertEqual(baseline.estimated_cost, separate.estimated_cost)

    def test_context_admission_does_not_require_or_fabricate_economic_quantity(self):
        from dataclasses import replace
        from test_route_economics import NOW, model, pricing, route
        from jous_supply.registry import admission_compatibility_id
        compatible_route = replace(
            route(route_id=HF_ROUTE.route_id),
            admission_compatibility_id=admission_compatibility_id(HF_ROUTE),
        )
        result = evaluate_route(
            compatible_route, model(), decision_time=NOW,
            input_token_bound=self.result.bound_value, output_allowance=20,
            context_admission=self.result.context_admission,
            economic_quantity=None, pricing=pricing(route_id=HF_ROUTE.route_id),
        )
        self.assertTrue(result.operational_eligible)
        self.assertFalse(result.economic_eligible)
        self.assertIsNone(result.estimated_cost)
        self.assertIn(ReasonCode.ECONOMIC_QUANTITY_UNAVAILABLE.value, result.economic_reason_codes)
        omitted = evaluate_route(
            compatible_route, model(), decision_time=NOW,
            input_token_bound=self.result.bound_value, output_allowance=20,
            context_admission=self.result.context_admission,
            pricing=pricing(route_id=HF_ROUTE.route_id),
        )
        self.assertFalse(omitted.economic_eligible)
        self.assertIsNone(omitted.estimated_cost)


if __name__ == "__main__":
    unittest.main()
