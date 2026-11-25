import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "services/api/migrations/versions/0011_pre_dispatch_economic_authority.py"
SPEC = importlib.util.spec_from_file_location("pre_dispatch_economic_authority", PATH)
MIGRATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATION)


class PreDispatchEconomicAuthorityMigrationTests(unittest.TestCase):
    def test_revision_is_additive_after_0010(self):
        self.assertEqual(MIGRATION.revision, "0011_pre_dispatch_auth")
        self.assertEqual(MIGRATION.down_revision, "0010_reconciliation_evidence")

    def test_processor_receives_only_task_binding_columns(self):
        source = PATH.read_text(encoding="utf-8")
        grant = "GRANT SELECT (id,organization_id,project_id,actor_user_id,dispatch_claim_id,dispatch_deadline_at)"
        self.assertIn(grant, source)
        self.assertNotIn("GRANT SELECT ON public.tasks", source)
        self.assertIn("jous_tasks_economic_processor_dispatch_claim_select", source)
        self.assertIn("dispatch_deadline_at > pg_catalog.statement_timestamp()", source)

    def test_pre_dispatch_decision_policy_binds_task_and_funding(self):
        source = PATH.read_text(encoding="utf-8")
        for fragment in (
            "jous_route_decisions_pre_dispatch_economic_select",
            "t.id=route_decisions.task_id",
            "t.organization_id=route_decisions.organization_id",
            "t.project_id=route_decisions.project_id",
            "t.actor_user_id=route_decisions.actor_user_id",
            "t.dispatch_claim_id=route_decisions.dispatch_claim_id",
            "a.funding_authority_id=route_decisions.funding_authority_id",
            "a.authority_version=route_decisions.funding_authority_version",
            "a.authority_digest=route_decisions.funding_authority_digest",
            "a.route_id=route_decisions.selected_route_id",
            "a.route_version=route_decisions.selected_route_version",
        ):
            self.assertIn(fragment, source)
        self.assertIn(".replace(\"{claim}\", _CLAIM)", source)
        self.assertNotIn("{claim}", MIGRATION._DECISION_SELECT)

    def test_claim_is_transaction_local_and_malformed_values_fail_closed(self):
        source = PATH.read_text(encoding="utf-8")
        self.assertIn("current_setting('jous.dispatch_claim_id', true)", source)
        self.assertIn("ELSE NULL", source)
        self.assertNotIn("SECURITY DEFINER", source.upper())
        self.assertNotIn("BYPASSRLS", source.upper())

    def test_original_0009_post_usage_policy_is_not_redefined(self):
        v0009 = (ROOT / "services/api/migrations/versions/0009_economic_ledger_core.py").read_text(encoding="utf-8")
        policy = 'CREATE POLICY jous_route_decisions_economic_select ON public.route_decisions AS PERMISSIVE FOR SELECT TO jous_economic_processor USING (EXISTS (SELECT 1 FROM public.usage_events u WHERE u.route_decision_id=route_decisions.task_id))'
        self.assertIn(policy, v0009)
        self.assertNotIn("jous_route_decisions_economic_select", PATH.read_text(encoding="utf-8"))

    def test_downgrade_removes_only_new_policies_and_task_column_grant(self):
        source = PATH.read_text(encoding="utf-8")
        self.assertIn("DROP POLICY jous_route_decisions_pre_dispatch_economic_select", source)
        self.assertIn("DROP POLICY jous_tasks_economic_processor_dispatch_claim_select", source)
        self.assertIn("REVOKE SELECT (id,organization_id,project_id,actor_user_id,dispatch_claim_id,dispatch_deadline_at)", source)
        self.assertNotIn("DROP POLICY jous_route_decisions_economic_select", source)


if __name__ == "__main__":
    unittest.main()
