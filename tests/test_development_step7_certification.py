"""Offline contract tests for Development's read-only Step 7 state audit."""
from dataclasses import FrozenInstanceError, replace
import hashlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api/src"))

from jous_api.database_target import (  # noqa: E402
    DEVELOPMENT_TARGET_IDENTITY,
    PRODUCTION_TARGET,
    TargetContractRejected,
    approved_target,
)
from jous_api.development_bootstrap import (  # noqa: E402
    BootstrapPurpose,
    BootstrapRejected,
    resolve_bootstrap_authority,
)
from jous_api.development_existing_target_certification import (  # noqa: E402
    EXPECTED_ALEMBIC_CHECKPOINT,
    EXPECTED_POSTGRES_VERSION,
    EXPECTED_SERVER_VERSION_NUM,
    ExistingTargetCertificationRejected,
    resolve_development_existing_target_certification_authority,
)
from jous_api.development_step7_certification import (  # noqa: E402
    CHECKPOINT,
    CertificationStatus,
    DevelopmentStep7CertificationContract,
    DevelopmentStep7CertificationRejected,
    RoleObservation,
    Step7SecurityObservation,
    certify_development_step7_observation,
    required_observation_evidence_kinds,
    resolve_development_step7_certification_contract,
)
from jous_api.step7_execution_authority import (  # noqa: E402
    Step7AuthorityRejected,
    PRODUCTION_AUTHORITY,
    resolve_step7_authority,
)


def _valid_observation(**overrides):
    fields = dict(
        target_identity=DEVELOPMENT_TARGET_IDENTITY,
        target_identity_sha256=resolve_development_existing_target_certification_authority(
            "development").target_identity_sha256,
        ca_sha256=DEVELOPMENT_TARGET_IDENTITY.ca_sha256,
        postgres_version=EXPECTED_POSTGRES_VERSION,
        server_version_num=EXPECTED_SERVER_VERSION_NUM,
        checkpoint=EXPECTED_ALEMBIC_CHECKPOINT,
        rls_enabled_tables=("organization_memberships", "organizations", "projects", "users"),
        rls_forced_tables=("organization_memberships", "organizations", "projects", "users"),
        core_policy_names=(
            "jous_organization_memberships_guard",
            "jous_organization_memberships_select",
            "jous_organizations_guard",
            "jous_organizations_helper_read",
            "jous_organizations_select",
            "jous_organizations_update",
            "jous_projects_guard",
            "jous_projects_insert",
            "jous_projects_select",
            "jous_projects_update",
            "jous_users_guard",
            "jous_users_helper_read",
            "jous_users_select",
        ),
        roles=(
            RoleObservation("jous_runtime", True, False, False, False, False, False, False),
            RoleObservation("jous_security_reader", False, False, False, False, False, False, False),
            RoleObservation("jous_economic_processor", True, False, False, False, False, False, False),
        ),
        jous_role_memberships=(),
        evidence_digests=tuple((name, "a" * 64)
                               for name in required_observation_evidence_kinds()),
    )
    fields.update(overrides)
    return Step7SecurityObservation(**fields)


class DevelopmentStep7CertificationTests(unittest.TestCase):
    def setUp(self):
        self.existing_authority = resolve_development_existing_target_certification_authority(
            "development")
        self.contract = resolve_development_step7_certification_contract(
            self.existing_authority)

    def test_closed_contract_binds_exact_dev_identity_ca_version_and_0009(self):
        self.assertIs(self.contract, resolve_development_step7_certification_contract(
            self.existing_authority))
        self.assertEqual(self.contract.target_identity, DEVELOPMENT_TARGET_IDENTITY)
        self.assertEqual(self.contract.target_identity_sha256,
                         self.existing_authority.target_identity_sha256)
        self.assertEqual(self.contract.ca_sha256, DEVELOPMENT_TARGET_IDENTITY.ca_sha256)
        self.assertEqual((self.contract.postgres_version, self.contract.server_version_num),
                         ("17.11", 170011))
        self.assertEqual(self.contract.alembic_checkpoint, "0009_economic_ledger_core")
        self.assertEqual(CHECKPOINT, EXPECTED_ALEMBIC_CHECKPOINT)
        self.assertEqual(tuple(p.value for p in self.contract.required_purposes),
            ("read_only_security_observe", "read_only_catalog_observe"))
        self.assertFalse(self.contract.expected_development_evidence_registered)

    def test_production_wrong_authority_and_arbitrary_authority_are_rejected(self):
        with self.assertRaises(ExistingTargetCertificationRejected):
            resolve_development_existing_target_certification_authority("production")
        for candidate in (PRODUCTION_AUTHORITY, object()):
            with self.subTest(candidate=type(candidate).__name__), self.assertRaises(
                    DevelopmentStep7CertificationRejected):
                resolve_development_step7_certification_contract(candidate)

    def test_wrong_target_or_ca_observation_fails(self):
        wrong = replace(DEVELOPMENT_TARGET_IDENTITY, host="other.pooler.supabase.com")
        cases = (
            _valid_observation(target_identity=wrong),
            _valid_observation(ca_sha256="0" * 64),
        )
        for observation in cases:
            with self.subTest(observation=observation):
                self.assertEqual(certify_development_step7_observation(
                    self.contract, observation).status, CertificationStatus.FAIL)

    def test_exact_0009_checkpoint_and_postgres_compatibility_are_required(self):
        for revision in ("0008_usage_event_acl_hardening", "0010_next",
                         "0017_processor_cached_input_acl", "head"):
            result = certify_development_step7_observation(
                self.contract, _valid_observation(checkpoint=revision))
            self.assertEqual(result.status, CertificationStatus.FAIL)
            self.assertIn("ALEMBIC_CHECKPOINT_MISMATCH", result.findings)
        for version, number in (("17.10", 170010), ("18.0", 180000)):
            result = certify_development_step7_observation(self.contract,
                _valid_observation(postgres_version=version, server_version_num=number))
            self.assertEqual(result.status, CertificationStatus.FAIL)
            self.assertIn("POSTGRES_COMPATIBILITY_MISMATCH", result.findings)

    def test_missing_observation_or_target_specific_evidence_is_incomplete(self):
        self.assertEqual(certify_development_step7_observation(
            self.contract, None).status, CertificationStatus.INCOMPLETE)
        result = certify_development_step7_observation(
            self.contract, _valid_observation())
        self.assertEqual(result.status, CertificationStatus.INCOMPLETE)
        self.assertEqual(result.findings,
                         ("NO_REVIEWED_DEVELOPMENT_STEP7_EXPECTATIONS",))

    def test_rls_policy_role_and_membership_changes_fail_closed(self):
        cases = (
            (_valid_observation(rls_forced_tables=("users",)),
             "CORE_RLS_INVARIANT_MISMATCH"),
            (_valid_observation(core_policy_names=("unexpected",)),
             "CORE_POLICY_INVARIANT_MISMATCH"),
            (_valid_observation(roles=(
                RoleObservation("jous_runtime", True, True, False, False, False, False, False),
                RoleObservation("jous_security_reader", False, False, False, False, False, False, False),
                RoleObservation("jous_economic_processor", True, False, False, False, False, False, False),
            )), "ROLE_SECURITY_INVARIANT_MISMATCH"),
            (_valid_observation(jous_role_memberships=(("jous_runtime", "postgres"),)),
             "ROLE_MEMBERSHIP_INVARIANT_MISMATCH"),
        )
        for observation, finding in cases:
            with self.subTest(finding=finding):
                result = certify_development_step7_observation(self.contract, observation)
                self.assertEqual(result.status, CertificationStatus.FAIL)
                self.assertIn(finding, result.findings)

    def test_missing_or_malformed_security_evidence_is_not_a_pass(self):
        observation = _valid_observation(evidence_digests=())
        result = certify_development_step7_observation(self.contract, observation)
        self.assertEqual(result.status, CertificationStatus.FAIL)
        self.assertIn("SECURITY_EVIDENCE_INCOMPLETE", result.findings)
        self.assertEqual(set(required_observation_evidence_kinds()), {
            "catalog", "policies", "ownership", "schema_acl", "object_acl",
            "default_privileges", "routines"})

    def test_contract_result_and_observation_are_immutable(self):
        with self.assertRaises(DevelopmentStep7CertificationRejected):
            DevelopmentStep7CertificationContract(self.existing_authority)
        with self.assertRaises(FrozenInstanceError):
            self.contract.alembic_checkpoint = "head"
        result = certify_development_step7_observation(self.contract, _valid_observation())
        with self.assertRaises(FrozenInstanceError):
            result.status = CertificationStatus.PASS
        with self.assertRaises(FrozenInstanceError):
            _valid_observation().checkpoint = "head"

    def test_certification_does_not_enable_step7_or_operational_authority(self):
        observation_result = certify_development_step7_observation(
            self.contract, _valid_observation())
        self.assertEqual(observation_result.status, CertificationStatus.INCOMPLETE)
        with self.assertRaisesRegex(Step7AuthorityRejected,
                                    "NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY"):
            dev_contract = replace(PRODUCTION_TARGET, environment="development",
                                   step7_manifest_sha256="a" * 64)
            resolve_step7_authority(dev_contract)
        with self.assertRaisesRegex(TargetContractRejected,
                                    "DEVELOPMENT_OPERATIONAL_TARGET_UNAVAILABLE"):
            approved_target("development")

    def test_existing_target_authority_cannot_be_used_for_fresh_bootstrap_or_migration(self):
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_authority("development", None,
                                        BootstrapPurpose.ROLE_BOOTSTRAP)
        with self.assertRaises(BootstrapRejected):
            resolve_bootstrap_authority("development", None,
                                        BootstrapPurpose.MIGRATE_TO_0001)

    def test_historical_production_authority_artifacts_remain_hash_pinned(self):
        references = (
            PRODUCTION_AUTHORITY.public_manifest,
            PRODUCTION_AUTHORITY.catalog_authority,
            PRODUCTION_AUTHORITY.catalog_observations,
            PRODUCTION_AUTHORITY.policy_contract,
            PRODUCTION_AUTHORITY.operator_amendment,
            PRODUCTION_AUTHORITY.realtime_evidence,
            PRODUCTION_AUTHORITY.realtime_validator,
            *PRODUCTION_AUTHORITY.migration_evidence,
            PRODUCTION_AUTHORITY.migration_0001_git_blob,
            PRODUCTION_AUTHORITY.migration_0002_git_blob,
        )
        for reference in references:
            payload = (ROOT / reference.path).read_bytes()
            with self.subTest(path=reference.path):
                if reference.algorithm == "git-blob-sha1":
                    actual = hashlib.sha1(b"blob " + str(len(payload)).encode() + b"\0" + payload).hexdigest()
                else:
                    actual = hashlib.sha256(payload).hexdigest()
                self.assertEqual(actual, reference.digest)


if __name__ == "__main__":
    unittest.main()
