"""Offline tests for the one-operation Development migration capability."""
import asyncio
import ast
from contextlib import nullcontext
import hashlib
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
    DevelopmentMigrationHold, _catalog_contract, _definition_map_matches, _economic_acl_matches,
    _DEVELOPMENT_0009_ACL_EXPECTED, _development_0009_acl_comparison,
    _DEVELOPMENT_0009_POLICY_SOURCE_CONTRACT, _development_0009_policy_scope_matches,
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
        self.lock_result = True
        self.events = []

    async def __aenter__(self): return self
    async def __aexit__(self, *_): return False

    async def run_sync(self, fn):
        self.events.append(("run_sync", getattr(fn, "__name__", "lambda")))
        return fn(self.sync_connection)

    async def scalar(self, statement, params=None):
        self.events.append(("scalar", str(statement), params))
        return self.lock_result

    async def begin(self):
        self.transaction = _Transaction()
        self.sync_connection.transaction = self.transaction
        return self.transaction


class _Engine:
    def __init__(self):
        self.connections = [_AsyncConnection(), _AsyncConnection()]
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

    def test_entrypoint_only_reports_allowlisted_hold_codes(self):
        nested = DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED")
        nested.__cause__ = RuntimeError("nested password=secret")
        for error, expected in (
            (DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED"),
             "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationHold\nSAFE_HOLD_CODE=PREEXISTING_GRANTS_CHANGED"),
            (nested, "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationHold\nSAFE_HOLD_CODE=PREEXISTING_GRANTS_CHANGED"),
            (DevelopmentMigrationHold("unknown password=secret"), "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationHold"),
            (DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED", "password=secret"),
             "DEVELOPMENT_MIGRATION_HOLD:DevelopmentMigrationHold"),
            (RuntimeError("PREEXISTING_GRANTS_CHANGED"), "DEVELOPMENT_MIGRATION_HOLD:RuntimeError"),
        ):
            with self.subTest(error=error.args):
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
        tx = engine.connections[0].transaction
        self.assertEqual(calls, ["upgrade"])
        self.assertEqual(tx.rollbacks, 1)
        self.assertEqual(tx.commits, 0)
        self.assertEqual(engine.index, 1)

    def test_failed_commit_gate_rolls_back_and_postcheck_failure_does_not_downgrade(self):
        engine = _Engine()
        with patch("run_development_migration.capture_prestate", return_value={"data": {}}):
            with self.assertRaises(DevelopmentMigrationHold):
                asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                    upgrade_fn=lambda *_: None,
                    certifier=lambda *a, **k: (_ for _ in ()).throw(DevelopmentMigrationHold("gate"))))
        self.assertEqual(engine.connections[0].transaction.rollbacks, 1)
        self.assertEqual(engine.connections[0].transaction.commits, 0)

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
        self.assertEqual(engine.connections[0].transaction.commits, 1)
        self.assertEqual(engine.connections[0].transaction.rollbacks, 0)
        self.assertEqual(cert_calls, [False, True])
        self.assertEqual(engine.index, 2)
        self.assertEqual(engine.disposals, 1)

    def test_transaction_lock_precedes_authoritative_prestate_and_upgrade(self):
        engine = _Engine()
        order = []
        def capture(_connection):
            order.append("capture")
            return {"data": {}}
        def upgrade(_cfg, _revision):
            order.append("upgrade")
        with patch("run_development_migration.capture_prestate", side_effect=capture), \
             patch("run_development_migration._run_alembic_and_certify",
                   side_effect=lambda *a, **k: order.append("certified-run")):
            asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                upgrade_fn=upgrade, certifier=lambda *a, **k: True))
        migration = engine.connections[0]
        self.assertEqual(order, ["capture", "certified-run"])
        self.assertEqual(migration.events[0][0], "scalar")
        self.assertEqual(migration.events[0][2], {"key1": 1246713171, "key2": 1093800969})
        self.assertEqual(migration.transaction.commits, 1)

    def test_lock_contention_fails_before_capture_or_upgrade(self):
        engine = _Engine()
        engine.connections[0].lock_result = False
        calls = []
        with patch("run_development_migration.capture_prestate", side_effect=lambda *_: calls.append("capture")), \
             self.assertRaisesRegex(DevelopmentMigrationHold,
                                    "DEVELOPMENT_MIGRATION_ALREADY_RUNNING"):
            asyncio.run(execute_operation(engine, self.authority, config_factory=_Config,
                upgrade_fn=lambda *_: calls.append("upgrade"), certifier=lambda *a, **k: True))
        self.assertEqual(calls, [])
        self.assertEqual(engine.connections[0].transaction.rollbacks, 1)
        self.assertEqual(engine.index, 1)


class MigrationContinuityTests(unittest.TestCase):
    def test_0009_policy_scope_rejects_missing_and_extra_unrepresented_table_policy(self):
        contract = _DEVELOPMENT_0009_POLICY_SOURCE_CONTRACT
        expected = [(item["schema"], item["table"], name)
                    for name, item in contract.items()]
        self.assertEqual(len(expected), 36)
        self.assertTrue(_development_0009_policy_scope_matches(expected))
        self.assertFalse(_development_0009_policy_scope_matches(expected[:-1]))
        self.assertFalse(_development_0009_policy_scope_matches(
            expected + [("public", "otherwise_unrepresented_table", "unexpected_policy")]))

    def test_embedded_0009_acl_contract_exactly_matches_frozen_entry_count(self):
        self.assertEqual(len(_DEVELOPMENT_0009_ACL_EXPECTED), 379)
        self.assertEqual(_development_0009_acl_comparison(
            list(_DEVELOPMENT_0009_ACL_EXPECTED)),
            {"expected": 379, "observed": 379, "missing": 0,
             "unexpected": 0, "mutated": 0, "duplicates": 0})

    def test_embedded_0009_acl_contract_rejects_missing_extra_and_mutated_entries(self):
        expected = list(_DEVELOPMENT_0009_ACL_EXPECTED)
        missing = _development_0009_acl_comparison(expected[:-1])
        self.assertEqual(missing["missing"], 1)
        extra = _development_0009_acl_comparison(expected + [
            ("TABLE", "public", "unexpected_table", "jous_runtime", "SELECT", False)])
        self.assertEqual(extra["unexpected"], 1)
        changed = list(expected)
        first = changed[0]
        changed[0] = (*first[:4], "UPDATE" if first[4] != "UPDATE" else "SELECT", first[5])
        self.assertEqual(_development_0009_acl_comparison(changed)["mutated"], 1)
        grant_option = list(expected)
        first = grant_option[0]
        grant_option[0] = (*first[:5], not first[5])
        self.assertEqual(_development_0009_acl_comparison(grant_option)["mutated"], 1)

    def test_policy_lexing_preserves_expression_structure_and_identity(self):
        normalize = operator_runner._normalize_policy_sql
        self.assertEqual(normalize("A = 'x y'"), normalize("a='x y'"))
        self.assertEqual(normalize("((A = 'x y'))"), normalize("a='x y'"))
        self.assertNotEqual(normalize("a='x y'"), normalize("a='x  y'"))
        self.assertNotEqual(normalize("a IS NULL"), normalize("a ISNULL"))
        self.assertNotEqual(normalize("a='X'"), normalize("a='x'"))
        self.assertNotEqual(normalize('"QuotedName"=a'), normalize('"quotedname"=a'))
        self.assertNotEqual(normalize('a="QuotedName"'), normalize('a="quotedname"'))

        unequal = (
            ("a AND (b OR c)", "(a AND b) OR c"),
            ("NOT (a AND b)", "(NOT a) AND b"),
            ("a AND (b AND c)", "(a AND b) AND c"),
            ("a = b", "a <> b"),
            ("doc ->> 'x'", "doc -> > 'x'"),
            ("x ~ 'abc'", "x !~ 'abc'"),
            ("f(a,b)", "f(a)"),
            ("schema_a.f(x)", "schema_b.f(x)"),
            ("pg_catalog.current_setting('x',true)", "current_setting('x',true)"),
            ("CAST(x AS uuid)", "x::uuid"),
            ("CAST(x AS evil.uuid)", "x::uuid"),
        )
        for left, right in unequal:
            self.assertNotEqual(normalize(left), normalize(right), (left, right))

    def test_uuid_catalog_variants_are_finite_and_policy_field_scoped(self):
        delta = operator_runner._chain_policy_contract()
        key = ("tasks", "jous_tasks_economic_processor_dispatch_claim_select")
        source = delta[key][5]
        variants = operator_runner._policy_uuid_catalog_variants(key, "USING", source)
        self.assertIn(operator_runner._normalize_policy_sql(source), variants)
        self.assertTrue(any("::" in variant and "uuid" in variant for variant in variants))
        self.assertNotEqual(operator_runner._normalize_policy_sql(
            "CAST(x AS pg_catalog.uuid)"), operator_runner._normalize_policy_sql("x::uuid"))
        self.assertEqual(operator_runner._policy_uuid_catalog_variants(
            key, "USING", "CAST(x AS pg_catalog.uuid)"),
            frozenset((operator_runner._normalize_policy_sql("CAST(x AS pg_catalog.uuid)"),)))

        simple_key = ("supplier_economic_evidence", "supplier_economic_evidence_processor_select")
        simple = delta[simple_key][5]
        self.assertEqual(operator_runner._policy_uuid_catalog_variants(
            simple_key, "USING", "CAST(x AS pg_catalog.uuid)"),
            frozenset((operator_runner._normalize_policy_sql("CAST(x AS pg_catalog.uuid)"),)))
        for custom in ("evil.uuid", "custom.uuid", "other_schema.uuid"):
            expected = f"CAST(x AS {custom})"
            actual = "x::uuid"
            self.assertNotIn(operator_runner._normalize_policy_sql(actual),
                             operator_runner._policy_uuid_catalog_variants(key, "USING", expected))
        self.assertNotEqual(operator_runner._normalize_policy_sql("NULL"),
                            operator_runner._normalize_policy_sql("NULL::uuid"))
        self.assertNotEqual(operator_runner._normalize_policy_sql("'x'"),
                            operator_runner._normalize_policy_sql("'x'::text"))

    def test_all_seventeen_policy_fields_have_source_scoped_contracts(self):
        delta = operator_runner._chain_policy_contract()
        self.assertEqual(len(delta), 17)
        self.assertEqual(len(operator_runner._CHAIN_UUID_POLICY_FIELDS), 15)
        for key, row in delta.items():
            self.assertEqual(row[0:2], key)
            for field, index in (("USING", 5), ("WITH_CHECK", 6)):
                source = row[index]
                variants = operator_runner._policy_uuid_catalog_variants(key, field, source)
                self.assertIn(operator_runner._normalize_policy_sql(source), variants, (key, field))
                if (key, field) in operator_runner._CHAIN_UUID_POLICY_FIELDS:
                    self.assertTrue(any("::" in variant and "uuid" in variant
                                        for variant in variants), (key, field))

        baseline = [("tasks", "old_policy", "PERMISSIVE", ["jous_runtime"],
                     "SELECT", "true", None)]
        post = baseline + list(delta.values())
        self.assertTrue(operator_runner._policy_continuity_matches(baseline, post, delta))
        # An expression variant belongs only to its own policy and field.
        key = ("tasks", "jous_tasks_economic_processor_dispatch_claim_select")
        expected = delta[key]
        allowed = operator_runner._policy_uuid_catalog_variants(key, "USING", expected[5])
        catalog = next(value for value in allowed if value != operator_runner._normalize_policy_sql(expected[5]))
        changed = list(expected)
        changed[5] = " ".join(catalog)
        rows = [row for row in post if tuple(row[:2]) != key] + [tuple(changed)]
        self.assertTrue(operator_runner._policy_continuity_matches(baseline, rows, delta))
        changed[5] = "unexpected_catalog_expression"
        rows = [row for row in post if tuple(row[:2]) != key] + [tuple(changed)]
        self.assertFalse(operator_runner._policy_continuity_matches(baseline, rows, delta))

        # Every field's finite accepted set is checked through the complete
        # row comparator; no policy can borrow another row's UUID variant.
        for policy_key, source_row in delta.items():
            for field, index in (("USING", 5), ("WITH_CHECK", 6)):
                allowed = operator_runner._policy_uuid_catalog_variants(
                    policy_key, field, source_row[index])
                for catalog_tokens in allowed:
                    accepted = list(source_row)
                    accepted[index] = None if catalog_tokens is None else " ".join(catalog_tokens)
                    candidate_rows = [row for row in post if tuple(row[:2]) != policy_key]
                    candidate_rows.append(tuple(accepted))
                    self.assertTrue(operator_runner._policy_continuity_matches(
                        baseline, candidate_rows, delta), (policy_key, field, catalog_tokens))
            changed_row = list(source_row)
            changed_row[5] = (source_row[5] or "") + " AND false"
            candidate_rows = [row for row in post if tuple(row[:2]) != policy_key]
            candidate_rows.append(tuple(changed_row))
            self.assertFalse(operator_runner._policy_continuity_matches(
                baseline, candidate_rows, delta), policy_key)

        simple_key = ("supplier_economic_evidence", "supplier_economic_evidence_processor_select")
        simple_row = list(delta[simple_key])
        simple_row[5] = "x::uuid"
        candidate_rows = [row for row in post if tuple(row[:2]) != simple_key]
        candidate_rows.append(tuple(simple_row))
        self.assertFalse(operator_runner._policy_continuity_matches(
            baseline, candidate_rows, delta))

    def test_three_pg17_chain_policies_require_exact_bounded_structural_authority(self):
        delta = operator_runner._chain_policy_contract()
        contract = operator_runner._CHAIN_PG17_POLICY_STRUCTURAL_CONTRACT
        self.assertTrue({
            ("tasks", "jous_tasks_economic_processor_dispatch_claim_select"),
            ("route_decisions", "jous_route_decisions_pre_dispatch_economic_select"),
            ("provider_connections", "jous_provider_connections_select"),
        }.issubset(set(contract)))
        self.assertEqual(len(contract), 13)
        baseline = [("users", "existing", "PERMISSIVE", ["jous_runtime"], "SELECT", "true", None)]
        post = baseline + list(delta.values())
        structural = {
            key: {"using_tree_sha256": item["using_tree_sha256"],
                  "with_check_tree_sha256": item["with_check_tree_sha256"],
                  "dependencies_sha256": item["dependencies_sha256"]}
            for key, item in contract.items()
        }
        self.assertTrue(operator_runner._policy_continuity_matches(
            baseline, post, delta, structural))
        self.assertFalse(operator_runner._policy_continuity_matches(
            baseline, post, delta, {}))
        self.assertFalse(operator_runner._policy_continuity_matches(
            baseline, post, delta, {**structural, ("tasks", "unexpected"): {}}))

        for key in contract:
            with self.subTest(policy=key, mutation="tree"):
                changed = {name: dict(value) for name, value in structural.items()}
                field = "using_tree_sha256" if changed[key]["using_tree_sha256"] else "with_check_tree_sha256"
                changed[key][field] = "f" * 64
                self.assertFalse(operator_runner._policy_continuity_matches(
                    baseline, post, delta, changed))
            with self.subTest(policy=key, mutation="dependency"):
                changed = {name: dict(value) for name, value in structural.items()}
                changed[key]["dependencies_sha256"] = "f" * 64
                self.assertFalse(operator_runner._policy_continuity_matches(
                    baseline, post, delta, changed))
            with self.subTest(policy=key, mutation="metadata"):
                altered = list(delta[key])
                altered[3] = ("PUBLIC",)
                changed_rows = [row for row in post if tuple(row[:2]) != key] + [tuple(altered)]
                self.assertFalse(operator_runner._policy_continuity_matches(
                    baseline, changed_rows, delta, structural))

    def test_chain_policy_structural_contract_is_bound_to_migration_source(self):
        contract = operator_runner._CHAIN_PG17_POLICY_STRUCTURAL_CONTRACT
        self.assertEqual(len(contract), 13)
        for key, item in contract.items():
            with self.subTest(policy=key):
                self.assertIn(item["source_path"], operator_runner._CHAIN_PG17_POLICY_SOURCE_BLOBS)
                for field in ("using_source_sha256", "with_check_source_sha256",
                              "using_tree_sha256", "with_check_tree_sha256"):
                    if item[field] is not None:
                        self.assertRegex(item[field], r"^[0-9a-f]{64}$")
                self.assertRegex(item["dependencies_sha256"], r"^[0-9a-f]{64}$")
                self.assertEqual(operator_runner._chain_policy_contract()[key][0:2], key)

    def test_exact_policy_delta_and_mutations(self):
        delta = operator_runner._chain_policy_contract()
        self.assertEqual(len(delta), 17)
        self.assertIn(("tasks", "jous_tasks_economic_processor_dispatch_claim_select"), delta)
        self.assertIn(("route_decisions", "jous_route_decisions_pre_dispatch_economic_select"), delta)
        baseline = [("tasks", "old_policy", "PERMISSIVE", ["jous_runtime"], "SELECT", "true", None)]
        post = baseline + list(delta.values())
        self.assertTrue(operator_runner._policy_continuity_matches(baseline, post, delta))
        for key in delta:
            self.assertFalse(operator_runner._policy_continuity_matches(
                baseline, [row for row in post if tuple(row[:2]) != key], delta))
        self.assertFalse(operator_runner._policy_continuity_matches(baseline, post + [
            ("tasks", "unexpected", "PERMISSIVE", ["PUBLIC"], "SELECT", "true", None)], delta))
        key = ("provider_connections", "jous_provider_connections_insert")
        original = delta[key]
        for pos, value in ((0, "wrong_table"), (2, "RESTRICTIVE"), (3, ("PUBLIC",)),
                           (3, ("jous_runtime", "PUBLIC")), (4, "ALL"),
                           (5, "true"), (6, "true")):
            altered = list(original); altered[pos] = value
            rows = [row for row in post if tuple(row[:2]) != key] + [tuple(altered)]
            self.assertFalse(operator_runner._policy_continuity_matches(baseline, rows, delta), pos)
        # Exact catalog shape checks cover the complex expression fields too.
        key = ("provider_connections", "jous_provider_connections_select")
        original = delta[key]
        for pos, replacement in ((5, "true"), (3, ("PUBLIC",)),
                                 (4, "ALL"), (2, "RESTRICTIVE"), (0, "wrong_table")):
            altered = list(original); altered[pos] = replacement
            rows = [row for row in post if tuple(row[:2]) != key] + [tuple(altered)]
            self.assertFalse(operator_runner._policy_continuity_matches(baseline, rows, delta), pos)
        key = ("provider_data_transmission_authorizations", "jous_provider_transmission_revoke")
        original = delta[key]
        self.assertIsNotNone(original[5])
        self.assertIsNotNone(original[6])
        altered = list(original); altered[6] = "true"
        rows = [row for row in post if tuple(row[:2]) != key] + [tuple(altered)]
        self.assertFalse(operator_runner._policy_continuity_matches(baseline, rows, delta))

    def test_catalog_acl_contract_detects_extras_and_missing(self):
        new_acl = operator_runner._chain_new_table_acl_contract()
        self.assertEqual({row[0] for row in new_acl}, operator_runner._CHAIN_NEW_TABLES)
        baseline = [("tasks", "id", "postgres", "jous_runtime", "SELECT", False)]
        additions = {("tasks", col, "postgres", "jous_economic_processor", "SELECT", False)
                     for col in ("id", "organization_id", "project_id", "actor_user_id",
                                 "dispatch_claim_id", "dispatch_deadline_at")}
        additions.update(("route_pricing_versions", "cached_input_price_per_1m", "postgres", role, "SELECT", False)
                         for role in ("jous_runtime", "jous_economic_processor"))
        additions.add(("usage_events", "cached_input_tokens", "postgres", "jous_economic_processor", "SELECT", False))
        additions.update(("route_decisions", col, "postgres", "jous_runtime", privilege, False)
                         for col in operator_runner._CEPC_COLUMNS for privilege in ("SELECT", "INSERT"))
        post = baseline + list(additions | new_acl)
        self.assertTrue(operator_runner._catalog_acl_continuity_matches(baseline, post, new_acl))
        for row in new_acl | additions:
            self.assertFalse(operator_runner._catalog_acl_continuity_matches(
                baseline, [x for x in post if x != row], new_acl))
        for grantee in ("PUBLIC", "anon", "authenticated", "service_role", "unrelated_role",
                        "jous_runtime", "jous_economic_processor", "jous_security_reader"):
            extra = ("provider_connection_events", None, "postgres", grantee, "TRUNCATE", False)
            self.assertFalse(operator_runner._catalog_acl_continuity_matches(baseline, post + [extra], new_acl))
        for extra in (("provider_connection_events", "id", "postgres", "unrelated_role", "SELECT", False),
                      ("provider_connection_events", "id", "postgres", "jous_runtime", "INSERT", True),
                      ("provider_connection_events", None, "postgres", "jous_runtime", "SELECT", False),
                      ("provider_connection_events", None, "postgres", "unrelated_role", "SELECT", False),
                      ("provider_connection_events", "id", "postgres", "jous_runtime", "SELECT", True),
                      ("provider_connection_events", "id", "postgres", "PUBLIC", "SELECT", True)):
            self.assertFalse(operator_runner._catalog_acl_continuity_matches(baseline, post + [extra], new_acl))

    def test_preexisting_owner_acl_continuity_is_exact(self):
        baseline = [("tasks", None, "postgres", "postgres", "SELECT", False)]
        self.assertTrue(operator_runner._owner_acl_continuity_matches(baseline, list(baseline)))
        for changed in ([], baseline + [("tasks", "id", "postgres", "postgres", "SELECT", False)],
                        [("tasks", None, "postgres", "postgres", "SELECT", True)],
                        [("tasks", None, "postgres", "different_owner", "SELECT", False)]):
            self.assertFalse(operator_runner._owner_acl_continuity_matches(baseline, changed))

    def test_catalog_acl_snapshots_use_null_as_no_explicit_acl(self):
        runner_source = Path(operator_runner.__file__).read_text(encoding="utf-8")
        self.assertNotIn("CAST('{}' AS pg_catalog.aclitem[])", runner_source)

        class Result:
            def __init__(self, rows):
                self.rows = rows

            def all(self):
                return self.rows

        class CatalogConnection:
            def __init__(self):
                self.queries = []

            def execute(self, statement, params=None):
                sql = str(statement)
                self.queries.append(sql)
                compact_sql = re.sub(r"\s+", "", sql)
                if "aclexplode(att.attacl)" not in compact_sql or "CAST('{}'" in compact_sql:
                    raise AssertionError("snapshot must pass nullable ACL directly")
                # Model catalog columns with no ACL and one explicit ACL.
                column_acl_fixtures = [("no_acl", None, []), ("id", "explicit", None)]
                if "a.grantee=c.relowner" in sql:
                    relation_rows = [("tasks", None, "postgres", "postgres", "SELECT", False)]
                    explicit_rows = [[], [("tasks", "id", "postgres", "postgres", "UPDATE", False)]]
                else:
                    relation_rows = [("tasks", None, "postgres", "PUBLIC", "SELECT", False)]
                    explicit_rows = [[], [("tasks", "id", "postgres", "unrelated_role", "UPDATE", True)]]
                # A NULL catalog ACL has no explicit entries; it is never
                # represented as a PUBLIC or owner privilege.
                if column_acl_fixtures[0][1] is not None:
                    raise AssertionError("NULL ACL fixture must have no explicit entries")
                return Result(relation_rows + [row for fixture, rows in
                                               zip(column_acl_fixtures, explicit_rows)
                                               if fixture[1] is not None for row in rows])

        connection = CatalogConnection()
        actual = operator_runner._catalog_acl_snapshot(connection, {"tasks"})
        self.assertEqual(actual, [
            ("tasks", None, "postgres", "PUBLIC", "SELECT", False),
            ("tasks", "id", "postgres", "unrelated_role", "UPDATE", True),
        ])
        self.assertFalse(any(row[1] == "no_acl" for row in actual))
        self.assertTrue(any("acldefault('r',c.relowner)" in query for query in connection.queries))

        owner_connection = CatalogConnection()
        owner_rows = operator_runner._catalog_owner_acl_snapshot(owner_connection, {"tasks"})
        self.assertEqual(owner_rows, [
            ("tasks", None, "postgres", "postgres", "SELECT", False),
            ("tasks", "id", "postgres", "postgres", "UPDATE", False),
        ])
        self.assertFalse(any(row[1] == "no_acl" for row in owner_rows))
        self.assertEqual(len(owner_connection.queries), 1)

    def test_nullable_acl_snapshot_rows_remain_fail_closed(self):
        class Result:
            def all(self):
                return [("tasks", "id", "postgres", "jous_runtime", "SELECT", False)]

        class CatalogConnection:
            def execute(self, statement, params=None):
                compact_sql = re.sub(r"\s+", "", str(statement))
                if "aclexplode(att.attacl)" not in compact_sql or "CAST('{}'" in compact_sql:
                    raise AssertionError("snapshot must pass nullable ACL directly")
                return Result()

        baseline = operator_runner._catalog_acl_snapshot(CatalogConnection(), {"tasks"})
        new_acl = operator_runner._chain_new_table_acl_contract()
        additions = {
            ("tasks", col, "postgres", "jous_economic_processor", "SELECT", False)
            for col in ("id", "organization_id", "project_id", "actor_user_id",
                        "dispatch_claim_id", "dispatch_deadline_at")
        }
        additions.update(("route_pricing_versions", "cached_input_price_per_1m", "postgres", role, "SELECT", False)
                         for role in ("jous_runtime", "jous_economic_processor"))
        additions.add(("usage_events", "cached_input_tokens", "postgres", "jous_economic_processor", "SELECT", False))
        additions.update(("route_decisions", col, "postgres", "jous_runtime", privilege, False)
                         for col in operator_runner._CEPC_COLUMNS for privilege in ("SELECT", "INSERT"))
        expected = baseline + list(additions | new_acl)
        self.assertTrue(operator_runner._catalog_acl_continuity_matches(baseline, expected, new_acl))
        for extra in (("tasks", "id", "postgres", "PUBLIC", "SELECT", False),
                      ("tasks", "id", "postgres", "unrelated_role", "UPDATE", False),
                      ("tasks", "id", "postgres", "jous_runtime", "SELECT", True)):
            self.assertFalse(operator_runner._catalog_acl_continuity_matches(
                baseline, expected + [extra], new_acl), extra)

        class MalformedExplicitAclConnection:
            def execute(self, statement, params=None):
                raise RuntimeError("catalog ACL expansion failed")

        with self.assertRaisesRegex(RuntimeError, "catalog ACL expansion failed"):
            operator_runner._catalog_acl_snapshot(MalformedExplicitAclConnection(), {"tasks"})

    def test_integrated_migration_continuity_snapshots(self):
        grants_before = {"relations": [], "columns": []}
        tasks = ("id", "organization_id", "project_id", "actor_user_id", "dispatch_claim_id", "dispatch_deadline_at")
        additions = {("jous_economic_processor", "public", "tasks", c, "SELECT", "NO") for c in tasks}
        additions.update((r, "public", "route_pricing_versions", "cached_input_price_per_1m", "SELECT", "NO")
                         for r in ("jous_runtime", "jous_economic_processor"))
        additions.add(("jous_economic_processor", "public", "usage_events", "cached_input_tokens", "SELECT", "NO"))
        additions.update(("jous_runtime", "public", "route_decisions", c, p, "NO")
                         for c in operator_runner._CEPC_COLUMNS for p in ("SELECT", "INSERT"))
        grants_after = {"relations": [], "columns": sorted(additions)}
        acl_before = []
        acl_delta = {(table, column, "postgres", role, privilege, False)
                     for role, _schema, table, column, privilege, _grantable in additions}
        acl_new = operator_runner._chain_new_table_acl_contract()
        acl_after = list(acl_delta | acl_new)
        rls_before = [("tasks", True, True)]
        rls_after = rls_before + [(x, True, True) for x in operator_runner._CHAIN_NEW_TABLES]
        policies_before = []
        policies = operator_runner._chain_policy_contract()
        policies_after = list(policies.values())
        def passes(g, r, p, a):
            return (operator_runner._preexisting_grants_match(grants_before, g) and
                    operator_runner._rls_continuity_matches(rls_before, r) and
                    operator_runner._policy_continuity_matches(policies_before, p, policies) and
                    operator_runner._catalog_acl_continuity_matches(acl_before, a, acl_new))
        self.assertTrue(passes(grants_after, rls_after, policies_after, acl_after))
        self.assertFalse(passes({"relations": [], "columns": grants_after["columns"][1:]}, rls_after, policies_after, acl_after))
        self.assertFalse(passes(grants_after, rls_after[:-1], policies_after, acl_after))
        self.assertFalse(passes(grants_after, rls_after, policies_after[:-1], acl_after))
        self.assertFalse(passes(grants_after, rls_after, policies_after, acl_after[:-1]))

    def test_exact_preexisting_grants_and_each_delta(self):
        base = {"relations": [], "columns": [("jous_runtime", "public", "tasks", "id", "SELECT", "NO")]}
        additions = {
            ("jous_economic_processor", "public", "tasks", c, "SELECT", "NO")
            for c in ("id", "organization_id", "project_id", "actor_user_id",
                      "dispatch_claim_id", "dispatch_deadline_at")}
        additions.update((r, "public", "route_pricing_versions", "cached_input_price_per_1m", "SELECT", "NO")
                         for r in ("jous_runtime", "jous_economic_processor"))
        additions.add(("jous_economic_processor", "public", "usage_events", "cached_input_tokens", "SELECT", "NO"))
        additions.update(("jous_runtime", "public", "route_decisions", c, p, "NO")
                         for c in operator_runner._CEPC_COLUMNS for p in ("SELECT", "INSERT"))
        complete = {"relations": [], "columns": base["columns"] + sorted(additions)}
        self.assertTrue(operator_runner._preexisting_grants_match(base, complete))
        for row in additions:
            missing = {"relations": [], "columns": [x for x in complete["columns"] if x != row]}
            self.assertFalse(operator_runner._preexisting_grants_match(base, missing), row)
        for row in (("jous_economic_processor", "public", "tasks", "id", "UPDATE", "NO"),
                    ("jous_security_reader", "public", "route_pricing_versions", "cached_input_price_per_1m", "SELECT", "NO"),
                    ("jous_economic_processor", "public", "usage_events", "cached_input_tokens", "UPDATE", "NO"),
                    ("jous_runtime", "public", "route_decisions", operator_runner._CEPC_COLUMNS[0], "UPDATE", "NO")):
            self.assertFalse(operator_runner._preexisting_grants_match(base,
                {"relations": [], "columns": complete["columns"] + [row]}), row)

    def test_exact_rls_baseline_and_seven_new_tables(self):
        base = [("tasks", True, True)]
        new = [(name, True, True) for name in sorted(operator_runner._CHAIN_NEW_TABLES)]
        self.assertEqual(len(new), 7)
        self.assertTrue(operator_runner._rls_continuity_matches(base, base + new))
        self.assertFalse(operator_runner._rls_continuity_matches(base, base + new[:-1]))
        self.assertFalse(operator_runner._rls_continuity_matches(base, base + new + [("unexpected", True, True)]))
        self.assertFalse(operator_runner._rls_continuity_matches(base, [("tasks", True, False)] + new))
        self.assertFalse(operator_runner._rls_continuity_matches(base, base + [(new[0][0], True, False)] + new[1:]))


class ExactCommitGateContractTests(unittest.TestCase):
    def _catalog_fixture(self):
        source = _published_contract()
        pg17_pairs = operator_runner._PG17_CHECK_DEFINITION_PAIRS
        constraints = []
        for name, definition in source["constraints"].items():
            prefix = next(prefix for prefix, _code in (
                ("PRIMARY KEY", "p"), ("UNIQUE", "u"), ("FOREIGN KEY", "f"), ("CHECK", "c"))
                if definition.strip().upper().startswith(prefix))
            code = {"PRIMARY KEY": "p", "UNIQUE": "u", "FOREIGN KEY": "f", "CHECK": "c"}[prefix]
            catalog_definition = pg17_pairs[name][1] if name in pg17_pairs else definition
            constraints.append(("public", name, source["constraint_tables"][name], code,
                                catalog_definition, True))
        pg17_index_pairs = operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS
        indexes = [(name, table, unique, columns,
                    pg17_index_pairs[name][1] if name in pg17_index_pairs else predicate,
                    True, True)
                   for name, (table, columns, unique, predicate) in source["indexes"].items()]
        policies = [(name, table, permissive.upper(), command, list(roles), qual, check)
                    for name, (table, permissive, command, roles, qual, check) in source["policies"].items()]
        policy_structures = {}
        for name, (table, permissive, command_name, roles) in operator_runner._PG17_POLICY_METADATA.items():
            policy_structures[name] = {
                "policy_oid": 9001 if name.endswith("events_select") else 9002,
                "relation_oid": 9101 if name.endswith("events_select") else 9102,
                "schema": "public", "table": table, "relkind": "r", "command": "r",
                "permissive": True, "roles": roles, "with_check": None,
                "tree_sha256": operator_runner._PG17_POLICY_TREE_SHA256[name],
                "dependencies": operator_runner._PG17_POLICY_DEPENDENCY_IDENTITIES[name],
                "dependency_contract_valid": True,
                "server_version_num": 170011,
            }
        functions = [(name, "", returns, "plpgsql", False, "postgres", ["search_path=pg_catalog"],
                      body, True) for name, (returns, body) in source["functions"].items()]
        triggers = []
        for name, definition in source["triggers"].items():
            expected = source["trigger_structures"][name]
            triggers.append((name, "public", expected["table"], "r", False,
                             "public", expected["function"], expected["function_arguments"],
                             expected["function_result"], expected["tgtype"], "O", 0, True,
                             True, False, False, expected["update_columns"], definition))
        columns = [(table, name, sql_type, not_null, default)
                   for table, specs in source["columns"].items()
                   for name, (sql_type, not_null, default) in specs.items()]
        return {"source": source, "columns": columns, "constraints": constraints,
                "indexes": indexes, "policies": policies, "policy_structures": policy_structures,
                "functions": functions,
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
        self.assertEqual(set(contract["trigger_structures"]), {
            "customer_commercial_price_event_guard",
            "customer_commercial_price_events_immutable",
            "customer_commercial_price_versions_immutable",
            "route_decision_customer_price_guard",
        })

    def test_authorized_trigger_source_drift_fails_closed(self):
        original = operator_runner._migration_statements()
        self.assertEqual(len(operator_runner._PG17_TRIGGER_SOURCE_SHA256), 4)
        for name in operator_runner._PG17_TRIGGER_SOURCE_SHA256:
            changed = list(original)
            index = next(i for i, statement in enumerate(changed)
                         if statement.startswith("CREATE TRIGGER " + name + " "))
            changed[index] = changed[index].replace("BEFORE", "AFTER", 1)
            with self.subTest(trigger=name):
                with patch("run_development_migration._migration_statements", return_value=changed):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE"):
                        _published_contract()

    def test_pg17_policy_using_source_catalog_pairs_pass_verifier_boundary(self):
        fixture = self._catalog_fixture()
        source_contract = operator_runner._PG17_POLICY_SOURCE_SHA256
        self.assertEqual(set(source_contract), {
            "jous_customer_price_events_select", "jous_customer_price_select",
        })
        self.assertEqual(len(source_contract), 2)
        self.assertEqual(len(operator_runner._PG17_POLICY_TREE_SHA256), 2)
        raw_sources = operator_runner._policy_source_expressions()
        for name, source_digest in source_contract.items():
            with self.subTest(policy=name):
                expected = fixture["source"]["policies"][name]
                row = next(row for row in fixture["policies"] if row[0] == name)
                self.assertEqual(expected[:4], operator_runner._PG17_POLICY_METADATA[name])
                self.assertEqual(expected[4], operator_runner._normalize_catalog_sql(raw_sources[name][4]))
                self.assertEqual(hashlib.sha256(raw_sources[name][4].encode()).hexdigest(), source_digest)
                self.assertIsNone(expected[5])
                self.assertIsNone(row[6])
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)
        # Rendered qual text is not an acceptance input: both search_path forms
        # may vary while the stored structure and exact source remain fixed.
        for row_index, row in enumerate(fixture["policies"]):
            changed = list(row)
            changed[5] = "context-dependent unqualified or public-qualified rendering"
            fixture["policies"][row_index] = tuple(changed)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_pg17_policy_source_drift_holds_with_catalog_fixed(self):
        mutations = {
            "jous_customer_price_events_select": (
                ("'jous.organization_id'", "'jous.project_id'"),
                ("=36", "=35"),
                ("'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
                 "'^[0-9a-f]{8}$'"),
                ("::uuid", "::text"),
                ("elsenull", "elsetrue"),
                ("customer_commercial_price_versions", "other_versions"),
                ("v.authority_id=customer_commercial_price_events.authority_id",
                 "v.authority_id<>customer_commercial_price_events.authority_id"),
                ("andv.authority_version", "orv.authority_version"),
            ),
            "jous_customer_price_select": (
                ("'jous.organization_id'", "'jous.project_id'"),
                ("=36", "=35"),
                ("'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
                 "'^[0-9a-f]{8}$'"),
                ("::uuid", "::text"),
                ("elsenull", "elsetrue"),
                ("'APPROVED'", "'REVOKED'"),
                ("approval_status='APPROVED'and", ""),
                ("andorganization_id=", "ororganization_id="),
            ),
        }
        for name, replacements in mutations.items():
            for old, new in replacements:
                with self.subTest(policy=name, mutation=old):
                    fixture = self._catalog_fixture()
                    expected = list(fixture["source"]["policies"][name])
                    self.assertIn(old, expected[4])
                    expected[4] = expected[4].replace(old, new, 1)
                    fixture["source"]["policies"][name] = tuple(expected)
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)

        statements = list(operator_runner._migration_statements())
        index = next(i for i, statement in enumerate(statements)
                     if statement.startswith("CREATE POLICY jous_customer_price_events_select"))
        statements[index] = statements[index].replace("'jous.organization_id'", "'jous.project_id'", 1)
        fixture = self._catalog_fixture()
        with patch("run_development_migration._migration_statements", return_value=statements), \
             patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_pg17_policy_catalog_drift_and_unknown_forms_hold(self):
        for name in operator_runner._PG17_POLICY_TREE_SHA256:
            for field, value in (("tree_sha256", "0" * 64),
                                 ("dependency_contract_valid", False),
                                 ("server_version_num", 160000)):
                with self.subTest(policy=name, field=field):
                    fixture = self._catalog_fixture()
                    fixture["policy_structures"][name][field] = value
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)

    def test_pg17_policy_structural_metadata_and_dependency_sets_are_exact(self):
        mutations = (
            ("schema", "evil"), ("table", "other_table"), ("relkind", "v"),
            ("command", "a"), ("permissive", False), ("roles", ()),
            ("with_check", "true"), ("dependency_contract_valid", False),
            ("server_version_num", 160000),
        )
        for name in operator_runner._PG17_POLICY_TREE_SHA256:
            for field, value in mutations:
                with self.subTest(policy=name, field=field):
                    fixture = self._catalog_fixture()
                    fixture["policy_structures"][name][field] = value
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)
            fixture = self._catalog_fixture()
            structure = fixture["policy_structures"][name]
            structure["dependencies"] = frozenset(
                set(structure["dependencies"]) |
                {("evil", "customer_commercial_price_versions", "authority_id", "uuid")})
            with patch("run_development_migration._catalog_contract", return_value=fixture):
                with self.assertRaisesRegex(
                        DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                    _verify_exact_catalog_contract(None)

    def test_pg17_policy_tree_unknown_catalog_identity_fails_closed(self):
        class EmptyResult:
            @staticmethod
            def all():
                return []

        class EmptyConnection:
            @staticmethod
            def execute(_statement, _parameters):
                return EmptyResult()

        with self.assertRaisesRegex(
                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
            operator_runner._policy_tree_fingerprint(
                EmptyConnection(), "{CONST :consttype 999999 :constvalue <>}")

        with self.assertRaisesRegex(
                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
            operator_runner._policy_tree_fingerprint(EmptyConnection(), "{FUTUREPGNODE :value 1}")

        for field, node in (("function", "{FUNCEXPR :funcid 999999}"),
                            ("operator", "{OPEXPR :opno 999999}")):
            with self.subTest(catalog_identity=field):
                with self.assertRaisesRegex(
                        DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                    operator_runner._policy_tree_fingerprint(EmptyConnection(), node)

    def test_pg17_policy_tree_oid_normalization_uses_resolved_identities(self):
        class Result:
            def __init__(self, rows):
                self.rows = rows

            def all(self):
                return self.rows

        class IdentityConnection:
            def __init__(self, function_oid, operator_oid, collation_oid, operator_name="~",
                         function_name="current_setting"):
                self.function_oid = function_oid
                self.operator_oid = operator_oid
                self.collation_oid = collation_oid
                self.operator_name = operator_name
                self.function_name = function_name

            def execute(self, statement, _parameters):
                sql = str(statement)
                if "pg_catalog.pg_proc" in sql:
                    return Result([(self.function_oid, "pg_catalog", self.function_name,
                                    "text, boolean", "text", "s", True, False)])
                if "pg_catalog.pg_operator" in sql:
                    return Result([(self.operator_oid, "pg_catalog", self.operator_name,
                                    "text", "text", "boolean")])
                if "pg_catalog.pg_type" in sql:
                    return Result([(16, "pg_catalog", "bool", "b")])
                if "pg_catalog.pg_collation" in sql:
                    return Result([(self.collation_oid, "pg_catalog", "default", -1)])
                return Result([])

        tree_a = "{OPEXPR :opno 100 :opfuncid 200 :opresulttype 16 :opcollid 0 :inputcollid 300}"
        tree_b = "{OPEXPR :opno 110 :opfuncid 210 :opresulttype 16 :opcollid 0 :inputcollid 310}"
        fingerprint_a = operator_runner._policy_tree_fingerprint(
            IdentityConnection(200, 100, 300), tree_a)
        fingerprint_b = operator_runner._policy_tree_fingerprint(
            IdentityConnection(210, 110, 310), tree_b)
        self.assertEqual(fingerprint_a, fingerprint_b)
        changed = operator_runner._policy_tree_fingerprint(
            IdentityConnection(210, 110, 310, operator_name="="), tree_b)
        self.assertNotEqual(fingerprint_a, changed)
        changed_function = operator_runner._policy_tree_fingerprint(
            IdentityConnection(210, 110, 310, function_name="length"), tree_b)
        self.assertNotEqual(fingerprint_a, changed_function)

    def test_pg17_policy_constants_normalize_by_semantic_value_across_endianness(self):
        def constant(type_name, length, byval, is_null, value):
            return (f"{{CONST :consttype <type:{type_name}> :consttypmod -1 "
                    ":constcollid <collation:pg_catalog.default#encoding=-1> "
                    f":constlen {length} :constbyval {str(byval).lower()} "
                    f":constisnull {str(is_null).lower()} :location -1 :constvalue {value}}}")

        def tree(order):
            int36 = [36, 0, 0, 0, 0, 0, 0, 0] if order == "little" else [0, 0, 0, 0, 0, 0, 0, 36]
            int1 = [1, 0, 0, 0, 0, 0, 0, 0] if order == "little" else [0, 0, 0, 0, 0, 0, 0, 1]
            head = [24, 0, 0, 0] if order == "little" else [0, 0, 0, 24]
            text_bytes = head + [65, 66]
            return " ".join((
                constant("pg_catalog.int4#kind=b", 4, True, False,
                         "4 [ " + " ".join(map(str, int36)) + " ]"),
                constant("pg_catalog.int4#kind=b", 4, True, False,
                         "4 [ " + " ".join(map(str, int1)) + " ]"),
                constant("pg_catalog.bool#kind=b", 1, True, False,
                         "1 [ 1 0 0 0 0 0 0 0 ]"),
                constant("pg_catalog.text#kind=b", -1, False, False,
                         "6 [ " + " ".join(map(str, text_bytes)) + " ]"),
                constant("pg_catalog.uuid#kind=b", 16, False, True, "<>"),
            ))

        little = operator_runner._normalize_policy_constant_values(tree("little"))
        big = operator_runner._normalize_policy_constant_values(tree("big"))
        self.assertEqual(little, big)
        self.assertIn("semanticvalue 36", little)
        self.assertIn("semanticvalue UTF8_HEX:4142", little)
        self.assertIn("semanticvalue NULL", little)

    def test_pg17_policy_constants_normalize_zero_and_unknown_cstrings(self):
        def constant(type_name, length, byval, value):
            return (f"{{CONST :consttype <type:{type_name}> :consttypmod -1 "
                    ":constcollid <collation:INVALID> "
                    f":constlen {length} :constbyval {str(byval).lower()} "
                    f":constisnull false :location -1 :constvalue {value}}}")

        zero = constant("pg_catalog.int4#kind=b", 4, True,
                        "4 [ 0 0 0 0 0 0 0 0 ]")
        cstring = constant("pg_catalog.unknown#kind=p", -2, False,
                           "13 [ 105 110 112 117 116 95 116 111 107 101 110 115 0 ]")
        normalized = operator_runner._normalize_policy_constant_values(zero + " " + cstring)
        self.assertIn("semanticvalue 0", normalized)
        self.assertIn("semanticvalue CSTRING_UTF8_HEX:696e7075745f746f6b656e73", normalized)

        for changed in (
                constant("pg_catalog.unknown#kind=p", -2, False,
                         "13 [ 105 110 112 117 116 95 116 111 107 101 110 115 1 ]"),
                constant("pg_catalog.unknown#kind=p", -2, False,
                         "12 [ 105 110 112 117 116 95 116 111 107 101 110 115 ]"),
                constant("pg_catalog.int4#kind=b", 4, True,
                         "4 [ 1 0 0 0 0 0 0 1 ]"),
        ):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                operator_runner._normalize_policy_constant_values(changed)

    def test_pg17_0009_policy_contract_is_complete_and_bound_to_migration_source(self):
        contract = operator_runner._DEVELOPMENT_0009_POLICY_SOURCE_CONTRACT
        self.assertEqual(operator_runner._DEVELOPMENT_0009_POLICY_STRUCTURE_VERSION,
                         "JOUS_DEVELOPMENT_0009_POLICY_STRUCTURE_V1")
        self.assertEqual(len(contract), 36)
        source_root = ROOT / "services/api/migrations/versions"
        captured = {}

        class SourceOp:
            def __init__(self):
                self.statements = []

            def execute(self, statement, *_args, **_kwargs):
                self.statements.append(str(statement))

            def __getattr__(self, _name):
                return lambda *_args, **_kwargs: None

        for path in sorted(source_root.glob("000[1-9]_*.py")):
            spec = importlib.util.spec_from_file_location("b4_source_" + path.stem, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            source_op = SourceOp()
            module.op = source_op
            module.upgrade()
            blob = hashlib.sha1(
                b"blob " + str(len(path.read_bytes().replace(b"\r\n", b"\n"))).encode("ascii") +
                b"\0" + path.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for statement in source_op.statements:
                match = re.match(r"\s*(CREATE|DROP)\s+POLICY\s+(\w+)", statement, re.I)
                if not match:
                    continue
                action, name = match.groups()
                if action.upper() == "DROP":
                    captured.pop(name, None)
                else:
                    captured[name] = (path, blob, hashlib.sha256(statement.encode()).hexdigest(), statement)
        self.assertEqual(set(captured), set(contract))
        command_codes = {"SELECT": "r", "INSERT": "a", "UPDATE": "w", "DELETE": "d", "ALL": "*"}
        source_policy = re.compile(
            r"CREATE\s+POLICY\s+(\w+)\s+ON\s+(\w+)\.(\w+)\s+"
            r"(?:AS\s+(PERMISSIVE|RESTRICTIVE)\s+)?FOR\s+(\w+)\s+TO\s+([\w, ]+?)\s+"
            r"(?:USING|WITH\s+CHECK)\s*\(", re.I | re.S)
        for name, (path, blob, statement_sha, statement) in captured.items():
            match = source_policy.match(statement)
            self.assertIsNotNone(match, name)
            source_name, schema, table, mode, command, roles = match.groups()
            expected = contract[name]
            with self.subTest(policy=name):
                self.assertEqual(source_name, name)
                self.assertEqual(contract[name]["source_path"],
                                 path.relative_to(ROOT).as_posix())
                self.assertEqual(contract[name]["source_blob"], blob)
                self.assertEqual(contract[name]["source_statement_sha256"], statement_sha)
                self.assertEqual((schema, table), (expected["schema"], expected["table"]))
                self.assertEqual(command_codes[command.upper()], expected["command"])
                self.assertEqual((mode or "PERMISSIVE").casefold() == "permissive",
                                 expected["permissive"])
                self.assertEqual(tuple(role.strip() for role in roles.split(",")),
                                 tuple(expected["roles"]))
                self.assertEqual(len(contract[name]["using_sha256"] or ""),
                                 64 if contract[name]["using_sha256"] else 0)
                self.assertEqual(len(contract[name]["with_check_sha256"] or ""),
                                 64 if contract[name]["with_check_sha256"] else 0)
                self.assertTrue(contract[name]["dependencies"])

    def test_pg17_0009_policy_structural_verifier_checks_complete_inventory(self):
        contract = operator_runner._DEVELOPMENT_0009_POLICY_SOURCE_CONTRACT

        class Result:
            def __init__(self, rows=(), scalar=None):
                self.rows = list(rows)
                self.scalar = scalar

            def all(self):
                return self.rows

            def scalar_one(self):
                return self.scalar

        class PolicyConnection:
            def __init__(self):
                self.version = 170011
                self.rows = []
                self.by_oid = {}
                for oid, (name, expected) in enumerate(sorted(contract.items()), 1000):
                    relation_oid = 2000 + oid
                    self.by_oid[oid] = expected["dependencies"]
                    self.rows.append((oid, name, relation_oid, expected["command"],
                                      expected["permissive"], expected["roles"],
                                      "USING:" + name if expected["using_sha256"] else None,
                                      "CHECK:" + name if expected["with_check_sha256"] else None,
                                      expected["schema"], expected["table"], "r"))

            def execute(self, statement, params=None):
                sql = str(statement)
                if "server_version_num" in sql:
                    return Result(scalar=self.version)
                if "FROM pg_catalog.pg_policy p" in sql:
                    return Result(self.rows)
                if "FROM pg_catalog.pg_depend d" in sql:
                    oid = int(params["oid"])
                    return Result([tuple(item) for item in self.by_oid[oid]])
                raise AssertionError("unexpected query in policy verifier test: " + sql)

        def run(connection):
            def fingerprint(_connection, tree):
                if tree.endswith(":mutated"):
                    return "0" * 64
                name = tree.split(":", 1)[1]
                return contract[name]["using_sha256" if tree.startswith("USING:")
                                      else "with_check_sha256"]

            with patch("run_development_migration._policy_tree_fingerprint",
                       side_effect=fingerprint):
                return operator_runner._development_0009_policy_structural_catalog(connection)

        verified = run(PolicyConnection())
        self.assertEqual(set(verified), set(contract))
        self.assertEqual(len(verified), 36)

        mutations = (
            ("missing", lambda c: c.rows.pop()),
            ("extra", lambda c: c.rows.append(c.rows[0])),
            ("wrong_name", lambda c: c.rows.__setitem__(0, c.rows[0][:1] + ("evil_policy",) + c.rows[0][2:])),
            ("wrong_table", lambda c: c.rows.__setitem__(0, c.rows[0][:9] + ("evil_table",) + c.rows[0][10:])),
            ("wrong_schema", lambda c: c.rows.__setitem__(0, c.rows[0][:8] + ("evil",) + c.rows[0][9:])),
            ("wrong_command", lambda c: c.rows.__setitem__(0, c.rows[0][:3] + ("r",) + c.rows[0][4:])),
            ("wrong_role", lambda c: c.rows.__setitem__(0, c.rows[0][:5] + (["evil_role"],) + c.rows[0][6:])),
            ("dependency", lambda c: c.by_oid.update({c.rows[0][0]: []})),
            ("using", lambda c: c.rows.__setitem__(0, c.rows[0][:6] + ("USING:mutated",) + c.rows[0][7:])),
            ("with_check", lambda c: c.rows.__setitem__(0, c.rows[0][:7] + ("CHECK:mutated",) + c.rows[0][8:])),
            ("unsupported_version", lambda c: setattr(c, "version", 160000)),
        )
        for label, mutate in mutations:
            with self.subTest(mutation=label):
                connection = PolicyConnection()
                mutate(connection)
                with self.assertRaises(DevelopmentMigrationHold):
                    run(connection)

        name = next(iter(contract))
        with patch.dict(contract, {name: dict(contract[name], source_blob="0" * 40)}):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE"):
                run(PolicyConnection())

    def test_pg17_policy_structural_catalog_missing_relation_fails_closed(self):
        class Result:
            def __init__(self, rows=(), scalar=None):
                self.rows = rows
                self.scalar = scalar

            def all(self):
                return self.rows

            def scalar_one(self):
                return self.scalar

        class MissingRelationConnection:
            @staticmethod
            def execute(statement, _parameters=None):
                sql = str(statement)
                if "server_version_num" in sql:
                    return Result(scalar=170011)
                if "FROM pg_catalog.pg_policy" in sql and "pg_catalog.pg_depend" not in sql:
                    return Result([
                        (1, "jous_customer_price_events_select", 11, "r", True,
                         ["jous_runtime"], "{}", None, "public", "customer_commercial_price_events", "r"),
                        (2, "jous_customer_price_select", 12, "r", True,
                         ["jous_runtime"], "{}", None, "public", "customer_commercial_price_versions", "r"),
                    ])
                return Result([])

        with self.assertRaisesRegex(
                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
            operator_runner._policy_structural_catalog(MissingRelationConnection())

    def test_pg17_policy_structural_catalog_duplicate_relation_and_missing_column_hold(self):
        class Result:
            def __init__(self, rows=(), scalar=None):
                self.rows = rows
                self.scalar = scalar

            def all(self):
                return self.rows

            def scalar_one(self):
                return self.scalar

        class LookupConnection:
            def __init__(self, duplicate=False):
                self.duplicate = duplicate

            def execute(self, statement, parameters=None):
                sql = str(statement)
                if "server_version_num" in sql:
                    return Result(scalar=170011)
                if "FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid" in sql:
                    return Result([
                        (1, "jous_customer_price_events_select", 11, "r", True,
                         ["jous_runtime"], "{}", None, "public", "customer_commercial_price_events", "r"),
                        (2, "jous_customer_price_select", 12, "r", True,
                         ["jous_runtime"], "{}", None, "public", "customer_commercial_price_versions", "r"),
                    ])
                if "pg_catalog.pg_depend" in sql:
                    return Result([])
                if "WHERE n.nspname='public' AND c.relname=:table" in sql:
                    table = parameters["table"]
                    oid = 11 if table == "customer_commercial_price_events" else 12
                    found = [(oid, "r")]
                    return Result(found + ([(oid + 100, "r")] if self.duplicate else []))
                if "SELECT a.attnum" in sql:
                    return Result([])
                return Result([])

        with self.assertRaisesRegex(
                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
            operator_runner._policy_structural_catalog(LookupConnection(duplicate=True))
        with self.assertRaisesRegex(
                DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
            operator_runner._policy_structural_catalog(LookupConnection())

    def test_pg17_policy_text_rendering_is_not_authority_but_structural_mutations_hold(self):
        fixture = self._catalog_fixture()
        for name in operator_runner._PG17_POLICY_TREE_SHA256:
            index = next(i for i, row in enumerate(fixture["policies"]) if row[0] == name)
            row = list(fixture["policies"][index])
            row[5] = "(entirely different rendered text)"
            fixture["policies"][index] = tuple(row)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)
        fixture["policy_structures"]["jous_customer_price_events_select"]["tree_sha256"] = "f" * 64
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_pg17_policy_pairs_reject_cross_substitution_and_with_check(self):
        fixture = self._catalog_fixture()
        rows = list(fixture["policies"])
        index = next(i for i, row in enumerate(rows)
                     if row[0] == "jous_customer_price_select")
        row = list(rows[index])
        row[0] = "renamed_customer_price_policy"
        rows[index] = tuple(row)
        fixture["policies"] = rows
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_IDENTITY_REJECTED"):
                _verify_exact_catalog_contract(None)

        fixture = self._catalog_fixture()
        events, price = fixture["policy_structures"]["jous_customer_price_events_select"], \
            fixture["policy_structures"]["jous_customer_price_select"]
        events["tree_sha256"], price["tree_sha256"] = price["tree_sha256"], events["tree_sha256"]
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

        fixture = self._catalog_fixture()
        fixture["policy_structures"]["jous_customer_price_events_select"]["dependency_contract_valid"] = False
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

        for name in operator_runner._PG17_POLICY_TREE_SHA256:
            with self.subTest(policy=name, field="WITH_CHECK"):
                fixture = self._catalog_fixture()
                rows = list(fixture["policies"])
                index = next(i for i, row in enumerate(rows) if row[0] == name)
                row = list(rows[index])
                row[6] = "true"
                rows[index] = tuple(row)
                fixture["policies"] = rows
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_pg17_policy_source_metadata_drift_holds_even_if_catalog_follows(self):
        fixture = self._catalog_fixture()
        name = "jous_customer_price_select"
        expected = list(fixture["source"]["policies"][name])
        expected[0] = "other_table"
        fixture["source"]["policies"][name] = tuple(expected)
        rows = list(fixture["policies"])
        index = next(i for i, row in enumerate(rows) if row[0] == name)
        row = list(rows[index])
        row[1] = "other_table"
        rows[index] = tuple(row)
        fixture["policies"] = rows
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_pg17_policy_metadata_remains_exact_before_using_acceptance(self):
        for field, replacement in (
                (1, "wrong_table"), (2, "RESTRICTIVE"), (3, "UPDATE"),
                (4, ["wrong_role"]), (4, ["jous_runtime", "other_role"]), (4, [])):
            with self.subTest(field=field, replacement=replacement):
                fixture = self._catalog_fixture()
                rows = list(fixture["policies"])
                index = next(i for i, row in enumerate(rows)
                             if row[0] == "jous_customer_price_select")
                row = list(rows[index])
                row[field] = replacement
                rows[index] = tuple(row)
                fixture["policies"] = rows
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_POLICY_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_constraint_query_returns_contype_as_text(self):
        class EmptyResult:
            @staticmethod
            def all():
                return []

        class RecordingConnection:
            def __init__(self):
                self.statements = []

            def execute(self, statement, _parameters):
                self.statements.append(str(statement))
                return EmptyResult()

        connection = RecordingConnection()
        with patch("run_development_migration._policy_structural_catalog", return_value={}):
            _catalog_contract(connection)
        constraint_query = next(
            statement for statement in connection.statements
            if "pg_catalog.pg_constraint" in statement
        )
        self.assertRegex(constraint_query, r"pc\.contype\s*::\s*text")

    def _pg17_catalog_fixture(self):
        fixture = self._catalog_fixture()
        pairs = operator_runner._PG17_CHECK_DEFINITION_PAIRS
        fixture["constraints"] = [
            (row[0], row[1], row[2], row[3], pairs[row[1]][1], row[5])
            if row[1] in pairs else row
            for row in fixture["constraints"]
        ]
        return fixture

    def test_pg17_partial_index_source_catalog_pairs_pass_verifier_boundary(self):
        fixture = self._catalog_fixture()
        pairs = operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS
        self.assertEqual(set(pairs), {
            "uq_customer_price_single_revocation",
            "uq_customer_price_single_supersession",
        })
        self.assertEqual(len(pairs), 2)
        for name, (source_predicate, catalog_predicate) in pairs.items():
            with self.subTest(index=name):
                self.assertEqual(fixture["source"]["indexes"][name][3], source_predicate)
                row = next(row for row in fixture["indexes"] if row[0] == name)
                self.assertEqual(row[4], catalog_predicate)
                # The FIX10 predicate comparison rejects these exact observed
                # PostgreSQL renderings; FIX11 accepts only the bound pair.
                self.assertNotEqual(
                    operator_runner._normalize_catalog_sql(row[4]), source_predicate)
                with patch("run_development_migration._catalog_contract", return_value=fixture), \
                     patch("run_development_migration._index_predicate_matches",
                           side_effect=lambda _name, catalog, expected:
                           operator_runner._normalize_catalog_sql(catalog) == expected):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_INDEX_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_pg17_partial_index_source_drift_holds(self):
        replacements = (
            ("REVOKED", "SUPERSEDED_FOR_NEW_SELECTION"),
            ("SUPERSEDED_FOR_NEW_SELECTION", "REVOKED"),
            ("event_kind", "other_column"),
            ("=", "<>"),
            ("event_kind='REVOKED'", "event_kind='REVOKED' AND true"),
            ("event_kind='SUPERSEDED_FOR_NEW_SELECTION'", "true"),
        )
        for name in operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS:
            for old, new in replacements:
                with self.subTest(index=name, mutation=(old, new)):
                    fixture = self._catalog_fixture()
                    table, columns, unique, predicate = fixture["source"]["indexes"][name]
                    if old not in predicate:
                        continue
                    fixture["source"]["indexes"][name] = (
                        table, columns, unique, predicate.replace(old, new, 1))
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_INDEX_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)

    def test_pg17_partial_index_catalog_drift_and_cross_index_substitution_hold(self):
        def variants(catalog):
            old_literal = "'REVOKED'" if "'REVOKED'" in catalog else "'SUPERSEDED_FOR_NEW_SELECTION'"
            return (
                catalog.replace(old_literal, "'OTHER'", 1),
                catalog.replace("event_kind", "other_column", 1),
                catalog.replace(" = ", " <> ", 1),
                catalog + " AND true",
                catalog + " OR true",
                catalog + " IS NULL",
                catalog.replace("::text", "::varchar", 1),
                "true",
                None,
            )
        for name in operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS:
            for mutated in variants(
                    operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS[name][1]):
                with self.subTest(index=name, mutation=mutated):
                    fixture = self._catalog_fixture()
                    rows = list(fixture["indexes"])
                    index = next(i for i, row in enumerate(rows) if row[0] == name)
                    row = list(rows[index])
                    row[4] = mutated
                    rows[index] = tuple(row)
                    fixture["indexes"] = rows
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_INDEX_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)

        fixture = self._catalog_fixture()
        rows = list(fixture["indexes"])
        revocation = next(i for i, row in enumerate(rows)
                          if row[0] == "uq_customer_price_single_revocation")
        supersession = next(i for i, row in enumerate(rows)
                            if row[0] == "uq_customer_price_single_supersession")
        left, right = list(rows[revocation]), list(rows[supersession])
        left[4], right[4] = right[4], left[4]
        rows[revocation], rows[supersession] = tuple(left), tuple(right)
        fixture["indexes"] = rows
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_INDEX_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_pg17_partial_index_identity_structure_and_readiness_still_hold(self):
        for field, value in ((1, "wrong_table"), (3, ["authority_version", "authority_id"]),
                             (2, False), (5, False), (6, False)):
            for name in operator_runner._PG17_PARTIAL_INDEX_PREDICATE_PAIRS:
                with self.subTest(index=name, field=field):
                    fixture = self._catalog_fixture()
                    rows = list(fixture["indexes"])
                    index = next(i for i, row in enumerate(rows) if row[0] == name)
                    row = list(rows[index])
                    row[field] = value
                    rows[index] = tuple(row)
                    fixture["indexes"] = rows
                    with patch("run_development_migration._catalog_contract", return_value=fixture):
                        with self.assertRaisesRegex(
                                DevelopmentMigrationHold, "0018_INDEX_DEFINITION_REJECTED"):
                            _verify_exact_catalog_contract(None)

    def test_all_nine_pg17_source_catalog_pairs_pass_verifier_boundary(self):
        fixture = self._pg17_catalog_fixture()
        source = fixture["source"]["constraints"]
        pairs = operator_runner._PG17_CHECK_DEFINITION_PAIRS
        self.assertEqual(len(pairs), 9)
        for name, (authorized_source, _catalog) in pairs.items():
            with self.subTest(constraint=name):
                self.assertEqual(source[name], authorized_source)
        actual = {row[1]: row[4] for row in fixture["constraints"]}
        # Frozen FIX9's generic definition comparison rejects the captured
        # PostgreSQL 17.11 forms; the candidate verifier accepts these exact
        # name/source/catalog triples.
        self.assertFalse(_definition_map_matches(actual, source))
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_pg17_check_contract_rejects_source_and_catalog_drift(self):
        cases = (
            ("ck_customer_commercial_price_approval", "APPROVED", "REVOKED", "APPROVED", "REVOKED"),
            ("ck_customer_commercial_price_authority", "JOUS_QUALIFIED", "OTHER_AUTHORITY", "JOUS_QUALIFIED", "OTHER_AUTHORITY"),
            ("ck_customer_commercial_price_event_kind", "SUPERSEDED_FOR_NEW_SELECTION", "OTHER_EVENT", "SUPERSEDED_FOR_NEW_SELECTION", "OTHER_EVENT"),
            ("ck_customer_commercial_price_event_shape", "replacement_authority_id IS NULL", "replacement_authority_id IS NOT NULL", "replacement_authority_id IS NULL", "replacement_authority_id IS NOT NULL"),
            ("ck_customer_commercial_price_event_shape", "replacement_authority_digest IS NOT NULL AND", "replacement_authority_digest IS NOT NULL OR", "replacement_authority_digest IS NOT NULL AND", "replacement_authority_digest IS NOT NULL OR"),
            ("ck_customer_commercial_price_evidence_type", "CUSTOMER_ACCOUNT_TERMS", "OTHER_EVIDENCE", "CUSTOMER_ACCOUNT_TERMS", "OTHER_EVIDENCE"),
            ("ck_customer_commercial_price_fee", "customer_request_fee_usd>=0", "customer_request_fee_usd>0", "customer_request_fee_usd >= 0::numeric", "customer_request_fee_usd > 0::numeric"),
            ("ck_customer_commercial_price_interval", "valid_until>effective_from", "valid_until<effective_from", "valid_until > effective_from", "valid_until < effective_from"),
            ("ck_customer_commercial_price_rates", "output_rate_per_million>=0", "output_rate_per_million>0", "output_rate_per_million >= 0::numeric", "output_rate_per_million > 0::numeric"),
            ("ck_route_decisions_customer_price_binding", "customer_effective_cost_usd IS NULL", "customer_effective_cost_usd IS NOT NULL", "customer_effective_cost_usd IS NULL", "customer_effective_cost_usd IS NOT NULL"),
        )
        for name, source_old, source_new, catalog_old, catalog_new in cases:
            with self.subTest(constraint=name, side="source"):
                fixture = self._pg17_catalog_fixture()
                original = fixture["source"]["constraints"][name]
                self.assertIn(source_old, original)
                fixture["source"]["constraints"][name] = original.replace(source_old, source_new, 1)
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)
            with self.subTest(constraint=name, side="catalog"):
                fixture = self._pg17_catalog_fixture()
                rows = list(fixture["constraints"])
                index = next(i for i, row in enumerate(rows) if row[1] == name)
                row = list(rows[index])
                self.assertIn(catalog_old, row[4])
                row[4] = row[4].replace(catalog_old, catalog_new, 1)
                rows[index] = tuple(row)
                fixture["constraints"] = rows
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_pg17_check_catalog_mutation_matrix_fails_closed(self):
        mutations = (
            ("ck_customer_commercial_price_authority", "'JOUS_QUALIFIED'::character varying", "'UNAUTHORIZED'::character varying"),
            ("ck_customer_commercial_price_event_kind", "'REVOKED'::character varying, 'SUPERSEDED_FOR_NEW_SELECTION'::character varying", "'REVOKED'::character varying"),
            ("ck_customer_commercial_price_event_kind", "'SUPERSEDED_FOR_NEW_SELECTION'::character varying]::text[]", "'SUPERSEDED_FOR_NEW_SELECTION'::character varying, 'EXTRA_EVENT'::character varying]::text[]"),
            ("ck_customer_commercial_price_evidence_type", "'CUSTOMER_ACCOUNT_TERMS'::character varying", "'OTHER_EVIDENCE'::character varying"),
            ("ck_customer_commercial_price_fee", "customer_request_fee_usd >= 0::numeric", "customer_request_fee_usd > 0::numeric"),
            ("ck_customer_commercial_price_approval", "approved_at <= effective_from", "approved_at < effective_from"),
            ("ck_customer_commercial_price_event_shape", "replacement_authority_version > authority_version", "replacement_authority_version < authority_version"),
            ("ck_customer_commercial_price_interval", "isfinite(effective_from)", "jous_security.isfinite(effective_from)"),
            ("ck_customer_commercial_price_rates", "output_rate_per_million >= 0::numeric", "output_rate_per_million > 0::numeric"),
            ("ck_route_decisions_customer_price_binding", "customer_price_authority_version > 0", "customer_price_authority_version >= 0"),
            ("ck_customer_commercial_price_event_shape", "AND replacement_authority_digest IS NOT NULL", "OR replacement_authority_digest IS NOT NULL"),
            ("ck_customer_commercial_price_event_shape", "effective_boundary IS NOT NULL", "effective_boundary IS NULL"),
            ("ck_customer_commercial_price_interval", "valid_until > effective_from", "valid_until < effective_from"),
            ("ck_customer_commercial_price_authority", "'CUSTOMER_AUTHORIZED'::text", "'OTHER_AUTHORITY'::text"),
            ("ck_customer_commercial_price_event_kind", "'REVOKED'::character varying", "'OTHER_EVENT'::character varying"),
            ("ck_route_decisions_customer_price_binding", "customer_effective_cost_usd IS NULL OR", "customer_effective_cost_usd IS NOT NULL OR"),
        )
        for name, old, new in mutations:
            with self.subTest(constraint=name, mutation=old):
                fixture = self._pg17_catalog_fixture()
                rows = list(fixture["constraints"])
                index = next(i for i, row in enumerate(rows) if row[1] == name)
                row = list(rows[index])
                self.assertIn(old, row[4])
                row[4] = row[4].replace(old, new, 1)
                rows[index] = tuple(row)
                fixture["constraints"] = rows
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_pg17_check_catalog_variant_cannot_cross_constraint_identity(self):
        fixture = self._pg17_catalog_fixture()
        rows = list(fixture["constraints"])
        first = next(i for i, row in enumerate(rows) if row[1] == "ck_customer_commercial_price_event_kind")
        second = next(i for i, row in enumerate(rows) if row[1] == "ck_customer_commercial_price_authority")
        changed = list(rows[second])
        changed[4] = rows[first][4]
        rows[second] = tuple(changed)
        fixture["constraints"] = rows
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_CONSTRAINT_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_four_unaffected_checks_and_noncheck_definitions_keep_fix9_path(self):
        fixture = self._catalog_fixture()
        source = fixture["source"]["constraints"]
        authorized = set(operator_runner._PG17_CHECK_DEFINITION_PAIRS)
        check_names = {name for name, definition in source.items()
                       if definition.lstrip().upper().startswith("CHECK")}
        self.assertEqual(len(check_names - authorized), 4)
        self.assertTrue(_definition_map_matches(
            {name: source[name] for name in check_names - authorized},
            {name: source[name] for name in check_names - authorized}))
        counts = {code: sum(row[3] == code for row in fixture["constraints"])
                  for code in ("f", "p", "u")}
        self.assertEqual(counts, {"f": 5, "p": 2, "u": 2})
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_fk_pk_and_unique_definition_mutations_still_hold(self):
        for code, suffix in (("f", " ON DELETE CASCADE"),
                             ("p", " DEFERRABLE"),
                             ("u", " DEFERRABLE")):
            with self.subTest(constraint_type=code):
                fixture = self._catalog_fixture()
                rows = list(fixture["constraints"])
                index = next(i for i, row in enumerate(rows) if row[3] == code)
                row = list(rows[index])
                row[4] += suffix
                rows[index] = tuple(row)
                fixture["constraints"] = rows
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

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

    def test_all_constraint_types_accept_canonical_text_codes(self):
        fixture = self._catalog_fixture()
        types = {row[3] for row in fixture["constraints"]}
        self.assertEqual(types, {"c", "f", "p", "u"})
        self.assertEqual(len(fixture["constraints"]), 22)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_constraint_type_boundary_rejects_noncanonical_and_wrong_values(self):
        fixture = self._catalog_fixture()
        check_index = next(i for i, row in enumerate(fixture["constraints"]) if row[3] == "c")
        for invalid in (b"x", "x", "check", None, "f", object()):
            with self.subTest(value=repr(invalid)):
                altered = dict(fixture)
                altered["constraints"] = list(fixture["constraints"])
                row = list(altered["constraints"][check_index])
                row[3] = invalid
                altered["constraints"][check_index] = tuple(row)
                with patch("run_development_migration._catalog_contract", return_value=altered):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_IDENTITY_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_unexpected_constraint_identity_is_rejected(self):
        fixture = self._catalog_fixture()
        altered = dict(fixture)
        altered["constraints"] = list(fixture["constraints"])
        row = list(altered["constraints"][0])
        row[1] = "unexpected_constraint"
        altered["constraints"][0] = tuple(row)
        with patch("run_development_migration._catalog_contract", return_value=altered):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_CONSTRAINT_IDENTITY_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_wrong_constraint_table_and_unvalidated_constraint_are_rejected(self):
        for field, replacement in ((2, "wrong_table"), (5, False)):
            with self.subTest(field=field):
                fixture = self._catalog_fixture()
                row = list(fixture["constraints"][0])
                row[field] = replacement
                fixture["constraints"][0] = tuple(row)
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_CONSTRAINT_IDENTITY_REJECTED"):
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
        for field, replacement in ((9, 2), (9, 23)):
            with self.subTest(field=field, replacement=replacement):
                altered = {key: list(rows) if isinstance(rows, list) else rows
                           for key, rows in fixture.items()}
                row = list(altered["triggers"][0])
                row[field] = replacement
                altered["triggers"][0] = tuple(row)
                with patch("run_development_migration._catalog_contract", return_value=altered):
                    with self.assertRaisesRegex(
                            DevelopmentMigrationHold, "0018_TRIGGER_DEFINITION_REJECTED"):
                        _verify_exact_catalog_contract(None)

    def test_trigger_deparse_variants_do_not_authorize_or_reject_structure(self):
        fixture = self._catalog_fixture()
        for index, row in enumerate(fixture["triggers"]):
            changed = list(row)
            if row[0] in {"customer_commercial_price_events_immutable",
                          "customer_commercial_price_versions_immutable"}:
                timing_events = "BEFORE DELETE OR UPDATE"
            elif row[0] == "route_decision_customer_price_guard":
                timing_events = ("BEFORE INSERT OR UPDATE OF " +
                                 ", ".join(row[16]))
            else:
                timing_events = "BEFORE INSERT"
            changed[17] = (
                "CREATE TRIGGER " + row[0] + " " + timing_events + " ON public." + row[2]
                + " FOR EACH ROW EXECUTE FUNCTION public." + row[6] + "()")
            fixture["triggers"][index] = tuple(changed)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            _verify_exact_catalog_contract(None)

    def test_trigger_structural_security_mutations_reject_at_verifier_boundary(self):
        mutations = (
            (1, "evil"),             # wrong trigger schema
            (2, "wrong_table"),      # wrong owning table
            (3, "p"),                # wrong relation kind
            (4, True),               # internal trigger
            (5, "evil"),             # wrong function schema
            (6, "wrong_function"),   # wrong function identity
            (7, "integer"),          # unexpected function signature
            (8, "text"),             # wrong return type
            (9, 23),                 # timing/event/orientation mutation
            (10, "D"),               # disabled
            (11, 1),                 # unexpected trigger arguments
            (12, False),             # non-NULL WHEN
            (13, False),             # constraint trigger
            (14, True),              # deferrable
            (15, True),              # initially deferred
            (16, ("wrong_column",)),
        )
        for field, replacement in mutations:
            fixture = self._catalog_fixture()
            row = list(fixture["triggers"][0])
            row[field] = replacement
            fixture["triggers"][0] = tuple(row)
            expected_code = ("0018_TRIGGER_IDENTITY_REJECTED" if field in {1, 2, 3, 4, 5, 6, 7, 8}
                             else "0018_TRIGGER_DEFINITION_REJECTED")
            with self.subTest(field=field, replacement=replacement):
                with patch("run_development_migration._catalog_contract", return_value=fixture):
                    with self.assertRaisesRegex(DevelopmentMigrationHold, expected_code):
                        _verify_exact_catalog_contract(None)

    def test_trigger_exact_update_column_set_is_required(self):
        fixture = self._catalog_fixture()
        index = next(i for i, row in enumerate(fixture["triggers"])
                     if row[0] == "route_decision_customer_price_guard")
        row = list(fixture["triggers"][index])
        row[16] = tuple(row[16][:-1])
        fixture["triggers"][index] = tuple(row)
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_TRIGGER_DEFINITION_REJECTED"):
                _verify_exact_catalog_contract(None)

    def test_duplicate_or_missing_trigger_identity_is_rejected(self):
        fixture = self._catalog_fixture()
        duplicate = list(fixture["triggers"][0])
        duplicate[1] = "evil"
        fixture["triggers"].append(tuple(duplicate))
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_TRIGGER_IDENTITY_REJECTED"):
                _verify_exact_catalog_contract(None)
        fixture = self._catalog_fixture()
        fixture["triggers"] = fixture["triggers"][1:]
        with patch("run_development_migration._catalog_contract", return_value=fixture):
            with self.assertRaisesRegex(
                    DevelopmentMigrationHold, "0018_TRIGGER_IDENTITY_REJECTED"):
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
