"""Offline tests for environment-bound managed database targets."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from pydantic import SecretStr, ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api import economic_processor_transport, migration_transport, runtime_transport
from jous_api.config import ConfigurationError, Settings, load_migration_settings, load_settings
from jous_api.database_target import (
    DatabaseTargetContract, DEVELOPMENT_TARGET_IDENTITY,
    PRODUCTION_TARGET, TargetContractRejected, approved_identity,
    approved_target, production_contract_json, registered_target_identities,
)
from jous_api.step7_execution_authority import (
    PRODUCTION_AUTHORITY, Step7AuthorityRejected, resolve_step7_authority,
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
DEVELOPMENT_IDENTITY_JSON = json.dumps(
    DEVELOPMENT_TARGET_IDENTITY.__dict__, sort_keys=True, separators=(",", ":"))
PROD_RUNTIME = (f"postgresql://jous_runtime.{PRODUCTION_TARGET.project_ref}:pw@"
                f"{PRODUCTION_TARGET.host}:5432/postgres")
DEV_RUNTIME = (f"postgresql://jous_runtime.{DEV.project_ref}:pw@"
               f"{DEV.host}:5432/postgres")
DEV_ADMIN = (f"postgresql://postgres.{DEV.project_ref}:pw@"
             f"{DEV.host}:5432/postgres")
DEV_PROCESSOR = (f"postgresql://jous_economic_processor.{DEV.project_ref}:pw@"
                 f"{DEV.host}:5432/postgres")


class ApprovedTargetTests(unittest.TestCase):
    def test_production_target_is_retired_but_historical_contract_is_preserved(self):
        with self.assertRaisesRegex(TargetContractRejected,
                                    "NO_APPROVED_PRODUCTION_DATABASE_TARGET"):
            approved_target("production")
        with self.assertRaisesRegex(TargetContractRejected,
                                    "NO_APPROVED_PRODUCTION_DATABASE_TARGET"):
            approved_target("production", production_contract_json())
        runtime_transport.validate_target(PROD_RUNTIME, PRODUCTION_TARGET)
        self.assertEqual(PRODUCTION_AUTHORITY.environment, "production")

    def test_closed_development_identity_is_registered_without_operational_authority(self):
        self.assertEqual(approved_identity("development"), DEVELOPMENT_TARGET_IDENTITY)
        self.assertEqual(approved_identity("development", DEVELOPMENT_IDENTITY_JSON),
                         DEVELOPMENT_TARGET_IDENTITY)
        with self.assertRaisesRegex(TargetContractRejected,
                                    "DEVELOPMENT_OPERATIONAL_TARGET_UNAVAILABLE"):
            approved_target("development", DEVELOPMENT_IDENTITY_JSON)
        runtime_transport.validate_target(DEV_RUNTIME, DEV)
        migration_transport.validate_target(DEV_ADMIN, DEV)
        with self.assertRaises(economic_processor_transport.TransportRejected):
            economic_processor_transport.validate_target(
                DEV_PROCESSOR, environment="development", target_contract=DEV_JSON)

    def test_development_identity_is_closed_and_cannot_be_overridden(self):
        self.assertEqual(set(registered_target_identities()), {"development"})
        self.assertNotIn("production", registered_target_identities())
        with self.assertRaises(TypeError):
            registered_target_identities()["production"] = PRODUCTION_TARGET
        altered = dict(DEVELOPMENT_TARGET_IDENTITY.__dict__)
        altered["host"] = "attacker.pooler.supabase.com"
        with self.assertRaisesRegex(TargetContractRejected,
                                    "DEVELOPMENT_TARGET_IDENTITY_MISMATCH"):
            approved_identity("development", json.dumps(altered))
        with self.assertRaises(TargetContractRejected):
            approved_identity("development", DEV_JSON)

    def test_registered_project_identity_is_not_simultaneously_active(self):
        values = list(registered_target_identities().values())
        self.assertEqual(len({value.project_ref for value in values}), len(values))
        self.assertEqual(values, [DEVELOPMENT_TARGET_IDENTITY])
        self.assertEqual(DEVELOPMENT_TARGET_IDENTITY.project_ref,
                         PRODUCTION_TARGET.project_ref)

    def test_all_transports_select_the_same_explicit_development_contract(self):
        settings = Settings.model_construct(environment="development", database_url=DEV_RUNTIME,
            database_target_contract=DEV_JSON, database_ca_file="synthetic-ca")
        migration_settings = Settings.model_construct(environment="development",
            database_url=DEV_ADMIN, database_target_contract=DEV_JSON,
            database_ca_file="synthetic-ca")
        processor_settings = Settings.model_construct(environment="development",
            economic_processor_database_url=SecretStr(DEV_PROCESSOR),
            database_target_contract=DEV_JSON, database_ca_file="synthetic-ca")
        for call, error in (
            (lambda: runtime_transport.connection_arguments(settings), runtime_transport.TransportRejected),
            (lambda: migration_transport.connection_arguments(migration_settings), migration_transport.TransportRejected),
            (lambda: economic_processor_transport.connection_arguments(processor_settings), economic_processor_transport.TransportRejected),
        ):
            with self.subTest(error=error), self.assertRaises(error):
                call()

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

    def test_development_identity_registration_does_not_register_step7_authority(self):
        from dataclasses import replace
        from jous_api.development_bootstrap import (
            BootstrapPurpose, BootstrapRejected, resolve_bootstrap_authority,
        )
        dev_contract = replace(PRODUCTION_TARGET, environment="development",
                               step7_manifest_sha256="3" * 64)
        with self.assertRaisesRegex(Step7AuthorityRejected,
                                    "NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY"):
            resolve_step7_authority(dev_contract)
        with self.assertRaisesRegex(TargetContractRejected,
                                    "DEVELOPMENT_OPERATIONAL_TARGET_UNAVAILABLE"):
            approved_target("development", DEVELOPMENT_IDENTITY_JSON)
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_authority("development", DEVELOPMENT_IDENTITY_JSON,
                                        BootstrapPurpose.ROLE_BOOTSTRAP)

    def test_development_contract_can_represent_reclassified_project_but_is_not_approved(self):
        from dataclasses import replace
        reclassified = replace(PRODUCTION_TARGET, environment="development",
            step7_manifest_sha256="3" * 64)
        self.assertEqual(reclassified.validate().project_ref, DEVELOPMENT_TARGET_IDENTITY.project_ref)
        with self.assertRaises(TargetContractRejected):
            approved_identity("development", json.dumps(reclassified.__dict__))

    def test_historical_production_authority_artifact_hashes_are_unchanged(self):
        import hashlib
        references = (
            PRODUCTION_AUTHORITY.public_manifest,
            PRODUCTION_AUTHORITY.catalog_authority,
            PRODUCTION_AUTHORITY.catalog_observations,
            PRODUCTION_AUTHORITY.policy_contract,
            PRODUCTION_AUTHORITY.operator_amendment,
            PRODUCTION_AUTHORITY.realtime_evidence,
            PRODUCTION_AUTHORITY.realtime_validator,
        )
        for reference in references:
            with self.subTest(path=reference.path):
                self.assertEqual(hashlib.sha256((ROOT / reference.path).read_bytes()).hexdigest(),
                                 reference.digest)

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
            settings = Settings.model_construct(environment="development",
                database_url=SecretStr(DEV_RUNTIME), database_target_contract=DEV_JSON,
                database_ca_file="synthetic-ca")
            with self.assertRaises(runtime_transport.TransportRejected):
                runtime_transport.connection_arguments(settings)
        with self.assertRaises(TargetContractRejected):
            DatabaseTargetContract.from_json(DEV_JSON.replace("1" * 64, "bad"))

    def test_runtime_and_migration_server_role_validation_is_unchanged(self):
        source = (ROOT / "services/api/src/jous_api/database.py").read_text(encoding="utf-8")
        self.assertIn("current_user=r.rolname AND session_user=r.rolname", source)
        self.assertIn("r.rolname='jous_runtime'", source)
        migration_source = (ROOT / "services/api/migrations/versions/0009_economic_ledger_core.py").read_text(encoding="utf-8")
        self.assertIn("current_user <> 'postgres'", migration_source)


if __name__ == "__main__":
    unittest.main()
