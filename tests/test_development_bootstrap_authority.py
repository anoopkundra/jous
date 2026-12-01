"""Offline boundary tests for the pre-Step-7 Development bootstrap."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api import migration_transport, runtime_transport
from jous_api.config import (
    ConfigurationError, MigrationSettings, Settings,
    load_migration_settings, load_settings,
)
from jous_api.main import create_app
from jous_api.database_target import PRODUCTION_TARGET
from jous_api.development_bootstrap import (
    BootstrapPurpose,
    BootstrapRejected,
    DevelopmentBootstrapAuthority,
    DevelopmentBootstrapTarget,
    INITIAL_CHECKPOINT,
    authorize_checkpoint_verification,
    authorize_migration,
    authorize_read_only_evidence,
    read_only_evidence_transaction,
    resolve_alembic_authority,
    resolve_bootstrap_authority,
    resolve_bootstrap_target,
)
from jous_api.step7_execution_authority import (
    Step7AuthorityRejected,
    resolve_step7_authority,
)


DEV_IDENTITY = {
    "environment": "development",
    "project_ref": "devprojectref1234567",
    "host": "aws-0-test-region.pooler.supabase.com",
    "port": 5432,
    "database": "postgres",
    "transport_mode": "supabase_session_pooler",
    "runtime_role": "jous_runtime",
    "migration_role": "postgres",
    "economic_processor_role": "jous_economic_processor",
    "ca_sha256": "1" * 64,
}
DEV_IDENTITY_JSON = json.dumps(DEV_IDENTITY, sort_keys=True, separators=(",", ":"))
DEV_ADMIN_URL = ("postgresql://postgres.devprojectref1234567:synthetic@"
                 "aws-0-test-region.pooler.supabase.com:5432/postgres")
DEV_RUNTIME_URL = ("postgresql://jous_runtime.devprojectref1234567:synthetic@"
                   "aws-0-test-region.pooler.supabase.com:5432/postgres")
DEV_PROCESSOR_URL = ("postgresql://jous_economic_processor.devprojectref1234567:synthetic@"
                     "aws-0-test-region.pooler.supabase.com:5432/postgres")


class DevelopmentBootstrapTargetTests(unittest.TestCase):
    def test_development_identity_is_explicit_and_has_no_step7_digest(self):
        target = resolve_bootstrap_target("development", DEV_IDENTITY_JSON)
        self.assertIs(type(target), DevelopmentBootstrapTarget)
        self.assertEqual(target.environment, "development")
        self.assertEqual(target.ca_sha256, "1" * 64)
        self.assertFalse(hasattr(target, "step7_manifest_sha256"))

    def test_target_shape_is_closed_and_not_derived_from_url(self):
        for update in (
            {"host": "arbitrary.invalid"}, {"project_ref": "bad"},
            {"port": 6543}, {"database": "other"},
            {"transport_mode": "direct"}, {"runtime_role": "postgres"},
            {"migration_role": "jous_runtime"},
            {"economic_processor_role": "jous_runtime"},
            {"ca_sha256": "bad"}, {"step7_manifest_sha256": "2" * 64},
        ):
            candidate = {**DEV_IDENTITY, **update}
            with self.subTest(update=tuple(update)), self.assertRaises(BootstrapRejected):
                resolve_bootstrap_target("development", json.dumps(candidate))
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_target("development", DEV_ADMIN_URL)

    def test_production_unknown_and_cross_environment_are_rejected(self):
        production_without_step7 = {
            key: value for key, value in PRODUCTION_TARGET.__dict__.items()
            if key != "step7_manifest_sha256"
        }
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_target("production", json.dumps(production_without_step7))
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_target("test", DEV_IDENTITY_JSON)
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_target("development", json.dumps(
                {**DEV_IDENTITY, "environment": "production"}))

    def test_bootstrap_target_cannot_resolve_step7(self):
        target = resolve_bootstrap_target("development", DEV_IDENTITY_JSON)
        with self.assertRaises(Step7AuthorityRejected) as error:
            resolve_step7_authority(target)
        self.assertEqual(str(error.exception), "DATABASE_TARGET_CONTRACT_REQUIRED")
        with self.assertRaises(Step7AuthorityRejected) as error:
            resolve_step7_authority(
                __import__("jous_api.database_target", fromlist=["DatabaseTargetContract"])
                .DatabaseTargetContract(**DEV_IDENTITY, step7_manifest_sha256="2" * 64))
        self.assertEqual(str(error.exception), "NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY")


class DevelopmentBootstrapPurposeTests(unittest.TestCase):
    def test_only_closed_bootstrap_purposes_are_resolvable(self):
        for purpose in BootstrapPurpose:
            authority = resolve_bootstrap_authority("development", DEV_IDENTITY_JSON, purpose)
            self.assertIs(type(authority), DevelopmentBootstrapAuthority)
            self.assertEqual(authority.target.environment, "development")
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_authority("development", DEV_IDENTITY_JSON, "upgrade_head")
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_authority("production", DEV_IDENTITY_JSON,
                                        BootstrapPurpose.PREFLIGHT)
        with self.assertRaises(BootstrapRejected):
            DevelopmentBootstrapAuthority(
                resolve_bootstrap_target("development", DEV_IDENTITY_JSON),
                BootstrapPurpose.MIGRATE_TO_0001, INITIAL_CHECKPOINT, True)
        with self.assertRaises((AttributeError, TypeError)):
            authority.purpose = BootstrapPurpose.PREFLIGHT

    def test_migration_ceiling_accepts_only_exact_upgrade_to_0001(self):
        authority = resolve_bootstrap_authority(
            "development", DEV_IDENTITY_JSON, BootstrapPurpose.MIGRATE_TO_0001)
        self.assertEqual(authorize_migration(authority, command="upgrade",
            revision=INITIAL_CHECKPOINT, current_revision=None), INITIAL_CHECKPOINT)
        self.assertEqual(authorize_migration(authority, command="upgrade",
            revision=INITIAL_CHECKPOINT, current_revision=INITIAL_CHECKPOINT), INITIAL_CHECKPOINT)
        for command, revision, current in (
            ("upgrade", "0002_runtime_rls", None),
            ("upgrade", "0003_project_tasks_executions", None),
            ("upgrade", "head", None), ("upgrade", "arbitrary", None),
            ("downgrade", INITIAL_CHECKPOINT, None),
            ("upgrade", INITIAL_CHECKPOINT, "0002_runtime_rls"),
            ("upgrade", INITIAL_CHECKPOINT, "UNEXPECTED_REVISION_STATE"),
        ):
            with self.subTest(command=command, revision=revision, current=current), \
                    self.assertRaises(BootstrapRejected):
                authorize_migration(authority, command=command,
                    revision=revision, current_revision=current)
        for command in ("downgrade", "stamp", "merge", "revision", None):
            with self.subTest(command=command), self.assertRaises(BootstrapRejected):
                resolve_alembic_authority("development", DEV_IDENTITY_JSON,
                    "development_bootstrap", command=command, revision=INITIAL_CHECKPOINT)

    def test_alembic_selector_accepts_only_upgrade_0001_or_read_only_current(self):
        upgrade = resolve_alembic_authority("development", DEV_IDENTITY_JSON,
            "development_bootstrap", command="upgrade", revision=INITIAL_CHECKPOINT)
        authorize_migration(upgrade, command="upgrade", revision=INITIAL_CHECKPOINT,
                            current_revision=None)
        current = resolve_alembic_authority("development", DEV_IDENTITY_JSON,
            "development_bootstrap", command="current", revision=None)
        self.assertEqual(authorize_checkpoint_verification(current, command="current",
            revision=None, current_revision=INITIAL_CHECKPOINT), INITIAL_CHECKPOINT)
        with self.assertRaises(BootstrapRejected):
            authorize_checkpoint_verification(current, command="current", revision=None,
                                              current_revision=None)
        with self.assertRaises(BootstrapRejected):
            resolve_alembic_authority("development", DEV_IDENTITY_JSON,
                "standard", command="upgrade", revision=INITIAL_CHECKPOINT)
        # Alembic exposes its default head as the revision argument for `current`;
        # the observed DB revision is still required to equal 0001.
        current = resolve_alembic_authority("development", DEV_IDENTITY_JSON,
            "development_bootstrap", command="current",
            revision="0017_processor_cached_input_acl")
        self.assertEqual(authorize_checkpoint_verification(current,
            command="current", revision=None, current_revision=INITIAL_CHECKPOINT),
            INITIAL_CHECKPOINT)

    def test_read_only_evidence_requires_exact_0001_and_read_only_transaction(self):
        authority = resolve_bootstrap_authority("development", DEV_IDENTITY_JSON,
                                                BootstrapPurpose.READ_ONLY_EVIDENCE)
        self.assertFalse(authority.writes_allowed)
        self.assertTrue(authorize_read_only_evidence(authority,
            current_revision=INITIAL_CHECKPOINT, read_only=True))
        for revision, read_only in ((None, True), ("0002_runtime_rls", True),
                                    (INITIAL_CHECKPOINT, False)):
            with self.subTest(revision=revision, read_only=read_only), \
                    self.assertRaises(BootstrapRejected):
                authorize_read_only_evidence(authority, current_revision=revision,
                                             read_only=read_only)

    def test_read_only_evidence_transaction_forces_read_only_and_rolls_back(self):
        class Result:
            def __init__(self, scalar=None, values=()):
                self.scalar, self.values = scalar, values
            def scalar_one(self):
                return self.scalar
            def scalars(self):
                return iter(self.values)

        class Transaction:
            is_active = True
            def __init__(self):
                self.rolled_back = False
            def rollback(self):
                self.rolled_back = True
                self.is_active = False

        class Connection:
            def __init__(self, revision):
                self.revision = revision
                self.transaction = Transaction()
                self.statements = []
            def begin(self):
                return self.transaction
            def exec_driver_sql(self, statement):
                self.statements.append(statement)
                if statement.startswith("SET TRANSACTION"):
                    return Result()
                if "to_regclass" in statement:
                    return Result(scalar=True)
                return Result(values=[self.revision])

        authority = resolve_bootstrap_authority("development", DEV_IDENTITY_JSON,
                                                BootstrapPurpose.READ_ONLY_EVIDENCE)
        connection = Connection(INITIAL_CHECKPOINT)
        with read_only_evidence_transaction(connection, authority) as observed:
            self.assertIs(observed, connection)
            self.assertEqual(connection.statements[0], "SET TRANSACTION READ ONLY")
        self.assertTrue(connection.transaction.rolled_back)
        bad = Connection("0002_runtime_rls")
        with self.assertRaises(BootstrapRejected):
            with read_only_evidence_transaction(bad, authority):
                self.fail("invalid checkpoint must not yield")
        self.assertTrue(bad.transaction.rolled_back)


class RuntimeAndMigrationIsolationTests(unittest.TestCase):
    def test_runtime_and_processor_settings_reject_bootstrap_identity(self):
        for url in (DEV_RUNTIME_URL, DEV_PROCESSOR_URL):
            with self.subTest(url_role=url.split("://", 1)[1].split(":", 1)[0]), \
                    self.assertRaises(ValidationError):
                Settings(environment="development", database_url=url,
                         economic_processor_database_url=(
                             DEV_PROCESSOR_URL if "jous_runtime" in url else None),
                         database_target_contract=DEV_IDENTITY_JSON)

    def test_migration_settings_require_explicit_bootstrap_purpose(self):
        with self.assertRaises(ConfigurationError):
            load_migration_settings({
                "JOUS_MIGRATION_DATABASE_URL": DEV_ADMIN_URL,
                "JOUS_ENVIRONMENT": "development",
                "JOUS_DATABASE_TARGET_CONTRACT": DEV_IDENTITY_JSON,
            })
        settings = load_migration_settings({
            "JOUS_MIGRATION_DATABASE_URL": DEV_ADMIN_URL,
            "JOUS_ENVIRONMENT": "development",
            "JOUS_MIGRATION_PURPOSE": "development_bootstrap",
            "JOUS_DATABASE_TARGET_CONTRACT": DEV_IDENTITY_JSON,
            "JOUS_DATABASE_CA_FILE": "synthetic-ca-path",
        })
        self.assertIsInstance(settings, MigrationSettings)
        self.assertEqual(settings.migration_purpose, "development_bootstrap")
        self.assertEqual(settings.environment, "development")
        with patch.object(Path, "read_text", return_value="synthetic-ca"), \
             patch.object(runtime_transport, "pinned_context", return_value=object()) as pin:
            connection_args = migration_transport.connection_arguments(settings)
        self.assertIn("ssl", connection_args)
        self.assertEqual(pin.call_args.args[0], "synthetic-ca")
        self.assertEqual(pin.call_args.args[1],
                         resolve_bootstrap_target("development", DEV_IDENTITY_JSON))

    def test_runtime_loader_does_not_consume_migration_purpose(self):
        runtime = load_settings({
            "JOUS_ENVIRONMENT": "development",
            "JOUS_MIGRATION_PURPOSE": "development_bootstrap",
        })
        self.assertIsNone(runtime.database_url)
        self.assertFalse(hasattr(runtime, "migration_purpose"))
        with self.assertRaises(ValidationError):
            Settings(environment="development", database_url=DEV_RUNTIME_URL,
                     database_target_contract=DEV_IDENTITY_JSON)
        with self.assertRaises(ValidationError):
            Settings(environment="development",
                     economic_processor_database_url=DEV_PROCESSOR_URL,
                     database_target_contract=DEV_IDENTITY_JSON)

    def test_fastapi_factory_rejects_bootstrap_migration_settings(self):
        settings = load_migration_settings({
            "JOUS_MIGRATION_DATABASE_URL": DEV_ADMIN_URL,
            "JOUS_ENVIRONMENT": "development",
            "JOUS_MIGRATION_PURPOSE": "development_bootstrap",
            "JOUS_DATABASE_TARGET_CONTRACT": DEV_IDENTITY_JSON,
        })
        database_factory = Mock()
        with self.assertRaisesRegex(ConfigurationError,
                                    "cannot configure the application"):
            create_app(settings, database_factory=database_factory)
        database_factory.assert_not_called()


class MigrationEnvironmentGateWiringTests(unittest.TestCase):
    def test_alembic_environment_gates_before_database_and_before_migration(self):
        source = (ROOT / "services/api/migrations/env.py").read_text(encoding="utf-8")
        online = source.split("async def run_online():", 1)[1].split("\ndef main():", 1)[0]
        self.assertLess(online.index("_development_command_authority"),
                        online.index("settings = load_migration_settings()"))
        self.assertLess(online.index("authorize_migration"),
                        online.index("database = Database(settings)"))
        sync = source.split("def run_migrations(connection):", 1)[1].split(
            "\ndef _alembic_command_name", 1)[0]
        self.assertLess(sync.index("_current_revision_without_creating_table"),
                        sync.index("context.configure"))
        self.assertIn("DEVELOPMENT_CONNECTION_INJECTION_REJECTED", source)


if __name__ == "__main__":
    unittest.main()
