"""Offline contract checks for the pre-migration Jous role bootstrap."""
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "services/api/infrastructure/runtime_roles.sql"
README = ROOT / "services/api/infrastructure/README.md"


class RuntimeRoleBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = BOOTSTRAP.read_text(encoding="utf-8")
        cls.doc = README.read_text(encoding="utf-8")

    def test_processor_role_has_exact_login_attributes_and_no_password(self):
        self.assertRegex(
            self.sql,
            r"CREATE ROLE jous_economic_processor LOGIN NOSUPERUSER NOBYPASSRLS "
            r"NOCREATEDB\s+NOCREATEROLE NOREPLICATION NOINHERIT;",
        )
        processor_create = self.sql.split("CREATE ROLE jous_economic_processor", 1)[1].split(";", 1)[0]
        for forbidden in ("SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS", "INHERIT", "PASSWORD"):
            self.assertNotRegex(processor_create, rf"(?<!NO){forbidden}")
        self.assertNotRegex(self.sql, r"(?i)\bPASSWORD\s*['\"]")

    def test_processor_has_no_memberships_ownership_or_extra_schema_access(self):
        self.assertIn("WHERE m.member=r.oid OR m.roleid=r.oid", self.sql)
        self.assertIn("WHERE c.relowner=r.oid", self.sql)
        self.assertIn("WHERE n.nspowner=r.oid", self.sql)
        self.assertIn("WHERE p.proowner=r.oid", self.sql)
        self.assertIn("WHERE t.typowner=r.oid", self.sql)
        self.assertIn("WHERE d.datdba=r.oid", self.sql)
        self.assertIn("GRANT USAGE ON SCHEMA public TO jous_economic_processor", self.sql)
        self.assertIn("NOT pg_catalog.has_schema_privilege(r.rolname,'public','CREATE')", self.sql)
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+CREATE\s+ON\s+SCHEMA\s+public\s+TO\s+jous_economic_processor")
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+[^;]*ON\s+(?:TABLE\s+)?public\.[^;]*TO\s+jous_economic_processor")
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+[^;]*ON\s+SCHEMA\s+jous_security\s+TO\s+jous_economic_processor")

    def test_existing_processor_is_verified_without_repair(self):
        self.assertIn("Existing economic processor role state requires review", self.sql)
        self.assertIn("IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles", self.sql)
        self.assertIn("AND r.rolcanlogin AND NOT r.rolinherit AND NOT r.rolsuper", self.sql)
        self.assertIn("AND NOT r.rolcreatedb AND NOT r.rolcreaterole", self.sql)
        self.assertIn("AND NOT r.rolreplication AND NOT r.rolbypassrls", self.sql)
        self.assertIn("AND NOT EXISTS (\n        SELECT 1 FROM pg_catalog.pg_auth_members", self.sql)

    def test_legacy_role_contracts_remain_and_processor_precedes_0009(self):
        self.assertRegex(self.sql, r"CREATE ROLE jous_runtime LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB\s+NOCREATEROLE NOREPLICATION NOINHERIT;")
        self.assertRegex(self.sql, r"CREATE ROLE jous_security_reader NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB\s+NOCREATEROLE NOREPLICATION NOINHERIT;")
        versions = ROOT / "services/api/migrations/versions"
        earlier = "\n".join((versions / f"{i:04d}_{name}.py").read_text(encoding="utf-8")
                             for i, name in enumerate(("identity_project", "runtime_rls", "project_tasks_executions",
                                 "product_relation_acl_hardening", "route_economics", "snapshot_binding",
                                 "usage_events", "usage_event_acl_hardening"), start=1))
        self.assertNotIn("jous_economic_processor", earlier)
        migration_0009 = (versions / "0009_economic_ledger_core.py").read_text(encoding="utf-8")
        self.assertIn("jous_economic_processor", migration_0009)
        self.assertIn("jous_economic_processor must exist before migration 0009", self.sql)
        self.assertIn("0001-0008", self.doc)
        self.assertIn("before 0009", self.doc)

    def test_cached_input_acl_gap_is_explicitly_deferred_to_dev1b(self):
        doc = " ".join(self.doc.split())
        self.assertIn("`economic_receipts` reads `usage_events.cached_input_tokens`", doc)
        self.assertIn("processor ACL through migration 0016 does not grant that column", doc)
        self.assertIn("DEV.1B", doc)
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+SELECT\s*\([^)]*cached_input_tokens")


if __name__ == "__main__":
    unittest.main()
