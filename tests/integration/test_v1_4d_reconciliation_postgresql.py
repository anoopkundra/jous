"""Opt-in loopback PostgreSQL checks for V1.4D-1B schema/security."""
import asyncio
import os
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

ENABLED = os.environ.get("JOUS_V14D_1B_DISPOSABLE_AUTHORIZED") == "YES"


def _urls():
    names = ("ADMIN", "PROCESSOR", "RUNTIME")
    values = [os.environ.get(f"JOUS_V14D_1B_DISPOSABLE_{name}_URL", "") for name in names]
    parsed = [urlsplit(value) for value in values]
    if any(p.scheme != "postgresql" or p.hostname != "127.0.0.1" or not p.port
           or not p.path.startswith("/jous_v14d_1b_") or p.query or p.fragment for p in parsed):
        raise RuntimeError("Only the named loopback V1.4D-1B disposable database is permitted")
    if [p.username for p in parsed] != ["postgres", "jous_economic_processor", "jous_runtime"]:
        raise RuntimeError("Disposable admin/processor/runtime identities must remain separate")
    if len({(p.hostname, p.port, p.path) for p in parsed}) != 1:
        raise RuntimeError("All principals must use the same disposable database")
    return values


@unittest.skipUnless(ENABLED, "Explicit local V1.4D-1B disposable PostgreSQL authorization required")
class ReconciliationEvidencePostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin_url, cls.processor_url, cls.runtime_url = _urls()

        async def verify_target():
            import asyncpg
            conn = await asyncpg.connect(cls.admin_url)
            try:
                version = await conn.fetchval("SELECT current_setting('server_version')")
                revision = await conn.fetchval("SELECT version_num FROM public.alembic_version")
                if not version.startswith("17.") or revision != "0010_reconciliation_evidence":
                    raise RuntimeError("Disposable PostgreSQL 17 target must be migrated through 0010")
            finally:
                await conn.close()
        asyncio.run(verify_target())

    async def asyncSetUp(self):
        import asyncpg
        self.pg_error = asyncpg.PostgresError
        self.admin = await asyncpg.connect(self.admin_url)
        self.processor = await asyncpg.connect(self.processor_url)
        self.runtime = await asyncpg.connect(self.runtime_url)
        self.org = uuid4()
        await self.admin.execute("INSERT INTO public.organizations(id,name) VALUES($1,'v14d-1b-test')", self.org)

    async def asyncTearDown(self):
        await self.runtime.close()
        await self.processor.close()
        await self.admin.close()

    async def evidence(self, *, amount="1.250000000000000000", currency="USD",
                       component="PROVIDER", record=None, version=None, digest_override=None):
        record = str(uuid4()) if record is None else record
        evidence_id = uuid4()
        return await self.admin.fetchrow("""WITH v AS (
          SELECT $1::uuid AS evidence_id,$2::uuid AS organization_id,'supplier-a'::varchar AS supplier_id,
            'adapter-a'::varchar AS source_system,'account-a'::varchar AS supplier_account_ref,
            $3::varchar AS external_record_id,'line-1'::varchar AS external_line_id,$4::varchar AS external_version,
            coalesce($4::varchar,'UNVERSIONED') AS source_version_key,NULL::varchar AS source_item_locator,
            NULL::varchar AS source_artifact_ref,NULL::bytea AS source_artifact_digest,
            NULL::timestamptz AS observed_at,NULL::timestamptz AS effective_at,
            statement_timestamp() AS ingested_at,$5::char(3) AS currency,$6::varchar AS amount_component,
            $7::numeric(50,18) AS reported_amount,NULL::uuid AS ingestion_actor_id,
            'SUPPLIER_ADAPTER'::varchar AS ingestion_channel), k AS (
          SELECT v.*,pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.jsonb_build_object(
            'schema_version','jous.supplier-economic-identity.v1','organization_id',organization_id,
            'supplier_id',supplier_id,'source_system',source_system,'supplier_account_ref',supplier_account_ref,
            'locator',pg_catalog.jsonb_build_object('external_record_id',external_record_id,
                                                    'external_line_id',external_line_id))::text,'UTF8')) AS source_identity_key
          FROM v), b AS (
          SELECT k.*,pg_catalog.jsonb_build_object(
            'schema_version','jous.supplier-economic-evidence.v1','organization_id',organization_id,
            'supplier_id',supplier_id,'source_system',source_system,'supplier_account_ref',supplier_account_ref,
            'external_record_id',external_record_id,'external_line_id',external_line_id,
            'external_version',external_version,'source_version_key',source_version_key,
            'source_item_locator',source_item_locator,'source_identity_key',pg_catalog.encode(source_identity_key,'hex'),
            'source_artifact_ref',source_artifact_ref,'source_artifact_digest',NULL,
            'observed_at',NULL,'effective_at',NULL,'currency',currency,'amount_component',amount_component,
            'reported_amount',reported_amount) AS canonical_evidence FROM k)
          INSERT INTO public.supplier_economic_evidence
            (supplier_economic_evidence_id,organization_id,supplier_id,source_system,supplier_account_ref,
             external_record_id,external_line_id,external_version,source_version_key,source_item_locator,
             source_identity_key,source_artifact_ref,source_artifact_digest,observed_at,effective_at,ingested_at,
             currency,amount_component,reported_amount,canonical_evidence,canonical_digest,ingestion_actor_id,ingestion_channel)
          SELECT evidence_id,organization_id,supplier_id,source_system,supplier_account_ref,external_record_id,
            external_line_id,external_version,source_version_key,source_item_locator,source_identity_key,
            source_artifact_ref,source_artifact_digest,observed_at,effective_at,ingested_at,currency,
            amount_component,reported_amount,canonical_evidence,
            coalesce($8::bytea,pg_catalog.sha256(pg_catalog.convert_to(canonical_evidence::text,'UTF8'))),
            ingestion_actor_id,ingestion_channel FROM b
          RETURNING supplier_economic_evidence_id,organization_id,source_identity_key,canonical_digest,
                    amount_component,currency,reported_amount""",
          evidence_id, self.org, record, version, currency, component, amount, digest_override)

    async def result(self, evidence, status, *, predecessor=None, receipt=None, organization=None,
                     computed_component=None, computed_currency=None, computed_amount=None,
                     variance=None, disposition="NOT_REQUIRED"):
        result_id = uuid4()
        policy_digest = b"p" * 32
        return await self.admin.fetchrow("""WITH e AS (
          SELECT * FROM public.supplier_economic_evidence WHERE supplier_economic_evidence_id=$1),
          x AS (SELECT e.*, coalesce($13::uuid,e.organization_id) AS result_org,
            $2::uuid AS result_id,$3::varchar AS result_status,$4::uuid AS receipt_id,
            $5::uuid AS predecessor_id,$6::varchar AS computed_component,$7::char(3) AS computed_currency,
            $8::numeric(50,18) AS computed_amount,$9::numeric(50,18) AS variance,
            $10::varchar AS disposition,$11::bytea AS policy_digest,$12::varchar AS policy_version
            FROM e), d AS (SELECT x.*,pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.jsonb_build_object(
            'schema_version','jous.economic-reconciliation-input.v1',
            'evidence_digest',pg_catalog.encode(canonical_digest,'hex'),
            'receipt_digest',CASE WHEN receipt_id IS NULL THEN NULL ELSE
              (SELECT pg_catalog.encode(canonical_digest,'hex') FROM public.economic_receipts
               WHERE economic_receipt_id=receipt_id) END,
            'policy_version',policy_version,'policy_digest',pg_catalog.encode(policy_digest,'hex'),
            'status',result_status,'reported_component',amount_component,'reported_currency',currency,
            'reported_amount',reported_amount,'computed_component',computed_component,
            'computed_currency',computed_currency,'computed_amount',computed_amount,'variance',variance
            )::text,'UTF8')) AS input_digest FROM x)
          INSERT INTO public.economic_reconciliation_results
            (economic_reconciliation_result_id,organization_id,supplier_economic_evidence_id,source_identity_key,
             economic_receipt_id,reconciliation_policy_version,reconciliation_policy_digest,input_digest,status,
             reported_component,reported_currency,reported_amount,computed_component,computed_currency,
             computed_amount,variance,disposition,predecessor_reconciliation_result_id)
          SELECT result_id,result_org,supplier_economic_evidence_id,source_identity_key,receipt_id,
            policy_version,policy_digest,input_digest,result_status,amount_component,currency,reported_amount,
            computed_component,computed_currency,computed_amount,variance,disposition,predecessor_id FROM d
          RETURNING economic_reconciliation_result_id""",
          evidence["supplier_economic_evidence_id"], result_id, status, receipt, predecessor,
          computed_component, computed_currency, computed_amount, variance, disposition,
          policy_digest, "policy.v1", organization)

    async def test_catalog_rls_privileges_and_role_boundary(self):
        rows = await self.admin.fetch("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,
          pg_catalog.pg_get_userbyid(c.relowner) AS owner FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='public' AND c.relname IN
            ('supplier_economic_evidence','economic_reconciliation_results') ORDER BY c.relname""")
        self.assertEqual([r["relname"] for r in rows],
                         ["economic_reconciliation_results", "supplier_economic_evidence"])
        self.assertTrue(all(r["relrowsecurity"] and r["relforcerowsecurity"] and r["owner"] == "postgres" for r in rows))
        for table in ("supplier_economic_evidence", "economic_reconciliation_results"):
            self.assertFalse(await self.admin.fetchval(
                "SELECT has_any_column_privilege('jous_runtime',$1,'SELECT')", "public." + table))
            self.assertFalse(await self.admin.fetchval(
                "SELECT has_table_privilege('jous_runtime',$1,'INSERT,UPDATE,DELETE,TRUNCATE')", "public." + table))
            self.assertTrue(await self.admin.fetchval(
                "SELECT has_table_privilege('jous_economic_processor',$1,'SELECT,INSERT')", "public." + table))
        with self.assertRaises(self.pg_error):
            await self.runtime.fetch("SELECT * FROM public.supplier_economic_evidence")
        with self.assertRaises(self.pg_error):
            await self.runtime.fetch("SELECT * FROM public.economic_reconciliation_results")

    async def test_evidence_replay_version_conflict_digest_and_immutability(self):
        row = await self.evidence(record="record-replay")
        self.assertEqual(len(bytes(row["canonical_digest"])), 32)
        with self.assertRaises(self.pg_error):
            await self.evidence(record="record-replay")
        with self.assertRaises(self.pg_error):
            await self.evidence(record="record-replay", amount="9")
        changed_version = await self.evidence(record="record-replay", version="v2", amount="9")
        self.assertNotEqual(row["supplier_economic_evidence_id"], changed_version["supplier_economic_evidence_id"])
        with self.assertRaises(self.pg_error):
            await self.evidence(record="bad-digest", digest_override=b"x" * 32)
        with self.assertRaises(self.pg_error):
            await self.evidence(record="negative", amount="-1")
        with self.assertRaises(self.pg_error):
            await self.admin.execute("UPDATE public.supplier_economic_evidence SET reported_amount=2 WHERE supplier_economic_evidence_id=$1",
                                     row["supplier_economic_evidence_id"])
        with self.assertRaises(self.pg_error):
            await self.admin.execute("DELETE FROM public.supplier_economic_evidence WHERE supplier_economic_evidence_id=$1",
                                     row["supplier_economic_evidence_id"])

    async def test_result_shapes_tenant_linearity_and_immutability(self):
        ev = await self.evidence(record="result-lineage")
        root = await self.result(ev, "UNMATCHED")
        self.assertIsNotNone(root)
        insufficient_evidence = await self.evidence(record="result-insufficient", currency="EUR")
        insufficient = await self.result(insufficient_evidence, "INSUFFICIENT_EVIDENCE")
        self.assertIsNotNone(insufficient)
        child = await self.result(ev, "UNALLOCATED", predecessor=root["economic_reconciliation_result_id"])
        self.assertIsNotNone(child)
        with self.assertRaises(self.pg_error):
            await self.result(ev, "INSUFFICIENT_EVIDENCE", predecessor=root["economic_reconciliation_result_id"])
        for status in ("MATCHED", "VARIANCE"):
            with self.subTest(status=status), self.assertRaises(self.pg_error):
                await self.result(ev, status, computed_component="PROVIDER", computed_currency="USD",
                                  computed_amount="1.25", variance="0" if status == "MATCHED" else "0.25")
        with self.assertRaises(self.pg_error):
            await self.result(ev, "WITHDRAWN")
        other_org = uuid4()
        await self.admin.execute("INSERT INTO public.organizations(id,name) VALUES($1,'v14d-1b-foreign')", other_org)
        with self.assertRaises(self.pg_error):
            await self.result(ev, "UNMATCHED", organization=other_org)
        foreign_evidence = await self.evidence(record="foreign-lineage")
        with self.assertRaises(self.pg_error):
            await self.result(foreign_evidence, "UNMATCHED", predecessor=root["economic_reconciliation_result_id"])
        with self.assertRaises(self.pg_error):
            await self.admin.execute("UPDATE public.economic_reconciliation_results SET status='MATCHED' WHERE economic_reconciliation_result_id=$1",
                                     root["economic_reconciliation_result_id"])
        with self.assertRaises(self.pg_error):
            await self.admin.execute("DELETE FROM public.economic_reconciliation_results WHERE economic_reconciliation_result_id=$1",
                                     root["economic_reconciliation_result_id"])
        self.assertEqual(await self.admin.fetchval("SELECT count(*) FROM public.economic_reconciliation_results WHERE organization_id=$1", self.org), 3)
        self.assertEqual(await self.admin.fetchval("""SELECT count(*) FROM public.economic_reconciliation_results
          WHERE organization_id=$1 AND economic_reconciliation_result_id=$2 AND status='UNMATCHED'
            AND predecessor_reconciliation_result_id IS NULL""", self.org,
          root["economic_reconciliation_result_id"]), 1)
        self.assertEqual(await self.admin.fetchval("""SELECT count(*) FROM public.economic_reconciliation_results
          WHERE organization_id=$1 AND economic_reconciliation_result_id=$2 AND status='UNALLOCATED'
            AND predecessor_reconciliation_result_id=$3""", self.org,
          child["economic_reconciliation_result_id"], root["economic_reconciliation_result_id"]), 1)
        self.assertEqual(await self.admin.fetchval("""SELECT count(*) FROM public.economic_reconciliation_results
          WHERE organization_id=$1 AND predecessor_reconciliation_result_id=$2""", self.org,
          root["economic_reconciliation_result_id"]), 1)
        self.assertEqual(await self.admin.fetchval("""SELECT count(*) FROM public.economic_reconciliation_results
          WHERE organization_id=$1 AND economic_reconciliation_result_id=$2
            AND status='INSUFFICIENT_EVIDENCE' AND predecessor_reconciliation_result_id IS NULL""", self.org,
          insufficient["economic_reconciliation_result_id"]), 1)


if __name__ == "__main__":
    unittest.main()
