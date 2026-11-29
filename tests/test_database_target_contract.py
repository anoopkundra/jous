"""Offline tests for environment-bound managed database targets."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api import economic_processor_transport, migration_transport, runtime_transport
from jous_api.config import ConfigurationError, Settings, load_migration_settings, load_settings
from jous_api.database_target import (
    DatabaseTargetContract, PRODUCTION_TARGET, TargetContractRejected,
    approved_target, production_contract_json,
)


DEV = DatabaseTargetContract(
    environment="development", project_ref="devprojectref1234567",
    host="db-devprojectref1234567.pooler.supabase.com", port=5432,
    database="postgres", transport_mode="supabase_session_pooler",
    runtime_role="jous_runtime", migration_role="postgres",
    economic_processor_role="jous_economic_processor",
    ca_sha256="1" * 64, step7_manifest_sha256="2" * 64,
).validate()
import json
DEV_JSON = json.dumps(DEV.__dict__, sort_keys=True, separators=(",", ":"))
PROD_RUNTIME = (f"postgresql://jous_runtime.{PRODUCTION_TARGET.project_ref}:pw@"
                f"{PRODUCTION_TARGET.host}:5432/postgres")
DEV_RUNTIME = (f"postgresql://jous_runtime.{DEV.project_ref}:pw@"
               f"{DEV.host}:5432/postgres")
DEV_ADMIN = (f"postgresql://postgres.{DEV.project_ref}:pw@"
             f"{DEV.host}:5432/postgres")
DEV_PROCESSOR = (f"postgresql://jous_economic_processor.{DEV.project_ref}:pw@"
                 f"{DEV.host}:5432/postgres")


class ApprovedTargetTests(unittest.TestCase):
    def test_production_contract_is_exact_and_unchanged(self):
        self.assertEqual(approved_target("production"), PRODUCTION_TARGET)
        self.assertEqual(approved_target("production", production_contract_json()), PRODUCTION_TARGET)
        runtime_transport.validate_target(PROD_RUNTIME, PRODUCTION_TARGET)

    def test_synthetic_development_contract_is_explicit_and_accepted(self):
        self.assertEqual(approved_target("development", DEV_JSON), DEV)
        runtime_transport.validate_target(DEV_RUNTIME, DEV)
        migration_transport.validate_target(DEV_ADMIN, DEV)
        economic_processor_transport.validate_target(
            DEV_PROCESSOR, environment="development", target_contract=DEV_JSON)

    def test_all_transports_select_the_same_explicit_development_contract(self):
        settings = Settings(environment="development", database_url=DEV_RUNTIME,
                            database_target_contract=DEV_JSON, database_ca_file="synthetic-ca")
        with patch.object(Path, "read_text", return_value="synthetic-pem"), \
             patch.object(runtime_transport, "pinned_context", return_value=object()) as pin:
            runtime_transport.connection_arguments(settings)
            pin.assert_called_with("synthetic-pem", DEV)
        migration_settings = Settings(environment="development", database_url=DEV_ADMIN,
                                       database_target_contract=DEV_JSON,
                                       database_ca_file="synthetic-ca")
        with patch.object(Path, "read_text", return_value="synthetic-pem"), \
             patch.object(runtime_transport, "pinned_context", return_value=object()) as pin:
            migration_transport.connection_arguments(migration_settings)
            pin.assert_called_with("synthetic-pem", DEV)
        processor_settings = Settings(environment="development",
            economic_processor_database_url=DEV_PROCESSOR,
            database_target_contract=DEV_JSON, database_ca_file="synthetic-ca")
        with patch.object(Path, "read_text", return_value="synthetic-pem"), \
             patch.object(runtime_transport, "pinned_context", return_value=object()) as pin:
            economic_processor_transport.connection_arguments(processor_settings)
            pin.assert_called_with("synthetic-pem", DEV)

    def test_environment_cross_binding_fails(self):
        with self.assertRaises(TargetContractRejected):
            approved_target("development", production_contract_json())
        with self.assertRaises(TargetContractRejected):
            approved_target("production", DEV_JSON)

    def test_missing_unknown_or_ambiguous_contract_fails(self):
        for environment, configured in ((None, DEV_JSON), ("test", DEV_JSON),
                                        ("development", None), ("development", "{}")):
            with self.subTest(environment=environment), self.assertRaises(TargetContractRejected):
                approved_target(environment, configured)
        with self.assertRaises(ValidationError):
            Settings(environment="development", database_url=DEV_RUNTIME)
        with self.assertRaisesRegex(ConfigurationError, "requires JOUS_ENVIRONMENT"):
            load_settings({"JOUS_DATABASE_URL": DEV_RUNTIME,
                           "JOUS_DATABASE_TARGET_CONTRACT": DEV_JSON})

    def test_development_contract_cannot_alias_production(self):
        from dataclasses import replace
        prod_as_dev = replace(PRODUCTION_TARGET, environment="development")
        with self.assertRaises(TargetContractRejected):
            approved_target("development", json.dumps(prod_as_dev.__dict__))

    def test_dev_may_share_verified_regional_host_or_ca_but_not_project_or_manifest(self):
        from dataclasses import replace
        explicitly_verified = replace(DEV, host=PRODUCTION_TARGET.host,
                                      ca_sha256=PRODUCTION_TARGET.ca_sha256)
        self.assertEqual(approved_target("development", json.dumps(
            explicitly_verified.__dict__)), explicitly_verified)

    def test_wrong_host_project_port_database_and_roles_fail(self):
        cases = (
            DEV_RUNTIME.replace(DEV.project_ref, "wrongprojectref1234567"),
            DEV_RUNTIME.replace(DEV.host, "evil.pooler.supabase.com"),
            DEV_RUNTIME.replace(":5432/", ":6543/"),
            DEV_RUNTIME.replace("/postgres", "/wrong"),
            DEV_RUNTIME.replace("jous_runtime.", "runtime."),
        )
        for value in cases:
            with self.subTest(target=value.split("@")[0]), self.assertRaises(runtime_transport.TransportRejected):
                runtime_transport.validate_target(value, DEV)
        with self.assertRaises(migration_transport.TransportRejected):
            migration_transport.validate_target(DEV_RUNTIME, DEV)
        with self.assertRaises(economic_processor_transport.TransportRejected):
            economic_processor_transport.validate_target(
                DEV_RUNTIME, environment="development", target_contract=DEV_JSON)

    def test_query_and_fragment_are_rejected(self):
        for value in (DEV_RUNTIME + "?sslmode=disable", DEV_RUNTIME + "#fragment"):
            with self.assertRaises(runtime_transport.TransportRejected):
                runtime_transport.validate_target(value, DEV)
        for value in (DEV_ADMIN + "?sslmode=prefer", DEV_ADMIN + "#fragment"):
            with self.assertRaises(migration_transport.TransportRejected):
                migration_transport.validate_target(value, DEV)

    def test_ca_and_tls_context_remain_pinned_and_hostname_verifying(self):
        with patch.object(runtime_transport, "Path") as path, \
             patch.object(runtime_transport, "pinned_context", side_effect=runtime_transport.TransportRejected("RUNTIME_TRANSPORT_REJECTED")):
            settings = Settings(environment="development", database_url=DEV_RUNTIME,
                                database_target_contract=DEV_JSON, database_ca_file="synthetic-ca")
            with self.assertRaises(runtime_transport.TransportRejected):
                runtime_transport.connection_arguments(settings)
        with self.assertRaises(TargetContractRejected):
            DatabaseTargetContract.from_json(DEV_JSON.replace("1" * 64, "bad"))

    def test_step7_target_gate_uses_contract_and_rejects_wrong_manifest(self):
        import importlib.util
        runner_path = ROOT / "services/api/infrastructure/apply_step7_atomic.py"
        spec = importlib.util.spec_from_file_location("target_contract_step7", runner_path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        runner.load_dependencies()
        with patch.object(runner, "approved_ca", return_value=object()), \
             patch.object(runner.Path, "read_text", return_value="synthetic-pem"):
            runner.connection_gate(DEV_ADMIN, "unused", DEV, DEV.step7_manifest_sha256)
            with self.assertRaisesRegex(runner.Stop, "TARGET_MANIFEST_IDENTITY"):
                runner.connection_gate(DEV_ADMIN, "unused", DEV, "3" * 64)
            with self.assertRaisesRegex(runner.Stop, "TARGET_REJECTED"):
                runner.connection_gate(DEV_RUNTIME, "unused", DEV, DEV.step7_manifest_sha256)

    def test_runtime_and_migration_server_role_validation_is_unchanged(self):
        source = (ROOT / "services/api/src/jous_api/database.py").read_text(encoding="utf-8")
        self.assertIn("current_user=r.rolname AND session_user=r.rolname", source)
        self.assertIn("r.rolname='jous_runtime'", source)
        migration_source = (ROOT / "services/api/migrations/versions/0009_economic_ledger_core.py").read_text(encoding="utf-8")
        self.assertIn("current_user <> 'postgres'", migration_source)


if __name__ == "__main__":
    unittest.main()
