import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from services.api.infrastructure.route_pricing_provisioner import (
    PricingProvisionError,
    PricingProvisionRequest,
)


def valid_request():
    return {
        "pricing_version_id": "test-pricing-v1",
        "route_id": "hf-qwen3-32b-deepinfra-v1",
        "route_version": 1,
        "service_tier": "standard",
        "currency": "USD",
        "billing_basis": "input_output_tokens_plus_request_fees_v1",
        "input_price_per_1m": "0.08",
        "output_price_per_1m": "0.28",
        "provider_fee_applicable": False,
        "provider_request_fee_usd": None,
        "gateway_fee_applicable": False,
        "gateway_request_fee_usd": None,
        "fee_basis_verified": True,
        "source_type": "gateway_published",
        "source_evidence_id": "hf-catalog-qwen3-32b-deepinfra-review-v1",
        "reviewed_at": "2026-11-24T12:00:00Z",
        "effective_from": "2026-12-01T00:00:00Z",
        "valid_until": "2027-01-01T00:00:00Z",
        "pricing_status": "approved",
    }


class PricingProvisionRequestTests(unittest.TestCase):
    def test_exact_decimal_rates_and_explicit_effective_interval(self):
        request = PricingProvisionRequest.from_mapping(valid_request())
        self.assertEqual(request.input_price_per_1m, Decimal("0.08"))
        self.assertEqual(request.output_price_per_1m, Decimal("0.28"))
        self.assertEqual(request.reviewed_at, datetime(2026, 11, 24, 12, tzinfo=timezone.utc))
        self.assertEqual(request.effective_from, datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(request.valid_until, datetime(2027, 1, 1, tzinfo=timezone.utc))

    def test_rejects_float_nan_infinity_negative_and_excess_scale(self):
        for bad in (0.08, "NaN", "Infinity", "-0.01", "0.0000000000001", "100000000"):
            with self.subTest(value=bad):
                value = valid_request()
                value["input_price_per_1m"] = bad
                with self.assertRaises(PricingProvisionError):
                    PricingProvisionRequest.from_mapping(value)

    def test_rejects_unsupported_currency_and_billing_basis(self):
        for field, bad in (("currency", "EUR"), ("billing_basis", "tokens_v2")):
            with self.subTest(field=field):
                value = valid_request()
                value[field] = bad
                with self.assertRaises(PricingProvisionError):
                    PricingProvisionRequest.from_mapping(value)

    def test_requires_complete_fee_evidence_and_does_not_equate_unknown_with_zero(self):
        value = valid_request()
        value["gateway_fee_applicable"] = True
        with self.assertRaises(PricingProvisionError):
            PricingProvisionRequest.from_mapping(value)
        value["gateway_request_fee_usd"] = "0"
        self.assertEqual(PricingProvisionRequest.from_mapping(value).gateway_request_fee_usd, Decimal("0"))
        value["gateway_fee_applicable"] = False
        with self.assertRaises(PricingProvisionError):
            PricingProvisionRequest.from_mapping(value)

    def test_requires_approved_status_source_and_verified_fee_basis(self):
        for field, bad in (("pricing_status", "pending"), ("source_type", "unknown"),
                           ("fee_basis_verified", False)):
            with self.subTest(field=field):
                value = valid_request()
                value[field] = bad
                with self.assertRaises(PricingProvisionError):
                    PricingProvisionRequest.from_mapping(value)

    def test_requires_explicit_aware_nonempty_effective_interval(self):
        for effective, valid_until in (
            ("2026-12-01T00:00:00", "2027-01-01T00:00:00Z"),
            ("2027-01-01T00:00:00Z", "2027-01-01T00:00:00Z"),
            ("2027-02-01T00:00:00Z", "2027-01-01T00:00:00Z"),
        ):
            value = valid_request()
            value["effective_from"] = effective
            value["valid_until"] = valid_until
            with self.assertRaises(PricingProvisionError):
                PricingProvisionRequest.from_mapping(value)

    def test_rejects_extra_fields_that_could_smuggle_other_economics(self):
        value = valid_request()
        value["funding_payment_fee"] = "0"
        with self.assertRaises(PricingProvisionError):
            PricingProvisionRequest.from_mapping(value)

    def test_no_pricing_constants_or_runtime_wiring(self):
        tool = Path(__file__).parents[1] / "services" / "api" / "infrastructure" / "route_pricing_provisioner.py"
        source = tool.read_text(encoding="utf-8")
        self.assertIn("JOUS_PRICING_DATABASE_URL", source)
        self.assertIn("--confirm-provisioning", source)
        self.assertNotIn("JOUS_DATABASE_URL", source)
        self.assertNotIn("HF_TOKEN", source)
        self.assertNotIn("CREATE ROLE", source.upper())
        self.assertNotIn("SECURITY DEFINER", source.upper())
        self.assertNotRegex(source.upper(), r"ALTER\s+ROLE[^\n;]*BYPASSRLS")


if __name__ == "__main__":
    unittest.main()
