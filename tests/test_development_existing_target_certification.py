"""Offline contract tests for read-only certification of the existing Dev DB."""
from dataclasses import FrozenInstanceError, replace
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api import economic_processor_transport, migration_transport, runtime_transport
from jous_api.config import MigrationSettings, Settings
from jous_api.database_target import (
    DEVELOPMENT_TARGET_IDENTITY,
    PRODUCTION_TARGET,
    TargetContractRejected,
    approved_target,
)
from jous_api.development_bootstrap import (
    BootstrapPurpose,
    BootstrapRejected,
    authorize_migration,
    resolve_bootstrap_authority,
)
from jous_api.development_existing_target_certification import (
    EXPECTED_ALEMBIC_CHECKPOINT,
    EXPECTED_POSTGRES_VERSION,
    EXPECTED_SERVER_VERSION_NUM,
    DevelopmentExistingTargetCertificationAuthority,
    ExistingTargetCertificationPurpose as Purpose,
    ExistingTargetCertificationRejected,
    authorize_observation,
    registered_existing_target_certification_authorities,
    resolve_development_existing_target_certification_authority,
    verify_observed_alembic_checkpoint,
    verify_observed_ca_fingerprint,
    verify_observed_postgres_version,
    verify_observed_target_identity,
)
from jous_api.step7_execution_authority import (
    Step7AuthorityRejected,
    resolve_step7_authority,
)


IDENTITY_JSON = json.dumps(DEVELOPMENT_TARGET_IDENTITY.__dict__, sort_keys=True,
                           separators=(",", ":"))


class ExistingTargetCertificationAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.authority = resolve_development_existing_target_certification_authority(
            "development")

    def test_exact_registered_development_identity_resolves_authority(self):
        self.assertIs(self.authority,
            resolve_development_existing_target_certification_authority(
                "development", IDENTITY_JSON))
        self.assertEqual(self.authority.target_identity, DEVELOPMENT_TARGET_IDENTITY)
        self.assertEqual(len(self.authority.target_identity_sha256), 64)
        self.assertEqual(self.authority.ca_sha256,
                         DEVELOPMENT_TARGET_IDENTITY.ca_sha256)
        self.assertEqual(self.authority.postgres_version, "17.11")
        self.assertEqual(self.authority.server_version_num, 170011)
        self.assertEqual(self.authority.alembic_checkpoint,
                         "0009_economic_ledger_core")

    def test_production_and_unknown_environment_are_rejected(self):
        for environment in ("production", "test", None, "Development"):
            with self.subTest(environment=environment), self.assertRaises(
                    ExistingTargetCertificationRejected):
                resolve_development_existing_target_certification_authority(
                    environment, IDENTITY_JSON)

    def test_arbitrary_identity_contract_and_url_cannot_create_authority(self):
        altered = dict(DEVELOPMENT_TARGET_IDENTITY.__dict__)
        altered["project_ref"] = "otherprojectref12345"
        candidates = (
            json.dumps(altered),
            json.dumps({**DEVELOPMENT_TARGET_IDENTITY.__dict__,
                        "step7_manifest_sha256": "a" * 64}),
            "postgresql://postgres:placeholder@aws-0-ca-central-1.pooler.supabase.com:5432/postgres",
        )
        for candidate in candidates:
            with self.subTest(candidate_type=type(candidate).__name__), self.assertRaises(
                    ExistingTargetCertificationRejected):
                resolve_development_existing_target_certification_authority(
                    "development", candidate)

    def test_target_identity_digest_and_fields_are_exact(self):
        self.assertTrue(verify_observed_target_identity(
            self.authority, DEVELOPMENT_TARGET_IDENTITY))
        altered = replace(DEVELOPMENT_TARGET_IDENTITY,
                          host="other.pooler.supabase.com")
        with self.assertRaisesRegex(ExistingTargetCertificationRejected,
                                    "DEVELOPMENT_TARGET_IDENTITY_MISMATCH"):
            verify_observed_target_identity(self.authority, altered)
        with self.assertRaises(ExistingTargetCertificationRejected):
            verify_observed_target_identity(self.authority, PRODUCTION_TARGET)

    def test_ca_and_postgres_version_are_bound_to_reviewed_development_values(self):
        self.assertTrue(verify_observed_ca_fingerprint(
            self.authority, DEVELOPMENT_TARGET_IDENTITY.ca_sha256))
        with self.assertRaisesRegex(ExistingTargetCertificationRejected,
                                    "DEVELOPMENT_CA_MISMATCH"):
            verify_observed_ca_fingerprint(self.authority, "0" * 64)
        self.assertTrue(verify_observed_postgres_version(self.authority,
            version=EXPECTED_POSTGRES_VERSION,
            server_version_num=EXPECTED_SERVER_VERSION_NUM))
        for version, number in (("17.10", 170010), ("17.11", 170010),
                                ("18.0", 180000)):
            with self.subTest(version=version, number=number), self.assertRaises(
                    ExistingTargetCertificationRejected):
                verify_observed_postgres_version(self.authority,
                    version=version, server_version_num=number)

    def test_checkpoint_is_exactly_0009(self):
        self.assertEqual(EXPECTED_ALEMBIC_CHECKPOINT, "0009_economic_ledger_core")
        self.assertTrue(verify_observed_alembic_checkpoint(
            self.authority, "0009_economic_ledger_core"))
        for revision in ("0008_security_baseline", "0010_next", "0017_processor_cached_input_acl",
                         "head", "0009_economic_ledger_core ", None):
            with self.subTest(revision=revision), self.assertRaisesRegex(
                    ExistingTargetCertificationRejected,
                    "DEVELOPMENT_ALEMBIC_CHECKPOINT_MISMATCH"):
                verify_observed_alembic_checkpoint(self.authority, revision)

    def test_only_closed_observation_purposes_are_accepted(self):
        for purpose in Purpose:
            kwargs = ({"observed_checkpoint": EXPECTED_ALEMBIC_CHECKPOINT}
                      if purpose in (Purpose.READ_ONLY_SECURITY_OBSERVE,
                                     Purpose.READ_ONLY_CATALOG_OBSERVE) else {})
            self.assertEqual(authorize_observation(self.authority, purpose, **kwargs), purpose)
        for purpose in (Purpose.READ_ONLY_SECURITY_OBSERVE,
                        Purpose.READ_ONLY_CATALOG_OBSERVE):
            for revision in (None, "0008_identity_project", "0010_next",
                             "0017_processor_cached_input_acl"):
                with self.subTest(purpose=purpose, revision=revision), self.assertRaisesRegex(
                        ExistingTargetCertificationRejected,
                        "DEVELOPMENT_ALEMBIC_CHECKPOINT_MISMATCH"):
                    authorize_observation(self.authority, purpose,
                                          observed_checkpoint=revision)
        forbidden = (
            "DATABASE_WRITE", "DDL", "ALEMBIC_UPGRADE", "ALEMBIC_DOWNGRADE",
            "STEP7_EXECUTE", "ROLE_BOOTSTRAP", "ROLE_GRANT", "RUNTIME_CONNECT",
            "ECONOMIC_PROCESSOR_CONNECT", "PROVIDER_CONNECT", "CREDENTIAL_RESOLVE",
            "AUTH_MUTATION", "arbitrary",
        )
        for purpose in forbidden:
            with self.subTest(purpose=purpose), self.assertRaisesRegex(
                    ExistingTargetCertificationRejected,
                    "DEVELOPMENT_CERTIFICATION_PURPOSE_REJECTED"):
                authorize_observation(self.authority, purpose)

    def test_authority_and_registration_are_immutable_and_sealed(self):
        registry = registered_existing_target_certification_authorities()
        self.assertEqual(tuple(registry), ("development",))
        with self.assertRaises(TypeError):
            registry["production"] = self.authority
        with self.assertRaises(FrozenInstanceError):
            self.authority.alembic_checkpoint = "head"
        with self.assertRaises(ExistingTargetCertificationRejected):
            DevelopmentExistingTargetCertificationAuthority(
                DEVELOPMENT_TARGET_IDENTITY, "0" * 64,
                DEVELOPMENT_TARGET_IDENTITY.ca_sha256, "17.11", 170011,
                "0009_economic_ledger_core", frozenset(Purpose))
        with self.assertRaises(ExistingTargetCertificationRejected):
            authorize_observation(object(), Purpose.TARGET_IDENTITY_VERIFY)

    def test_certification_authority_cannot_enable_operations_or_other_authorities(self):
        with self.assertRaisesRegex(TargetContractRejected,
                                    "DEVELOPMENT_OPERATIONAL_TARGET_UNAVAILABLE"):
            approved_target("development", IDENTITY_JSON)
        dev_contract = replace(PRODUCTION_TARGET, environment="development",
                               step7_manifest_sha256="a" * 64)
        with self.assertRaisesRegex(Step7AuthorityRejected,
                                    "NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY"):
            resolve_step7_authority(dev_contract)
        bootstrap = resolve_bootstrap_authority
        with self.assertRaises(BootstrapRejected):
            bootstrap("development", IDENTITY_JSON, BootstrapPurpose.ROLE_BOOTSTRAP)
        with self.assertRaises(BootstrapRejected):
            authorize_migration(self.authority, command="upgrade",
                revision="0001_identity_project", current_revision=None)

    def test_runtime_migration_and_processor_transports_remain_unavailable(self):
        host = DEVELOPMENT_TARGET_IDENTITY.host
        project = DEVELOPMENT_TARGET_IDENTITY.project_ref
        runtime_settings = Settings.model_construct(
            environment="development",
            database_url=SecretStr(
                f"postgresql://jous_runtime.{project}:placeholder@{host}:5432/postgres"),
            database_target_contract=IDENTITY_JSON,
            database_ca_file="unused-ca-path")
        migration_settings = MigrationSettings.model_construct(
            environment="development",
            database_url=SecretStr(
                f"postgresql://postgres.{project}:placeholder@{host}:5432/postgres"),
            database_target_contract=IDENTITY_JSON,
            database_ca_file="unused-ca-path", migration_purpose="standard")
        processor_settings = Settings.model_construct(
            environment="development",
            economic_processor_database_url=SecretStr(
                f"postgresql://jous_economic_processor.{project}:placeholder@{host}:5432/postgres"),
            database_target_contract=IDENTITY_JSON,
            database_ca_file="unused-ca-path")
        checks = (
            (runtime_transport.connection_arguments, runtime_settings,
             runtime_transport.TransportRejected),
            (migration_transport.connection_arguments, migration_settings,
             migration_transport.TransportRejected),
            (economic_processor_transport.connection_arguments, processor_settings,
             economic_processor_transport.TransportRejected),
        )
        for call, settings, error in checks:
            with self.subTest(error=error), patch.object(runtime_transport.Path,
                    "read_text") as read_ca, self.assertRaises(error):
                call(settings)
            read_ca.assert_not_called()

    def test_historical_production_authority_artifact_hashes_remain_pinned(self):
        from jous_api.step7_execution_authority import PRODUCTION_AUTHORITY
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
                payload = (ROOT / reference.path).read_bytes()
                self.assertEqual(hashlib.sha256(payload).hexdigest(), reference.digest)


if __name__ == "__main__":
    unittest.main()
