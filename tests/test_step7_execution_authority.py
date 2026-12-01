"""Offline tests for the preparatory, Production-only Step 7 authority model."""
from dataclasses import FrozenInstanceError, replace
import hashlib
import inspect
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api.database_target import PRODUCTION_TARGET, DatabaseTargetContract
from jous_api.step7_execution_authority import (
    PRODUCTION_AUTHORITY,
    ArtifactReference,
    Step7AuthorityRejected,
    registered_authorities,
    resolve_step7_authority,
)


class Step7AuthorityTests(unittest.TestCase):
    def test_production_is_the_only_registered_authority(self):
        registered = registered_authorities()
        self.assertEqual(tuple(registered), ("production",))
        self.assertIs(registered["production"], PRODUCTION_AUTHORITY)
        self.assertEqual(PRODUCTION_AUTHORITY.environment, "production")
        self.assertIs(resolve_step7_authority(PRODUCTION_TARGET), PRODUCTION_AUTHORITY)

    def test_production_authority_matches_existing_pins_and_artifact_bytes(self):
        authority = PRODUCTION_AUTHORITY
        self.assertEqual(authority.target_contract_sha256,
                         PRODUCTION_TARGET.canonical_sha256())
        self.assertEqual(authority.public_manifest.path,
                         "services/api/infrastructure/step7_public_compat_manifest.json")
        self.assertEqual(authority.public_manifest.digest,
                         "60efef97d11e85a0be679a32f5aa3163f35017f4bebf8d6120bdb183731734e0")
        self.assertEqual(authority.policy_contract.path,
                         "services/api/infrastructure/step7_policy_template_contract.json")
        self.assertEqual(authority.policy_contract.digest,
                         "1d212a755e951be68094981e97486c8cbf10d8c28bf8d845e9b252f183391648")
        self.assertEqual(authority.operator_amendment.digest,
                         "10264e9561a030e4a36b3efa4dc4ccc6eacec5632f6b9dcef7825398de4bc545")
        self.assertEqual(authority.realtime_evidence.digest,
                         "ad494861a54cb78afa1235fa661a046e2ed182605b7bb6295579968be22497f3")
        self.assertEqual(authority.realtime_validator.digest,
                         "684c0e0d0aa0a5a9f6cd743d08da182ae0e6eecf8a2143b4da8f3323b36e08b5")
        self.assertEqual(authority.catalog_authority.digest,
                         "5a7861ddc11a7b81d2238a70c16d8628c07bb8f2a968d7d93cfcdd10ac97641a")
        self.assertEqual(authority.catalog_observations.digest,
                         "968def8d7b8112d5581d2fa0e1dcc08a22a23444fb894fff4c74c983600d7d65")

        refs = (
            authority.public_manifest,
            authority.catalog_authority,
            authority.catalog_observations,
            authority.policy_contract,
            authority.operator_amendment,
            authority.realtime_evidence,
            authority.realtime_validator,
            *authority.migration_evidence,
        )
        for ref in refs:
            with self.subTest(path=ref.path):
                payload = (ROOT / ref.path).read_bytes()
                self.assertEqual(hashlib.sha256(payload).hexdigest(), ref.digest)

        self.assertEqual(authority.migration_checkpoint, "0001_identity_project")
        self.assertEqual(authority.migration_target, "0002_runtime_rls")
        for ref in (authority.migration_0001_git_blob, authority.migration_0002_git_blob):
            actual = subprocess.run(
                ["git", "hash-object", ref.path], cwd=ROOT,
                capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(actual, ref.digest)
        self.assertEqual(authority.migration_0002_git_blob.digest,
                         "cae08d9cf548480fb5d064becca1e89ca2dd898b")

    def test_policy_lineage_and_managed_operation_are_exact(self):
        self.assertEqual(dict(PRODUCTION_AUTHORITY.policy_lineage), {
            "base_manifest_sha256": "60efef97d11e85a0be679a32f5aa3163f35017f4bebf8d6120bdb183731734e0",
            "authorize_sha256": "ad494861a54cb78afa1235fa661a046e2ed182605b7bb6295579968be22497f3",
            "operator_amendment_sha256": "10264e9561a030e4a36b3efa4dc4ccc6eacec5632f6b9dcef7825398de4bc545",
            "managed_evidence_sha256": "922b335f605d9f96b14791bdb2d4896d2c55f43e7ad0f0116417c54a2826ee79",
            "historical_evidence_sha256": "9b8ccd7f791134ff51f299d930b2c8678cd21f19160e582791d296fa442009e5",
            "operator_sql_sha256": "c2834fafc2a98d08805ede9c1fb2332a607977895c0654996487717e2d218256",
            "migration_0001_git_blob": "a78d9035cc39f1c5030b6ae436506d9d5ae3c978",
            "migration_0002_git_blob": "cae08d9cf548480fb5d064becca1e89ca2dd898b",
        })
        self.assertEqual(PRODUCTION_AUTHORITY.managed_operation_id,
                         "jous.step7.atomic.0002-runtime-rls.v1")
        self.assertEqual(PRODUCTION_AUTHORITY.confirmation_flag,
                         "--confirm-managed-mutation")
        self.assertIs(PRODUCTION_AUTHORITY.external_execution_sha_required, True)

    def test_development_is_absent_and_rejected_with_sanitized_contract(self):
        development = replace(PRODUCTION_TARGET, environment="development")
        with self.assertRaisesRegex(
                Step7AuthorityRejected, "^NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY$"):
            resolve_step7_authority(development)
        self.assertNotIn("development", registered_authorities())

    def test_unknown_environment_and_noncanonical_production_target_rejected(self):
        unknown = replace(PRODUCTION_TARGET, environment="test")
        with self.assertRaisesRegex(Step7AuthorityRejected, "^STEP7_ENVIRONMENT_NOT_APPROVED$"):
            resolve_step7_authority(unknown)
        forged = replace(PRODUCTION_TARGET, host="dev-example.pooler.supabase.com")
        with self.assertRaisesRegex(Step7AuthorityRejected, "^STEP7_TARGET_CONTRACT_MISMATCH$"):
            resolve_step7_authority(forged)

    def test_selector_requires_database_target_and_has_no_injection_parameters(self):
        with self.assertRaisesRegex(Step7AuthorityRejected,
                                    "^DATABASE_TARGET_CONTRACT_REQUIRED$"):
            resolve_step7_authority(object())
        self.assertEqual(tuple(inspect.signature(resolve_step7_authority).parameters),
                         ("target_contract",))
        self.assertFalse(hasattr(sys.modules[resolve_step7_authority.__module__],
                                 "register_authority"))

    def test_registry_and_authority_are_immutable(self):
        with self.assertRaises(TypeError):
            registered_authorities()["development"] = PRODUCTION_AUTHORITY
        with self.assertRaises(FrozenInstanceError):
            PRODUCTION_AUTHORITY.environment = "development"
        with self.assertRaises(FrozenInstanceError):
            PRODUCTION_AUTHORITY.public_manifest.path = "caller.json"
        with self.assertRaises(FrozenInstanceError):
            ArtifactReference("caller.json", "0" * 64).path = "other.json"


if __name__ == "__main__":
    unittest.main()
