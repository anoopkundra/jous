"""Offline tests for the one-operation Development migration capability."""
import asyncio
import ast
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from alembic import command
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/infrastructure"))

from jous_api.config import (
    ConfigurationError, ControlledDevelopmentMigrationSettings,
    load_controlled_development_migration_settings, load_settings,
)
from jous_api.database_target import DEVELOPMENT_TARGET_IDENTITY
from jous_api.development_migration_authority import (
    START_REVISION, TARGET_REVISION, ControlledDevelopmentMigrationAuthority,
    DevelopmentMigrationRejected, validate_authority,
)
from run_development_migration import (
    DevelopmentMigrationHold, _definition_map_matches, _economic_acl_matches,
    _published_contract, _role_snapshot_security_valid, _role_state_matches,
    _runtime_price_grants_match,
    _security_reader_price_access_denied,
    _run_alembic_and_certify, _verify_exact_catalog_contract,
    execute_operation,
)
import run_development_migration as operator_runner
from jous_api import migration_transport, development_migration_authority


_ROLE_ATTRIBUTES = {
    "anon": (False, False, False, False, False, False, True),
    "authenticated": (False, False, False, False, False, False, True),
    "jous_economic_processor": (True, False, False, False, False, False, False),
    "jous_runtime": (True, False, False, False, False, False, False),
    "jous_security_reader": (False, False, False, False, False, False, False),
    "service_role": (False, False, True, False, False, False, True),
}
_ROLE_OIDS = {"anon": 16484, "authenticated": 16485, "service_role": 16486,
              "postgres": 16388, "authenticator": 16487,
              "supabase_realtime_admin": 17270, "jous_runtime": 17756,
              "jous_security_reader": 17758, "jous_economic_processor": 34531}


def _member(granted, member, *, grantor="supabase_admin", grantor_oid=10,
            grantor_super=True, admin=True, inherit=False, set_option=False):
    return (_ROLE_OIDS.get(granted, 19001), _ROLE_OIDS.get(member, 19002), grantor_oid,
            granted, member, grantor, grantor_super, admin, inherit, set_option)


def _role_runtime_memberships():
    return [_member("jous_runtime", "postgres"),
            _member("jous_security_reader", "postgres")]


def _role_fixture(*, memberships=None, r1=False):
    rows = [(name, *attributes) for name, attributes in _ROLE_ATTRIBUTES.items()]
    if memberships is None:
        memberships = _role_runtime_memberships()
    if r1:
        memberships = [
            _member("anon", "authenticator", admin=False, inherit=False, set_option=True),
            _member("authenticated", "authenticator", admin=False, inherit=False, set_option=True),
            _member("service_role", "authenticator", admin=False, inherit=False, set_option=True),
            _member("anon", "postgres", admin=True, inherit=True, set_option=True),
            _member("authenticated", "postgres", admin=True, inherit=True, set_option=True),
            _member("jous_economic_processor", "postgres"),
            *_role_runtime_memberships(),
            _member("service_role", "postgres", admin=True, inherit=True, set_option=True),
            _member("anon", "supabase_realtime_admin", admin=False, inherit=False, set_option=True),
            _member("authenticated", "supabase_realtime_admin", admin=False, inherit=False,
                    set_option=True),
            _member("service_role", "supabase_realtime_admin", admin=False, inherit=False,
                    set_option=True),
        ]
    return {"roles": rows, "memberships": list(memberships)}


def operator_issued_authority():
    captured = []
    settings = SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: "postgresql://unused"))
    fake_engine = SimpleNamespace(dispose=lambda: asyncio.sleep(0))
    async def capture_execute(_engine, authority):
        captured.append(authority)
        return None
    with patch.dict(os.environ, {}, clear=False), \
         patch.object(operator_runner, "load_controlled_development_migration_settings",
                      side_effect=lambda authority: (captured.append(authority), settings)[1]), \
         patch.object(operator_runner.migration_transport, "connection_arguments", return_value={}), \
         patch.object(operator_runner, "create_async_engine", return_value=fake_engine), \
         patch.object(operator_runner, "execute_operation", side_effect=capture_execute):
        asyncio.run(operator_runner._run_from_process_environment())
    return captured[0]


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.authority = operator_issued_authority()

    def test_only_exact_operation_is_authorized(self):
        self.assertEqual(validate_authority(self.authority, environment="development",
            command="upgrade", target=TARGET_REVISION, current_revision=START_REVISION),
            TARGET_REVISION)
        for environment, command, target, current in (
            ("production", "upgrade", TARGET_REVISION, START_REVISION),
            ("development", "downgrade", TARGET_REVISION, START_REVISION),
            ("development", "stamp", TARGET_REVISION, START_REVISION),
            ("development", "upgrade", "head", START_REVISION),
            ("development", "upgrade", "0017_processor_cached_input_acl", START_REVISION),
            ("development", "upgrade", TARGET_REVISION, "0017_processor_cached_input_acl"),
        ):
            with self.subTest(environment=environment, command=command, target=target), \
                    self.assertRaises(DevelopmentMigrationRejected):
                validate_authority(self.authority, environment=environment, command=command,
                                   target=target, current_revision=current)

    def test_authority_is_sealed_immutable_and_secret_free(self):
        with self.assertRaises(DevelopmentMigrationRejected):
            development_migration_authority._issue_for_operator_runner()
        with self.assertRaises(DevelopmentMigrationRejected):
            ControlledDevelopmentMigrationAuthority("development", "controlled_managed_migration",
                "upgrade", START_REVISION, TARGET_REVISION, DEVELOPMENT_TARGET_IDENTITY)
        self.assertEqual(self.authority.purpose, "controlled_managed_migration")
        with self.assertRaises((AttributeError, TypeError)):
            self.authority.target_revision = "head"
        self.assertNotIn("aqcix", repr(self.authority))
        with self.assertRaises(DevelopmentMigrationRejected):
            validate_authority(None, environment="development", command="upgrade",
                               target=TARGET_REVISION, current_revision=START_REVISION)
        fabricated = object.__new__(ControlledDevelopmentMigrationAuthority)
        for name, value in (("environment", "development"),
                            ("purpose", "controlled_managed_migration"),
                            ("command", "upgrade"),
                            ("expected_start_revision", START_REVISION),
                            ("target_revision", TARGET_REVISION),
                            ("target_identity", DEVELOPMENT_TARGET_IDENTITY)):
            object.__setattr__(fabricated, name, value)
        with self.assertRaises(DevelopmentMigrationRejected):
            validate_authority(fabricated, environment="development", command="upgrade",
                               target=TARGET_REVISION, current_revision=START_REVISION)
        object.__setattr__(self.authority, "expected_start_revision", "wrong-start")
        with self.assertRaises(DevelopmentMigrationRejected):
            validate_authority(self.authority, environment="development", command="upgrade",
                               target=TARGET_REVISION, current_revision=START_REVISION)

    def test_runner_settings_require_authority_development_and_exact_identity(self):
        env = {
            "JOUS_ENVIRONMENT": "development",
            "JOUS_MIGRATION_DATABASE_URL": "postgresql://postgres.aqcixpoorbhjgvdkdjqd:secret@"
                "aws-0-ca-central-1.pooler.supabase.com:5432/postgres",
            "JOUS_DATABASE_TARGET_CONTRACT": json.dumps(
                DEVELOPMENT_TARGET_IDENTITY.__dict__, sort_keys=True),
            "JOUS_DATABASE_CA_FILE": "approved-ca.pem",
        }
        settings = load_controlled_development_migration_settings(self.authority, env)
        self.assertIsInstance(settings, ControlledDevelopmentMigrationSettings)
        self.assertNotIn("secret", repr(settings))
        for changed in ({**env, "JOUS_ENVIRONMENT": "production"},
                        {**env, "JOUS_DATABASE_TARGET_CONTRACT": "{}"},
                        {**env, "JOUS_MIGRATION_DATABASE_URL": env["JOUS_MIGRATION_DATABASE_URL"].replace("postgres", "other", 1)}):
            with self.assertRaises(ConfigurationError):
                load_controlled_development_migration_settings(self.authority, changed)

    def test_runtime_loader_does_not_resolve_controlled_authority(self):
        settings = load_settings({"JOUS_ENVIRONMENT": "test",
            "JOUS_MIGRATION_DATABASE_URL": "postgresql://user:secret@localhost/test"})
        self.assertFalse(hasattr(settings, "migration_purpose"))
        with self.assertRaises(ConfigurationError):
            load_controlled_development_migration_settings(None, {})

    def test_runner_import_has_no_supported_authority_factory(self):
        self.assertFalse(hasattr(operator_runner, "_new_authority"))
        with self.assertRaises(DevelopmentMigrationRejected):
            operator_runner._issue_for_operator_runner()
        # The runner's real internal entry path can establish the capability,
        # but the authority is consumed internally and never returned by import.
        captured = []
        settings = SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: "postgresql://unused"))
        fake_engine = SimpleNamespace(dispose=lambda: asyncio.sleep(0))
        async def capture_execute(engine, authority):
            captured.append(authority)
            return "done"
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(operator_runner, "load_controlled_development_migration_settings",
                          side_effect=lambda authority: (captured.append(authority), settings)[1]), \
             patch.object(operator_runner.migration_transport, "connection_arguments", return_value={}), \
             patch.object(operator_runner, "create_async_engine", return_value=fake_engine), \
             patch.object(operator_runner, "execute_operation", side_effect=capture_execute):
            result = asyncio.run(operator_runner._run_from_process_environment())
        self.assertEqual(result, "done")
        self.assertEqual(len(captured), 2)
        self.assertIs(captured[0], captured[1])
        self.assertEqual(captured[0].target_revision, TARGET_REVISION)
        self.assertFalse(hasattr(migration_transport, "issue_authority"))
        self.assertFalse(hasattr(sys.modules["jous_api.config"], "issue_authority"))

    def test_controlled_transport_requires_authority_and_exact_registered_host(self):
        env = {
            "JOUS_ENVIRONMENT": "development",
            "JOUS_MIGRATION_DATABASE_URL": "postgresql://postgres.aqcixpoorbhjgvdkdjqd:secret@"
                "aws-0-ca-central-1.pooler.supabase.com:5432/postgres",
            "JOUS_DATABASE_TARGET_CONTRACT": json.dumps(
                DEVELOPMENT_TARGET_IDENTITY.__dict__, sort_keys=True),
            "JOUS_DATABASE_CA_FILE": "approved-ca.pem",
        }
        settings = load_controlled_development_migration_settings(self.authority, env)
        with patch("jous_api.migration_transport.Path.read_text", return_value="redacted-ca"), \
                patch("jous_api.migration_transport.runtime_transport.pinned_context",
                      return_value=object()) as pinned:
            result = migration_transport.connection_arguments(settings, authority=self.authority)
        self.assertIn("ssl", result)
        pinned.assert_called_once()
        with patch("jous_api.migration_transport.Path.read_text", return_value="unused"):
            with self.assertRaises(migration_transport.TransportRejected):
                migration_transport.connection_arguments(settings)

    def test_environment_preserves_generic_development_injection_rejection(self):
        source = (ROOT / "services/api/migrations/env.py").read_text(encoding="utf-8")
        self.assertIn('raise RuntimeError("DEVELOPMENT_CONNECTION_INJECTION_REJECTED")', source)
        self.assertIn("type(authority) is not ControlledDevelopmentMigrationAuthority", source)
        self.assertIn('"_jous_controlled_development_authority"', source)
        self.assertIn("CONTROLLED_DEVELOPMENT_AUTHORITY_ENVIRONMENT_MISMATCH", source)
        self.assertIn("authorize_checkpoint_verification", source)
        spec = importlib.util.spec_from_file_location(
            "jous_c2_test_env", ROOT / "services/api/migrations/env.py")
        environment_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(environment_module)
        fake_context = SimpleNamespace(
            is_offline_mode=lambda: False,
            config=SimpleNamespace(attributes={"connection": object()}))
        with patch.object(environment_module, "context", fake_context), \
                patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}, clear=False), \
                self.assertRaisesRegex(RuntimeError, "DEVELOPMENT_CONNECTION_INJECTION_REJECTED"):
            environment_module.main()


class _SyncConnection:
    class Dialect:
        class IdentifierPreparer:
            @staticmethod
            def quote(value): return value
        identifier_preparer = IdentifierPreparer()

    dialect = Dialect()

    def __init__(self):
        self.transaction = None

    def in_transaction(self):
        return self.transaction is not None and self.transaction.is_active

    def get_transaction(self):
        return self.transaction if self.in_transaction() else None

    def exec_driver_sql(self, statement):
        class Result:
            def scalar_one(self): return True
            def scalars(self): return [START_REVISION]
        return Result()


class _Transaction:
    def __init__(self):
        self.is_active = True
        self.commits = 0
        self.rollbacks = 0

    async def commit(self):
        self.commits += 1
        self.is_active = False

    async def rollback(self):
        self.rollbacks += 1
        self.is_active = False


class _AsyncConnection:
    def __init__(self):
        self.sync_connection = _SyncConnection()
        self.transaction = None

    async def __aenter__(self): return self
    async def __aexit__(self, *_): return False

    async def run_sync(self, fn):
        return fn(self.sync_connection)

    async def begin(self):
        self.transaction = _Transaction()
        self.sync_connection.transaction = self.transaction
        return self.transaction


class _Engine:
    def __init__(self):
        self.connections = [_AsyncConnection(), _AsyncConnection(), _AsyncConnection()]
        self.index = 0
        self.disposals = 0

    def connect(self):
        result = self.connections[self.index]
        self.index += 1
        return result

    async def dispose(self):
        self.disposals += 1


class _Config:
    def __init__(self): self.attributes = {}


class RunnerTransactionTests(unittest.TestCase):
    def setUp(self):
        self.authority = operator_issued_authority()

    def test_alembic_execution_never_commits_caller_transaction(self):
        conn = _SyncConnection()
        tx = _Transaction()
        conn.transaction = tx
        calls = []
        _run_alembic_and_certify(conn, authority=self.authority,
            config_factory=_Config, upgrade_fn=lambda cfg, rev: calls.append((cfg, rev)),
            baseline={"data": {}}, certifier=lambda *a, **k: {"ok": True})
        self.assertEqual(tx.commits, 0)
        self.assertEqual(tx.rollbacks, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], TARGET_REVISION)
        self.assertIs(calls[0][0].attributes["_jous_controlled_development_authority"],
                      self.authority)
        self.assertEqual(calls[0][0].attributes["_jous_controlled_development_operation"],
                         "upgrade")

    def test_real_programmatic_upgrade_crosses_controlled_environment(self):
        conn = _SyncConnection()
        conn.transaction = _Transaction()
        seen = []
        original = development_migration_authority.validate_authority
        def observe(authority, **kwargs):
            seen.append(kwargs["command"])
            return original(authority, **kwargs)
        executed = []
        def configure(_self, **_kwargs): pass
        def begin_transaction(_self): return nullcontext()
        def run_migrations(_self): executed.append(True)
        with patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}), \
             patch.object(development_migration_authority, "validate_authority", side_effect=observe), \
             patch.object(EnvironmentContext, "configure", configure), \
             patch.object(EnvironmentContext, "begin_transaction", begin_transaction), \
             patch.object(EnvironmentContext, "run_migrations", run_migrations):
            _run_alembic_and_certify(conn, authority=self.authority,
                config_factory=lambda: Config(str(ROOT / "services/api/alembic.ini")),
                upgrade_fn=command.upgrade, baseline={}, certifier=lambda *a, **k: None)
        self.assertEqual(seen, ["upgrade"])
        self.assertEqual(executed, [True])
        self.assertTrue(conn.transaction.is_active)

    def test_real_handoff_rejects_missing_or_unauthorized_operations(self):
        for marker in ("missing", None, "downgrade", "stamp", "head", "arbitrary"):
            with self.subTest(marker=marker):
                conn = _SyncConnection()
                conn.transaction = _Transaction()
                cfg = Config(str(ROOT / "services/api/alembic.ini"))
                cfg.attributes["connection"] = conn
                cfg.attributes["_jous_controlled_development_authority"] = self.authority
                if marker != "missing":
                    cfg.attributes["_jous_controlled_development_operation"] = marker
                with patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}), \
                     self.assertRaises(DevelopmentMigrationRejected):
                    command.upgrade(cfg, TARGET_REVISION)

    def test_sealed_runner_selects_programmatic_upgrade(self):
        tree = ast.parse((ROOT / "services/api/infrastructure/run_development_migration.py").read_text())
        operation = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                         and n.name == "execute_operation")
        self.assertTrue(any(isinstance(n, ast.Assign) and
            any(isinstance(t, ast.Name) and t.id == "upgrade_fn" for t in n.targets) and
            isinstance(n.value, ast.BoolOp) and any(
                isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and
                v.value.id == "command" and v.attr == "upgrade" for v in n.value.values)
            for n in ast.walk(operation)))
        self.assertIs(operator_runner.command.upgrade, command.upgrade)

    def test_generic_programmatic_commands_cannot_use_marker_without_authority(self):
        for actual in (command.upgrade, command.downgrade, command.stamp, command.current):
            with self.subTest(actual=actual.__name__):
                conn = _SyncConnection()
                conn.transaction = _Transaction()
                cfg = Config(str(ROOT / "services/api/alembic.ini"))
                cfg.attributes.update({"connection": conn,
                    "_jous_controlled_development_operation": "upgrade"})
                with patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}), \
                     self.assertRaisesRegex(RuntimeError, "DEVELOPMENT_CONNECTION_INJECTION_REJECTED"):
                    if actual is command.current:
                        actual(cfg)
                    else:
                        actual(cfg, TARGET_REVISION)

    def test_fabricated_authority_cannot_authorize_marker(self):
        fabricated = object.__new__(ControlledDevelopmentMigrationAuthority)
        for name, value in (("environment", "development"),
                            ("purpose", "controlled_managed_migration"),
                            ("command", "upgrade"),
                            ("expected_start_revision", START_REVISION),
                            ("target_revision", TARGET_REVISION),
                            ("target_identity", DEVELOPMENT_TARGET_IDENTITY)):
            object.__setattr__(fabricated, name, value)
        conn = _SyncConnection()
        conn.transaction = _Transaction()
        cfg = Config(str(ROOT / "services/api/alembic.ini"))
        cfg.attributes.update({"connection": conn,
            "_jous_controlled_development_authority": fabricated,
            "_jous_controlled_development_operation": "upgrade"})
        with patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}), \
             self.assertRaises(DevelopmentMigrationRejected):
            command.upgrade(cfg, TARGET_REVISION)

    def test_wrong_target_environment_and_missing_transaction_rejected(self):
        for environment, target, active in (("development", "0017_processor_cached_input_acl", True),
                                             ("production", TARGET_REVISION, True),
                                             ("development", TARGET_REVISION, False)):
            with self.subTest(environment=environment, target=target, active=active):
                conn = _SyncConnection()
                if active:
                    conn.transaction = _Transaction()
                cfg = Config(str(ROOT / "services/api/alembic.ini"))
                cfg.attributes.update({"connection": conn,
                    "_jous_controlled_development_authority": self.authority,
                    "_jous_controlled_development_operation": "upgrade"})
                with patch.dict(os.environ, {"JOUS_ENVIRONMENT": environment}), \
                     self.assertRaises((DevelopmentMigrationRejected, RuntimeError)):
                    command.upgrade(cfg, target)

    def test_real_handoff_rejects_authority_operation_mismatch(self):
        conn = _SyncConnection()
        conn.transaction = _Transaction()
        cfg = Config(str(ROOT / "services/api/alembic.ini"))
        cfg.attributes.update({"connection": conn,
            "_jous_controlled_development_authority": self.authority,
            "_jous_controlled_development_operation": "upgrade"})
        object.__setattr__(self.authority, "command", "downgrade")
        with patch.dict(os.environ, {"JOUS_ENVIRONMENT": "development"}), \
             self.assertRaises(DevelopmentMigrationRejected):
            command.upgrade(cfg, TARGET_REVISION)

    def test_entrypoint_only_reports_allowlisted_rejection_codes(self):
        nested = DevelopmentMigrationRejected("CALLER_TRANSACTION_REQUIRED")
        nested.__cause__ = RuntimeError("nested password=secret")
        cases = (
            (DevelopmentMigrationRejected("CALLER_TRANSACTION_REQUIRED"),
             "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationRejected:CALLER_TRANSACTION_REQUIRED"),
            (DevelopmentMigrationRejected("unknown password=secret"),
             "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationRejected"),
            (RuntimeError("CALLER_TRANSACTION_REQUIRED password=secret"),
             "DEVELOPMENT_MIGRATION_HOLD:RuntimeError"),
            (nested,
             "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationRejected:CALLER_TRANSACTION_REQUIRED"),
        )
        for error, expected in cases:
            with self.subTest(error=type(error).__name__, expected=expected):
                async def fail():
                    raise error
                with patch.object(operator_runner, "_run_from_process_environment", fail), \
                     self.assertRaises(SystemExit) as caught:
                    operator_runner.main()
                self.assertEqual(str(caught.exception), expected)

    def test_alembic_exception_rolls_back_and_never_commits(self):
        engine = _Engine()
        calls = []
        def fail(_cfg, _rev):
            calls.append("upgrade")
            raise RuntimeError("offline fake failure")
        with patch("run_development_migration.capture_prestate", return_value={"data": {}}):
            with self.assertRaisesRegex(RuntimeError, "offline fake failure"):
                asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                    upgrade_fn=fail, certifier=lambda *a, **k: True))
        tx = engine.connections[1].transaction
        self.assertEqual(calls, ["upgrade"])
        self.assertEqual(tx.rollbacks, 1)
        self.assertEqual(tx.commits, 0)
        self.assertEqual(engine.index, 2)

    def test_failed_commit_gate_rolls_back_and_postcheck_failure_does_not_downgrade(self):
        engine = _Engine()
        with patch("run_development_migration.capture_prestate", return_value={"data": {}}):
            with self.assertRaises(DevelopmentMigrationHold):
                asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                    upgrade_fn=lambda *_: None,
                    certifier=lambda *a, **k: (_ for _ in ()).throw(DevelopmentMigrationHold("gate"))))
        self.assertEqual(engine.connections[1].transaction.rollbacks, 1)
        self.assertEqual(engine.connections[1].transaction.commits, 0)

        engine = _Engine()
        cert_calls = []
        def certifier(_conn, *, baseline, independent):
            cert_calls.append(independent)
            if independent:
                raise DevelopmentMigrationHold("postcommit")
            return True
        with patch("run_development_migration.capture_prestate", return_value={"data": {}}):
            with self.assertRaisesRegex(DevelopmentMigrationHold, "postcommit"):
                asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                    upgrade_fn=lambda *_: None, certifier=certifier))
        self.assertEqual(engine.connections[1].transaction.commits, 1)
        self.assertEqual(engine.connections[1].transaction.rollbacks, 0)
        self.assertEqual(cert_calls, [False, True])
        self.assertEqual(engine.index, 3)
        self.assertEqual(engine.disposals, 1)


class ExactCommitGateContractTests(unittest.TestCase):
    def _catalog_fixture(self):
        source = _published_contract()
        constraints = []
        for name, definition in source["constraints"].items():
            prefix = next(prefix for prefix, _code in (
                ("PRIMARY KEY", "p"), ("UNIQUE", "u"), ("FOREIGN KEY", "f"), ("CHECK", "c"))
                if definition.strip().upper().startswith(prefix))
            code = {"PRIMARY KEY": "p", "UNIQUE": "u", "FOREIGN KEY": "f", "CHECK": "c"}[prefix]
            constraints.append(("public", name, source["constraint_tables"][name], code, definition, True))
        indexes = [(name, table, unique, columns, predicate, True, True)
                   for name, (table, columns, unique, predicate) in source["indexes"].items()]
        policies = [(name, table, permissive.upper(), command, list(roles), qual, check)
                    for name, (table, permissive, command, roles, qual, check) in source["policies"].items()]
        functions = [(name, "", returns, "plpgsql", False, "postgres", ["search_path=pg_catalog"],
                      body, True) for name, (returns, body) in source["functions"].items()]
        triggers = []
        for name, definition in source["triggers"].items():
            target = re.search(r"on(?:public\.)?(\w+)", definition, re.I).group(1)
            function = re.search(r"executefunction(?:public\.)?(\w+)", definition, re.I).group(1)
            triggers.append((name, target, definition, "O", function))
        columns = [(table, name, sql_type, not_null, default)
                   for table, specs in source["columns"].items()
                   for name, (sql_type, not_null, default) in specs.items()]
        return {"source": source, "columns": columns, "constraints": constraints,
                "indexes": indexes, "policies": policies, "functions": functions,
                "triggers": triggers, "rls": [("customer_commercial_price_events", True, True),
                                                ("customer_commercial_price_versions", True, True)]}

    def test_published_contract_covers_all_0018_definitions(self):
        contract = _published_contract()
        self.assertEqual(len(contract["columns"]["customer_commercial_price_versions"]), 32)
        self.assertEqual(len(contract["columns"]["customer_commercial_price_events"]), 13)
        self.assertEqual(len(contract["columns"]["route_decisions"]), 4)
        self.assertEqual(len(contract["constraints"]), 22)
        self.assertEqual(len(contract["indexes"]), 8)
        self.assertEqual(len(contract["custom_indexes"]), 4)
        self.assertEqual(len(contract["policies"]), 2)
        self.assertEqual(len(contract["functions"]), 3)
        self.assertEqual(len(contract["triggers"]), 4)

    def test_same_name_wrong_definitions_rejected(self):
        expected = {
            "constraint": {"ck_price": "CHECK (digest_length = 32)"},
            "index": {"ix_price": "versions (organization_id, project_id)"},
            "policy_using": {"jous_price": "organization_id = current_organization()"},
            "policy_check": {"jous_price": "organization_id = current_organization()"},
            "function": {"validate_price": "SECURITY INVOKER search_path=pg_catalog"},
            "trigger": {"price_guard": "BEFORE INSERT EXECUTE validate_price"},
        }
        for kind, definition in expected.items():
            with self.subTest(kind=kind):
                self.assertTrue(_definition_map_matches(definition, definition))
                wrong = dict(definition)
                wrong[next(iter(wrong))] += " AND false"
                self.assertFalse(_definition_map_matches(wrong, definition))

    def test_exact_catalog_fixture_passes_and_each_definition_mutation_holds(self):
        fixture = self._catalog_fixture()
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)
        mutations = (
            ("constraints", 0, 4, "CHECK (false)"),
            ("indexes", 0, 2, False),
            ("indexes", 0, 3, ["wrong_column"]),
            ("indexes", 0, 4, "false"),
            ("policies", 0, 5, "false"),
            ("policies", 0, 6, "false"),
            ("policies", 0, 4, ["jous_security_reader"]),
            ("functions", 0, 4, True),
            ("functions", 0, 6, ["search_path=public"]),
            ("functions", 0, 7, "BEGIN RETURN NULL; END"),
            ("triggers", 0, 2, "BEFORE INSERT ON wrong_table"),
            ("triggers", 0, 3, "D"),
            ("triggers", 0, 4, "wrong_function"),
            ("columns", 0, 2, "text"),
            ("columns", 0, 3, not True),
            ("rls", 0, 1, False),
            ("rls", 0, 2, False),
            ("policies", 0, 3, "INSERT"),
            ("functions", 0, 3, "sql"),
            ("functions", 0, 5, "jous_runtime"),
        )
        for category, row_index, field_index, value in mutations:
            with self.subTest(category=category, field=field_index):
                altered = {key: list(rows) if isinstance(rows, list) else rows
                           for key, rows in fixture.items()}
                row = list(altered[category][row_index])
                row[field_index] = value
                altered[category][row_index] = tuple(row)
                with patch("run_development_migration._catalog_contract", return_value=altered):
                    with self.assertRaises(DevelopmentMigrationHold):
                        _verify_exact_catalog_contract(None)

    def test_constraint_from_same_named_table_in_other_schema_is_rejected(self):
        fixture = self._catalog_fixture()
        row = list(fixture["constraints"][0])
        row[0] = "other_schema"
        fixture["constraints"][0] = tuple(row)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(DevelopmentMigrationHold, "0018_CONSTRAINT_IDENTITY_REJECTED"):
                _verify_exact_catalog_contract(None)

    def _assert_catalog_mutation_rejected(self, category, row_index, field_index, value):
        fixture = self._catalog_fixture()
        row = list(fixture[category][row_index])
        row[field_index] = value
        fixture[category][row_index] = tuple(row)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaises(DevelopmentMigrationHold):
                _verify_exact_catalog_contract(None)

    def test_wrong_column_type_with_matching_nullability_is_rejected(self):
        self._assert_catalog_mutation_rejected("columns", 0, 2, "text")

    def test_wrong_column_nullability_is_rejected(self):
        self._assert_catalog_mutation_rejected("columns", 0, 3, False)

    def test_rls_enabled_and_force_are_independently_required(self):
        self._assert_catalog_mutation_rejected("rls", 0, 1, False)
        self._assert_catalog_mutation_rejected("rls", 0, 2, False)

    def test_policy_command_must_match_published_select_policy(self):
        self._assert_catalog_mutation_rejected("policies", 0, 3, "INSERT")

    def test_function_owner_and_language_must_match_published_contract(self):
        self._assert_catalog_mutation_rejected("functions", 0, 5, "jous_runtime")
        self._assert_catalog_mutation_rejected("functions", 0, 3, "sql")

    def test_missing_column_constraint_or_index_is_rejected(self):
        for category in ("columns", "constraints", "indexes"):
            with self.subTest(category=category):
                fixture = self._catalog_fixture()
                fixture[category] = list(fixture[category][1:])
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaises(DevelopmentMigrationHold):
                        _verify_exact_catalog_contract(None)

    def test_trigger_timing_and_event_changes_are_rejected(self):
        fixture = self._catalog_fixture()
        expected = fixture["triggers"][0][2]
        for replacement in (
                expected.replace("before", "after", 1),
                expected.replace("updateordelete", "insert", 1)):
            with self.subTest(definition=replacement):
                altered = {key: list(rows) if isinstance(rows, list) else rows
                           for key, rows in fixture.items()}
                row = list(altered["triggers"][0])
                row[2] = replacement
                altered["triggers"][0] = tuple(row)
                with patch("run_development_migration._catalog_contract", return_value=altered):
                    with self.assertRaises(DevelopmentMigrationHold):
                        _verify_exact_catalog_contract(None)

    def test_sql_normalization_preserves_literal_case(self):
        self.assertNotEqual(
            _definition_map_matches({"p": "USING (status='APPROVED')"},
                                    {"p": "USING (status='approved')"}), True)
        self.assertTrue(_definition_map_matches(
            {"ck": "CHECK (((authority_version > 0) AND (route_version > 0)))"},
            {"ck": "CHECK(authority_version>0 AND route_version>0)"}))

    def test_economic_processor_acl_is_exact_15_column_set(self):
        from run_development_migration import _ECONOMIC_PROCESSOR_SELECT
        self.assertEqual(len(_ECONOMIC_PROCESSOR_SELECT), 15)
        self.assertIn("cached_input_tokens", _ECONOMIC_PROCESSOR_SELECT)
        self.assertNotIn("event_id", _ECONOMIC_PROCESSOR_SELECT)
        self.assertTrue(_economic_acl_matches(_ECONOMIC_PROCESSOR_SELECT))
        self.assertFalse(_economic_acl_matches(_ECONOMIC_PROCESSOR_SELECT - {"cached_input_tokens"}))
        self.assertFalse(_economic_acl_matches(_ECONOMIC_PROCESSOR_SELECT | {"unexpected_column"}))
        self.assertFalse(_economic_acl_matches(_ECONOMIC_PROCESSOR_SELECT, ["SELECT"]))

    def test_wrong_role_or_membership_state_is_rejected(self):
        expected = _role_fixture()
        self.assertTrue(_role_state_matches(expected, expected))
        wrong_attributes = {**expected, "roles": list(expected["roles"])}
        index = next(i for i, row in enumerate(wrong_attributes["roles"])
                     if row[0] == "jous_runtime")
        wrong_attributes["roles"][index] = ("jous_runtime", True, False, True,
            False, False, False, False)
        self.assertFalse(_role_state_matches(wrong_attributes, expected))
        wrong_membership = {**expected, "memberships": [
            *_role_runtime_memberships(), _member("postgres", "jous_runtime")
        ]}
        self.assertFalse(_role_state_matches(wrong_membership, expected))

    def test_r1_membership_matrix_fixture_passes(self):
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(r1=True)))

    def test_expected_postgres_memberships_for_jous_roles_are_directional(self):
        memberships = _role_runtime_memberships()
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(memberships=memberships)))
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(memberships=[
            _member("jous_runtime", "postgres"),
            _member("jous_security_reader", "postgres"),
        ])))
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(memberships=
            _role_runtime_memberships() + [
                _member("jous_economic_processor", "postgres", grantor_oid=77),
            ])))

    def test_unrelated_platform_memberships_are_allowed_but_not_required(self):
        platform = [
            _member("anon", "authenticator", admin=False, inherit=False, set_option=True),
            _member("authenticated", "authenticator", admin=False, inherit=False,
                    set_option=True),
            _member("service_role", "authenticator", admin=False, inherit=False,
                    set_option=True),
            _member("anon", "supabase_realtime_admin", admin=False, inherit=False,
                    set_option=True),
        ]
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(
            memberships=_role_runtime_memberships() + platform)))
        self.assertTrue(_role_snapshot_security_valid(_role_fixture(
            memberships=_role_runtime_memberships())))

    def test_unapproved_membership_into_bypassrls_service_role_is_rejected(self):
        snapshot = _role_fixture(memberships=_role_runtime_memberships() + [
            _member("service_role", "unapproved_role")
        ])
        self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_no_protected_jous_role_can_become_member_of_service_role(self):
        for role in ("jous_runtime", "jous_security_reader", "jous_economic_processor"):
            with self.subTest(member=role):
                snapshot = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("service_role", role),
                ])
                self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_protected_jous_roles_cannot_be_members_of_other_roles(self):
        for role in ("jous_runtime", "jous_security_reader", "jous_economic_processor"):
            with self.subTest(member=role):
                snapshot = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("unauthorized_role", role)
                ])
                self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_runtime_membership_in_economic_processor_is_rejected(self):
        snapshot = _role_fixture(memberships=_role_runtime_memberships() + [
            _member("jous_economic_processor", "jous_runtime")
        ])
        self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_only_postgres_may_be_member_of_economic_processor(self):
        snapshot = _role_fixture(memberships=_role_runtime_memberships() + [
            _member("jous_economic_processor", "unauthorized_principal")
        ])
        self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_economic_processor_membership_options_are_exact(self):
        for option_index, bad_value in ((8, True), (9, True)):
            with self.subTest(option=option_index):
                row = list(_member("jous_economic_processor", "postgres"))
                row[option_index] = bad_value
                snapshot = _role_fixture(memberships=_role_runtime_memberships() + [tuple(row)])
                self.assertFalse(_role_snapshot_security_valid(snapshot))

    def test_step7_runtime_security_reader_membership_options_and_grantor_are_exact(self):
        for granted, bad_index, bad_value in (
            ("jous_runtime", 7, False), ("jous_runtime", 8, True),
            ("jous_runtime", 9, True), ("jous_security_reader", 2, 88),
        ):
            with self.subTest(granted=granted, field=bad_index):
                row = list(_member(granted, "postgres"))
                row[bad_index] = bad_value
                memberships = [m for m in _role_runtime_memberships()
                               if m[3] != granted] + [tuple(row)]
                self.assertFalse(_role_snapshot_security_valid(
                    _role_fixture(memberships=memberships)))

    def test_every_protected_role_attribute_is_exact(self):
        expected = {
            "jous_runtime": (True, False, False, False, False, False, False),
            "jous_security_reader": (False, False, False, False, False, False, False),
            "jous_economic_processor": (True, False, False, False, False, False, False),
        }
        for role, contract in expected.items():
            with self.subTest(role=role):
                self.assertTrue(_role_snapshot_security_valid(_role_fixture()))
                for offset, attribute in enumerate((
                    "LOGIN", "SUPERUSER", "BYPASSRLS", "CREATEDB", "CREATEROLE",
                    "REPLICATION", "INHERIT",
                ), start=1):
                    roles = list(_role_fixture()["roles"])
                    index = next(i for i, row in enumerate(roles) if row[0] == role)
                    changed = list(roles[index])
                    changed[offset] = not contract[offset - 1]
                    roles[index] = tuple(changed)
                    with self.subTest(attribute=attribute):
                        self.assertFalse(_role_snapshot_security_valid({
                            **_role_fixture(), "roles": roles,
                        }))

    def test_processor_admin_option_is_validity_neutral_but_continuity_exact(self):
        for pre_admin, post_admin in ((False, True), (True, False)):
            with self.subTest(pre_admin=pre_admin, post_admin=post_admin):
                prestate = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("jous_economic_processor", "postgres", admin=pre_admin),
                ])
                poststate = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("jous_economic_processor", "postgres", admin=post_admin),
                ])
                self.assertTrue(_role_snapshot_security_valid(prestate))
                self.assertTrue(_role_snapshot_security_valid(poststate))
                self.assertFalse(_role_state_matches(poststate, prestate))

    def test_independent_postcommit_certifier_rejects_processor_admin_drift(self):
        from run_development_migration import (
            _ECONOMIC_PROCESSOR_SELECT, _EVENT_SELECT, _VERSION_SELECT,
        )

        class Result:
            def __init__(self, rows=()):
                self.rows = list(rows)

            def scalars(self):
                return self

            def all(self):
                return self.rows

            def __iter__(self):
                return iter(self.rows)

        class Connection:
            def execute(self, statement, params=None):
                sql = str(statement)
                if "SELECT version_num FROM public.alembic_version" in sql:
                    return Result([TARGET_REVISION])
                if "usage_events" in sql and "information_schema.column_privileges" in sql:
                    if "privilege_type='SELECT'" in sql:
                        return Result(sorted(_ECONOMIC_PROCESSOR_SELECT))
                    return Result()
                if "information_schema.role_table_grants" in sql:
                    return Result()
                if "table_name=ANY" in sql and "information_schema.column_privileges" in sql:
                    return Result([
                        (table, column, "SELECT")
                        for table, columns in (
                            ("customer_commercial_price_versions", _VERSION_SELECT),
                            ("customer_commercial_price_events", _EVENT_SELECT),
                        ) for column in columns
                    ])
                return Result()

        def scalar(_connection, sql, _params=None):
            if "jous_security_reader" in sql:
                return False
            if "SELECT count(*)=0 FROM public." in sql:
                return True
            return True

        for pre_admin, post_admin in ((False, True), (True, False)):
            with self.subTest(pre_admin=pre_admin, post_admin=post_admin):
                prestate = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("jous_economic_processor", "postgres", admin=pre_admin),
                ])
                poststate = _role_fixture(memberships=_role_runtime_memberships() + [
                    _member("jous_economic_processor", "postgres", admin=post_admin),
                ])
                baseline = {
                    "roles": prestate,
                    "data": {},
                    "security": {"relations": [], "columns": []},
                    "rls_policies": {"rls": [], "policies": []},
                }
                with patch("run_development_migration._require"), \
                     patch("run_development_migration._verify_exact_catalog_contract"), \
                     patch("run_development_migration._scalar", side_effect=scalar), \
                     patch("run_development_migration._role_snapshot", return_value=poststate), \
                     patch("run_development_migration._security_snapshot",
                           return_value={"relations": [], "columns": []}), \
                     patch("run_development_migration._rls_policy_snapshot",
                           return_value={"rls": [], "policies": []}), \
                     patch("run_development_migration._data_snapshot", return_value={}):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "PREREQUISITE_ROLE_STATE_CHANGED"):
                        operator_runner.certify_release(
                            Connection(), baseline=baseline, independent=True)

    def test_membership_snapshot_continuity_fails_on_add_remove_option_or_grantor_change(self):
        baseline = _role_fixture(r1=True)
        self.assertTrue(_role_state_matches(baseline, baseline))
        changed = []
        minimal = _role_fixture()
        allowed_addition = _member("authenticated", "authenticator", admin=False,
                                   inherit=False, set_option=True)
        post_addition = {**minimal, "memberships": minimal["memberships"] +
                         [allowed_addition]}
        self.assertTrue(_role_snapshot_security_valid(minimal))
        self.assertTrue(_role_snapshot_security_valid(post_addition))
        self.assertFalse(_role_state_matches(post_addition, minimal))
        changed.append({**baseline, "memberships": baseline["memberships"] +
                        [_member("anon", "unrelated_platform_role")]})
        changed.append({**baseline, "memberships": baseline["memberships"][1:]})
        option_rows = list(baseline["memberships"])
        option_row = list(option_rows[0]); option_row[7] = not option_row[7]
        option_rows[0] = tuple(option_row)
        changed.append({**baseline, "memberships": option_rows})
        grantor_rows = list(baseline["memberships"])
        grantor_row = list(grantor_rows[0]); grantor_row[5] = "changed_grantor"
        grantor_rows[0] = tuple(grantor_row)
        changed.append({**baseline, "memberships": grantor_rows})
        for poststate in changed:
            with self.subTest(poststate=poststate["memberships"][:1]):
                self.assertFalse(_role_state_matches(poststate, baseline))
        # The same equality gate is used on the independent post-commit snapshot.
        self.assertFalse(_role_state_matches(changed[0], baseline))

    def test_membership_identity_direction_and_each_option_are_compared(self):
        baseline = _role_fixture(memberships=_role_runtime_memberships() + [
            _member("jous_economic_processor", "postgres", admin=False),
        ])
        processor_index = next(i for i, row in enumerate(baseline["memberships"])
                               if row[3] == "jous_economic_processor")
        processor = baseline["memberships"][processor_index]
        mutations = {
            "member_oid": (1, processor[1] + 1),
            "granted_role_oid": (0, processor[0] + 1),
            "grantor": (5, "different_grantor"),
            "admin": (7, True),
            "inherit": (8, True),
            "set": (9, True),
        }
        for field, (index, value) in mutations.items():
            with self.subTest(field=field):
                rows = list(baseline["memberships"])
                changed = list(processor)
                changed[index] = value
                rows[processor_index] = tuple(changed)
                poststate = {**baseline, "memberships": rows}
                self.assertNotEqual(poststate["memberships"], baseline["memberships"])
                self.assertFalse(_role_state_matches(poststate, baseline))
                if field in ("member_oid", "granted_role_oid", "grantor", "admin"):
                    self.assertTrue(_role_snapshot_security_valid(poststate))

        reversed_membership = list(processor)
        reversed_membership[0], reversed_membership[1] = processor[1], processor[0]
        reversed_membership[3], reversed_membership[4] = processor[4], processor[3]
        reversed_rows = list(baseline["memberships"])
        reversed_rows[processor_index] = tuple(reversed_membership)
        reversed_state = {**baseline, "memberships": reversed_rows}
        self.assertNotEqual(reversed_state["memberships"], baseline["memberships"])
        self.assertFalse(_role_state_matches(reversed_state, baseline))

    def test_runtime_grants_reject_event_id_relation_access_and_extra_columns(self):
        from run_development_migration import _EVENT_SELECT, _VERSION_SELECT
        exact = [("customer_commercial_price_versions", column, "SELECT")
                 for column in _VERSION_SELECT]
        exact += [("customer_commercial_price_events", column, "SELECT")
                  for column in _EVENT_SELECT]
        self.assertTrue(_runtime_price_grants_match(exact, []))
        self.assertFalse(_runtime_price_grants_match(
            exact + [("customer_commercial_price_events", "event_id", "SELECT")], []))
        self.assertFalse(_runtime_price_grants_match(exact, [("customer_commercial_price_versions", "SELECT")]))
        self.assertFalse(_runtime_price_grants_match(exact[:-1], []))
        self.assertFalse(_runtime_price_grants_match(
            exact + [("customer_commercial_price_events", "evidence_digest", "UPDATE")], []))

    def test_security_reader_price_relation_or_column_access_is_rejected(self):
        self.assertTrue(_security_reader_price_access_denied(False, False))
        self.assertFalse(_security_reader_price_access_denied(True, False))
        self.assertFalse(_security_reader_price_access_denied(False, True))


if __name__ == "__main__":
    unittest.main()
