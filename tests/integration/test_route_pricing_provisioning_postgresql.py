"""Gated integration certification for the V1.3 owner-only pricing control plane."""
import os
import unittest
from copy import deepcopy
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg

from services.api.infrastructure.route_pricing_provisioner import (
    PricingProvisionError,
    PricingProvisionRequest,
    provision_pricing,
)


AUTH_ENV = "JOUS_V13_PRICING_DISPOSABLE_AUTHORIZED"
ADMIN_ENV = "JOUS_V13_PRICING_DISPOSABLE_ADMIN_URL"
RUNTIME_ENV = "JOUS_V13_PRICING_DISPOSABLE_RUNTIME_URL"


def disposable_url(name):
    raw = os.environ.get(name, "")
    parsed = urlsplit(raw)
    if (os.environ.get(AUTH_ENV) != "YES"
            or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or not parsed.path.lstrip("/").startswith("jous_pricing_disposable_")):
        raise unittest.SkipTest("Explicit loopback disposable pricing database authorization required")
    return raw


class RoutePricingProvisioningPostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin_url = disposable_url(ADMIN_ENV)
        self.runtime_url = disposable_url(RUNTIME_ENV)
        self.admin = await asyncpg.connect(self.admin_url)
        self.runtime = await asyncpg.connect(self.runtime_url)
        suffix = uuid4().hex
        self.route_id = "hf-qwen3-32b-deepinfra-v1"
        self.version_id = "test-price-" + suffix
        self.request_json = {
            "pricing_version_id": self.version_id,
            "route_id": self.route_id,
            "route_version": 1,
            "service_tier": "provisioning-test-" + suffix,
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
            "source_evidence_id": "local-disposable-reviewed-evidence-v1",
            "reviewed_at": "2026-11-24T12:00:00Z",
            "effective_from": "2026-12-01T00:00:00Z",
            "valid_until": "2027-01-01T00:00:00Z",
            "pricing_status": "approved",
        }
        self.request = PricingProvisionRequest.from_mapping(self.request_json)

    async def asyncTearDown(self):
        await self.runtime.close()
        await self.admin.close()

    async def test_provision_exact_record_and_idempotent_replay(self):
        outcome, row = await provision_pricing(self.admin, self.request)
        self.assertEqual(outcome, "CREATED")
        self.assertEqual(row["input_price_per_1m"], Decimal("0.080000000000"))
        self.assertEqual(row["output_price_per_1m"], Decimal("0.280000000000"))
        self.assertIsNone(row["gateway_request_fee_usd"])
        self.assertIsNone(row["provider_request_fee_usd"])
        self.assertEqual(row["billing_basis"], "input_output_tokens_plus_request_fees_v1")
        self.assertEqual(row["route_id"], "hf-qwen3-32b-deepinfra-v1")
        self.assertEqual(row["route_version"], 1)

        replay, existing = await provision_pricing(self.admin, self.request)
        self.assertEqual(replay, "IDEMPOTENT_REPLAY")
        self.assertEqual(existing["pricing_version_id"], self.version_id)

        changed_json = deepcopy(self.request_json)
        changed_json["output_price_per_1m"] = "0.29"
        changed = PricingProvisionRequest.from_mapping(changed_json)
        with self.assertRaisesRegex(PricingProvisionError, "conflicting immutable content"):
            await provision_pricing(self.admin, changed)
        current = await self.admin.fetchrow(
            "SELECT output_price_per_1m FROM public.route_pricing_versions WHERE pricing_version_id=$1",
            self.version_id,
        )
        self.assertEqual(current["output_price_per_1m"], Decimal("0.280000000000"))

    async def test_runtime_cannot_provision_or_mutate_price(self):
        with self.assertRaisesRegex(PricingProvisionError, "owner-only"):
            await provision_pricing(self.runtime, self.request)
        privileges = await self.runtime.fetchrow("""SELECT
          pg_catalog.has_any_column_privilege(current_user,'public.route_pricing_versions','SELECT') AS can_select,
          pg_catalog.has_table_privilege(current_user,'public.route_pricing_versions','INSERT') AS can_insert,
          pg_catalog.has_any_column_privilege(current_user,'public.route_pricing_versions','INSERT') AS can_insert_column,
          pg_catalog.has_table_privilege(current_user,'public.route_pricing_versions','UPDATE') AS can_update,
          pg_catalog.has_any_column_privilege(current_user,'public.route_pricing_versions','UPDATE') AS can_update_column,
          pg_catalog.has_table_privilege(current_user,'public.route_pricing_versions','DELETE') AS can_delete,
          pg_catalog.has_table_privilege(current_user,'public.route_pricing_versions','TRUNCATE') AS can_truncate""")
        self.assertTrue(privileges["can_select"])
        for privilege in ("can_insert", "can_insert_column", "can_update", "can_update_column",
                          "can_delete", "can_truncate"):
            self.assertFalse(privileges[privilege], privilege)

    async def test_runtime_has_no_write_path_and_migration_added_no_definer(self):
        owner = await self.admin.fetchrow("""SELECT current_user AS login,
          pg_catalog.pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity, c.relforcerowsecurity,
          r.rolsuper, r.rolbypassrls
          FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          JOIN pg_catalog.pg_roles r ON r.rolname=current_user
          WHERE n.nspname='public' AND c.relname='route_pricing_versions'""")
        self.assertEqual(owner["owner"], owner["login"])
        self.assertTrue(owner["relrowsecurity"])
        self.assertTrue(owner["relforcerowsecurity"])
        self.assertTrue(owner["rolsuper"] or owner["rolbypassrls"])
        definer = await self.admin.fetchval("""SELECT count(*) FROM pg_catalog.pg_proc p
          JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
          WHERE n.nspname='public' AND p.proname='enforce_route_price_interval' AND p.prosecdef""")
        self.assertEqual(definer, 0)
        runtime_is_processor = await self.admin.fetchval(
            "SELECT pg_catalog.pg_has_role('jous_runtime','jous_economic_processor','MEMBER')"
        )
        self.assertFalse(runtime_is_processor)

    async def test_qwen_route_admission_stays_closed(self):
        from jous_supply.registry import HF_ROUTE
        self.assertEqual(HF_ROUTE.route_id, "hf-qwen3-32b-deepinfra-v1")
        self.assertEqual(HF_ROUTE.supplier_native_model_id, "Qwen/Qwen3-32B:deepinfra")
        self.assertEqual(HF_ROUTE.underlying_provider, "DeepInfra")
        self.assertFalse(HF_ROUTE.real_execution_eligible)


if __name__ == "__main__":
    unittest.main()
