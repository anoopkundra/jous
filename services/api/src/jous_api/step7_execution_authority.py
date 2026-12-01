"""Closed, offline representation of reviewed Step 7 execution authority.

This module is preparatory: the atomic runner has not been migrated to consume
this object. Production remains the sole registered authority; Development is
deliberately absent until its target evidence is independently reviewed.
"""
from dataclasses import dataclass
from types import MappingProxyType

from .database_target import PRODUCTION_TARGET, DatabaseTargetContract


class Step7AuthorityRejected(ValueError):
    """Sanitized authority-selection failure."""


@dataclass(frozen=True)
class ArtifactReference:
    path: str
    digest: str
    algorithm: str = "sha256"


@dataclass(frozen=True)
class ResolvedStep7Authority:
    """Immutable references to one reviewed environment's Step 7 authority."""

    environment: str
    target_contract_sha256: str
    public_manifest: ArtifactReference
    catalog_authority: ArtifactReference
    catalog_observations: ArtifactReference
    policy_contract: ArtifactReference
    policy_lineage: tuple[tuple[str, str], ...]
    operator_amendment: ArtifactReference
    realtime_evidence: ArtifactReference
    realtime_validator: ArtifactReference
    migration_checkpoint: str
    migration_target: str
    migration_0001_git_blob: ArtifactReference
    migration_0002_git_blob: ArtifactReference
    migration_evidence: tuple[ArtifactReference, ...]
    managed_operation_id: str
    confirmation_flag: str
    external_execution_sha_required: bool


PRODUCTION_AUTHORITY = ResolvedStep7Authority(
    environment="production",
    target_contract_sha256="172d884fe94373bf7088b094e39c592447906e8ade79b59d246efc222389941f",
    public_manifest=ArtifactReference(
        "services/api/infrastructure/step7_public_compat_manifest.json",
        "60efef97d11e85a0be679a32f5aa3163f35017f4bebf8d6120bdb183731734e0"),
    catalog_authority=ArtifactReference(
        "tests/fixtures/step7_pg17_11_catalog/AUTHORITY.json",
        "5a7861ddc11a7b81d2238a70c16d8628c07bb8f2a968d7d93cfcdd10ac97641a"),
    catalog_observations=ArtifactReference(
        "tests/fixtures/step7_pg17_11_catalog/catalog_observations.json",
        "968def8d7b8112d5581d2fa0e1dcc08a22a23444fb894fff4c74c983600d7d65"),
    policy_contract=ArtifactReference(
        "services/api/infrastructure/step7_policy_template_contract.json",
        "1d212a755e951be68094981e97486c8cbf10d8c28bf8d845e9b252f183391648"),
    policy_lineage=(
        ("base_manifest_sha256", "60efef97d11e85a0be679a32f5aa3163f35017f4bebf8d6120bdb183731734e0"),
        ("authorize_sha256", "ad494861a54cb78afa1235fa661a046e2ed182605b7bb6295579968be22497f3"),
        ("operator_amendment_sha256", "10264e9561a030e4a36b3efa4dc4ccc6eacec5632f6b9dcef7825398de4bc545"),
        ("managed_evidence_sha256", "922b335f605d9f96b14791bdb2d4896d2c55f43e7ad0f0116417c54a2826ee79"),
        ("historical_evidence_sha256", "9b8ccd7f791134ff51f299d930b2c8678cd21f19160e582791d296fa442009e5"),
        ("operator_sql_sha256", "c2834fafc2a98d08805ede9c1fb2332a607977895c0654996487717e2d218256"),
        ("migration_0001_git_blob", "a78d9035cc39f1c5030b6ae436506d9d5ae3c978"),
        ("migration_0002_git_blob", "cae08d9cf548480fb5d064becca1e89ca2dd898b"),
    ),
    operator_amendment=ArtifactReference(
        "services/api/infrastructure/step7_operator514_amendment.json",
        "10264e9561a030e4a36b3efa4dc4ccc6eacec5632f6b9dcef7825398de4bc545"),
    realtime_evidence=ArtifactReference(
        "services/api/infrastructure/step7_realtime_authorize_amendment.json",
        "ad494861a54cb78afa1235fa661a046e2ed182605b7bb6295579968be22497f3"),
    realtime_validator=ArtifactReference(
        "services/api/infrastructure/step7_realtime_authorize_amendment.py",
        "684c0e0d0aa0a5a9f6cd743d08da182ae0e6eecf8a2143b4da8f3323b36e08b5"),
    migration_checkpoint="0001_identity_project",
    migration_target="0002_runtime_rls",
    migration_0001_git_blob=ArtifactReference(
        "services/api/migrations/versions/0001_identity_project.py",
        "a78d9035cc39f1c5030b6ae436506d9d5ae3c978", "git-blob-sha1"),
    migration_0002_git_blob=ArtifactReference(
        "services/api/migrations/versions/0002_runtime_rls.py",
        "cae08d9cf548480fb5d064becca1e89ca2dd898b", "git-blob-sha1"),
    migration_evidence=(
        ArtifactReference(
            "docs/decisions/JOUS.CORE.1A.step7-managed-readonly-candidate.json",
            "922b335f605d9f96b14791bdb2d4896d2c55f43e7ad0f0116417c54a2826ee79"),
        ArtifactReference(
            "docs/decisions/JOUS.CORE.1A.step7-post0002-policy-golden-candidate.json",
            "9b8ccd7f791134ff51f299d930b2c8678cd21f19160e582791d296fa442009e5"),
    ),
    managed_operation_id="jous.step7.atomic.0002-runtime-rls.v1",
    confirmation_flag="--confirm-managed-mutation",
    external_execution_sha_required=True,
)

# No mutable registration API or plugin discovery. The mapping and its sole
# value are immutable; only the canonical resolved Production target selects it.
_REGISTERED_AUTHORITIES = MappingProxyType({"production": PRODUCTION_AUTHORITY})


def registered_authorities():
    """Return the immutable closed registration for audit/tests."""
    return _REGISTERED_AUTHORITIES


def resolve_step7_authority(target_contract):
    """Resolve authority from the canonical target object only."""
    if not isinstance(target_contract, DatabaseTargetContract):
        raise Step7AuthorityRejected("DATABASE_TARGET_CONTRACT_REQUIRED")
    environment = target_contract.environment
    if environment == "development":
        raise Step7AuthorityRejected("NO_APPROVED_DEVELOPMENT_STEP7_AUTHORITY")
    if environment != "production":
        raise Step7AuthorityRejected("STEP7_ENVIRONMENT_NOT_APPROVED")
    if target_contract is not PRODUCTION_TARGET:
        raise Step7AuthorityRejected("STEP7_TARGET_CONTRACT_MISMATCH")
    try:
        target_contract.validate()
        digest = target_contract.canonical_sha256()
    except Exception:
        raise Step7AuthorityRejected("STEP7_TARGET_CONTRACT_MISMATCH") from None
    if digest != PRODUCTION_AUTHORITY.target_contract_sha256:
        raise Step7AuthorityRejected("STEP7_TARGET_CONTRACT_MISMATCH")
    return _REGISTERED_AUTHORITIES[environment]
