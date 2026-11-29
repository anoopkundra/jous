"""Static contract tests for the V1.4D-1B reconciliation schema."""
import importlib.util
import unittest
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = ROOT / "services/api/migrations/versions/0010_reconciliation_evidence.py"
INI = ROOT / "services/api/alembic.ini"


class ReconciliationEvidenceSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("reconciliation_evidence_migration", MIGRATION_PATH)
        cls.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.migration)
        cls.sql = "\n".join(cls.migration.UPGRADE_SQL)

    def test_migration_is_linear_successor_of_v1_4c(self):
        scripts = ScriptDirectory.from_config(Config(str(INI)))
        self.assertEqual(scripts.get_heads(), ["0017_processor_cached_input_acl"])
        self.assertEqual((self.migration.revision, self.migration.down_revision),
                         ("0010_reconciliation_evidence", "0009_economic_ledger_core"))
        self.assertEqual(len(scripts.get_revisions("heads")), 1)

    def test_only_the_two_authorized_relations_are_created(self):
        creates = [line.strip() for line in self.sql.splitlines()
                   if line.strip().startswith("CREATE TABLE public.")]
        self.assertEqual(creates, [
            "CREATE TABLE public.supplier_economic_evidence (",
            "CREATE TABLE public.economic_reconciliation_results (",
        ])
        self.assertNotRegex(self.sql, r"(?i)CREATE\s+TABLE\s+public\.(project_economics|customer_charges|rewards|balances)")

    def test_evidence_identity_replay_and_immutable_source_contract(self):
        self.assertIn("numeric(50,18) NOT NULL", self.sql)
        self.assertIn("reported_amount>=0", self.sql)
        self.assertIn("amount_component IN ('PROVIDER','GATEWAY','TOTAL')", self.sql)
        self.assertIn("source_identity_key=pg_catalog.sha256", self.sql)
        self.assertIn("UNIQUE\n        (organization_id,supplier_id,source_system,supplier_account_ref,source_identity_key,source_version_key)", self.sql)
        self.assertIn("source_version_key=coalesce(external_version,'UNVERSIONED')", self.sql)
        self.assertIn("canonical_digest=pg_catalog.sha256", self.sql)
        self.assertIn("canonical_evidence=pg_catalog.jsonb_build_object", self.sql)
        self.assertIn("supplier_economic_evidence_immutable BEFORE UPDATE OR DELETE", self.sql)
        self.assertIn("supplier_economic_evidence_no_truncate BEFORE TRUNCATE", self.sql)
        self.assertIn("__NO_ACCOUNT__", self.sql)
        self.assertNotRegex(self.sql, r"(?i)raw_payload|api_key|access_token|secret_value")

    def test_reconciliation_status_and_exact_comparison_shapes(self):
        status_shape = next(s for s in self.migration.UPGRADE_SQL
                            if "ck_economic_reconciliation_status_shape" in s)
        for status in ("MATCHED", "VARIANCE", "UNMATCHED", "UNALLOCATED",
                       "INSUFFICIENT_EVIDENCE", "WITHDRAWN"):
            self.assertIn(status, status_shape)
        self.assertIn("variance=reported_amount-computed_amount", self.sql)
        self.assertIn("variance=0", status_shape)
        self.assertIn("variance<>0", status_shape)
        self.assertIn("reported_currency='USD'", status_shape)
        self.assertIn("computed_currency='USD'", status_shape)
        self.assertIn("computed_component=reported_component", status_shape)
        self.assertIn("economic_receipt_id IS NULL", status_shape)
        self.assertIn("predecessor_reconciliation_result_id IS NOT NULL", status_shape)

    def test_variance_disposition_is_separate_and_append_only(self):
        self.assertIn("disposition IN ('PENDING','ACCEPTED','REJECTED')", self.sql)
        self.assertIn("disposition_actor_id IS NOT NULL", self.sql)
        self.assertIn("disposition_at IS NOT NULL", self.sql)
        self.assertIn("disposition_reference IS NOT NULL", self.sql)
        self.assertIn("Variance disposition must be an immutable successor", self.sql)
        self.assertIn("NEW.disposition IN ('ACCEPTED','REJECTED')", self.sql)
        self.assertIn("economic_reconciliation_results_immutable BEFORE UPDATE OR DELETE", self.sql)
        self.assertNotIn("CREATE TABLE public.economic_reconciliation_dispositions", self.sql)

    def test_lineage_is_tenant_and_source_bound_and_cannot_branch(self):
        self.assertIn("uq_economic_reconciliation_result_single_successor UNIQUE", self.sql)
        self.assertIn("uq_economic_reconciliation_result_root ON public.economic_reconciliation_results", self.sql)
        self.assertIn("fk_economic_reconciliation_evidence_binding FOREIGN KEY", self.sql)
        self.assertIn("fk_economic_reconciliation_predecessor_binding FOREIGN KEY", self.sql)
        self.assertIn("economic_receipt_id=NEW.economic_receipt_id AND organization_id=NEW.organization_id", self.sql)
        self.assertIn("predecessor is not the current lineage leaf", self.sql)
        self.assertIn("source_identity_key", self.sql)

    def test_security_is_force_rls_invoker_only_and_runtime_has_no_access(self):
        for table in ("supplier_economic_evidence", "economic_reconciliation_results"):
            self.assertIn(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY", self.sql)
            self.assertIn(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY", self.sql)
        self.assertIn("TO jous_economic_processor USING (true)", self.sql)
        self.assertIn("GRANT INSERT (", self.sql)
        self.assertIn("FROM PUBLIC,anon,authenticated,service_role,jous_runtime,jous_security_reader,jous_economic_processor", self.sql)
        self.assertIn("CREATE FUNCTION public.guard_reconciliation_append_only() RETURNS trigger\nLANGUAGE plpgsql SECURITY INVOKER", self.sql)
        self.assertIn("CREATE FUNCTION public.prepare_economic_reconciliation_result() RETURNS trigger\nLANGUAGE plpgsql SECURITY INVOKER", self.sql)
        self.assertNotRegex(self.sql, r"(?i)SECURITY\s+DEFINER")
        self.assertNotRegex(self.sql, r"(?i)\bSET\s+ROLE\b")
        self.assertNotRegex(self.sql, r"(?im)^\s*CREATE\s+ROLE\b")

    def test_0009_contract_and_role_membership_compatibility_are_not_rewritten(self):
        self.assertIn("Expected migration revision 0009_economic_ledger_core", self.sql)
        self.assertIn("m.member<>(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='postgres')", self.sql)
        self.assertIn("m.inherit_option OR m.set_option", self.sql)
        self.assertIn("m.roleid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor')", self.sql)
        self.assertIn("COMPUTED_JOUS_COST_V1", Path(ROOT / "services/api/migrations/versions/0009_economic_ledger_core.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
