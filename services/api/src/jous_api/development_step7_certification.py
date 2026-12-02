"""Offline contract for read-only certification of the existing Dev DB.

This is observation authority only. It cannot connect, mutate, execute Step 7,
or authorize migrations. Development-specific expected catalog/security
evidence is intentionally unregistered until independently reviewed.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import re

from .database_target import DatabaseTargetIdentity
from .development_existing_target_certification import (
    DevelopmentExistingTargetCertificationAuthority,
    ExistingTargetCertificationPurpose,
    ExistingTargetCertificationRejected,
    authorize_observation,
    resolve_development_existing_target_certification_authority,
)


CHECKPOINT = "0009_economic_ledger_core"
POSTGRES_VERSION = "17.11"
SERVER_VERSION_NUM = 170011

# Migration 0002's four foundational relations and thirteen migration-owned
# policy names are universal Step 7 structure. Their live expressions, OIDs,
# ownership, and ACLs still need target-specific reviewed evidence.
_CORE_TABLES = ("organization_memberships", "organizations", "projects", "users")
_CORE_POLICY_NAMES = tuple(sorted((
    "jous_organization_memberships_guard",
    "jous_organization_memberships_select",
    "jous_organizations_guard",
    "jous_organizations_select",
    "jous_organizations_update",
    "jous_organizations_helper_read",
    "jous_projects_guard",
    "jous_projects_select",
    "jous_projects_insert",
    "jous_projects_update",
    "jous_users_guard",
    "jous_users_select",
    "jous_users_helper_read",
)))
_ROLE_REQUIREMENTS = {
    "jous_runtime": (True, False),
    "jous_security_reader": (False, False),
    "jous_economic_processor": (True, False),
}
_EVIDENCE_KINDS = frozenset({
    "catalog", "policies", "ownership", "schema_acl", "object_acl",
    "default_privileges", "routines",
})
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTRACT_SEAL = object()


class DevelopmentStep7CertificationRejected(ValueError):
    """Sanitized failure from the closed Development observation contract."""


class CertificationStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCOMPLETE = "INCOMPLETE"


def _identity_digest(identity):
    body = json.dumps(identity.__dict__, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)
    return hashlib.sha256(body.encode("ascii")).hexdigest()


@dataclass(frozen=True, init=False)
class DevelopmentStep7CertificationContract:
    """Closed read-only binding to the existing-target observation authority."""

    existing_target_authority: DevelopmentExistingTargetCertificationAuthority
    target_identity: DatabaseTargetIdentity
    target_identity_sha256: str
    ca_sha256: str
    postgres_version: str
    server_version_num: int
    alembic_checkpoint: str
    required_purposes: tuple[ExistingTargetCertificationPurpose, ...]
    expected_development_evidence_registered: bool

    def __init__(self, authority, *, _seal=None):
        if _seal is not _CONTRACT_SEAL:
            raise DevelopmentStep7CertificationRejected(
                "DEVELOPMENT_STEP7_CERTIFICATION_CLOSED")
        object.__setattr__(self, "existing_target_authority", authority)
        object.__setattr__(self, "target_identity", authority.target_identity)
        object.__setattr__(self, "target_identity_sha256", authority.target_identity_sha256)
        object.__setattr__(self, "ca_sha256", authority.ca_sha256)
        object.__setattr__(self, "postgres_version", authority.postgres_version)
        object.__setattr__(self, "server_version_num", authority.server_version_num)
        object.__setattr__(self, "alembic_checkpoint", authority.alembic_checkpoint)
        object.__setattr__(self, "required_purposes", (
            ExistingTargetCertificationPurpose.READ_ONLY_SECURITY_OBSERVE,
            ExistingTargetCertificationPurpose.READ_ONLY_CATALOG_OBSERVE,
        ))
        # No independently reviewed Development expectation artifact exists yet.
        object.__setattr__(self, "expected_development_evidence_registered", False)


_DEV_AUTHORITY = resolve_development_existing_target_certification_authority(
    "development")
_DEV_CONTRACT = DevelopmentStep7CertificationContract(
    _DEV_AUTHORITY, _seal=_CONTRACT_SEAL)


def resolve_development_step7_certification_contract(authority):
    """Resolve only the closed 2F-2 Development authority; never caller data."""
    if (type(authority) is not DevelopmentExistingTargetCertificationAuthority or
            authority.target_identity.environment != "development" or
            authority.alembic_checkpoint != CHECKPOINT or
            authority.postgres_version != POSTGRES_VERSION or
            authority.server_version_num != SERVER_VERSION_NUM):
        raise DevelopmentStep7CertificationRejected(
            "DEVELOPMENT_STEP7_CERTIFICATION_AUTHORITY_REJECTED")
    try:
        authorize_observation(authority,
            ExistingTargetCertificationPurpose.READ_ONLY_SECURITY_OBSERVE,
            observed_checkpoint=CHECKPOINT)
        authorize_observation(authority,
            ExistingTargetCertificationPurpose.READ_ONLY_CATALOG_OBSERVE,
            observed_checkpoint=CHECKPOINT)
    except ExistingTargetCertificationRejected:
        raise DevelopmentStep7CertificationRejected(
            "DEVELOPMENT_STEP7_CERTIFICATION_AUTHORITY_REJECTED") from None
    if authority is not _DEV_AUTHORITY:
        raise DevelopmentStep7CertificationRejected(
            "DEVELOPMENT_STEP7_CERTIFICATION_AUTHORITY_REJECTED")
    return _DEV_CONTRACT


@dataclass(frozen=True)
class RoleObservation:
    name: str
    login: bool
    inherit: bool
    superuser: bool
    createdb: bool
    createrole: bool
    replication: bool
    bypassrls: bool


@dataclass(frozen=True)
class Step7SecurityObservation:
    """Bounded catalog facts only; excludes application/customer row data."""

    target_identity: DatabaseTargetIdentity
    target_identity_sha256: str
    ca_sha256: str
    postgres_version: str
    server_version_num: int
    checkpoint: str
    rls_enabled_tables: tuple[str, ...]
    rls_forced_tables: tuple[str, ...]
    core_policy_names: tuple[str, ...]
    roles: tuple[RoleObservation, ...]
    jous_role_memberships: tuple[tuple[str, str], ...]
    evidence_digests: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class DevelopmentStep7CertificationResult:
    status: CertificationStatus
    findings: tuple[str, ...]
    target_identity_sha256: str
    checkpoint: str


def _result(contract, status, findings):
    return DevelopmentStep7CertificationResult(
        status=status, findings=tuple(findings),
        target_identity_sha256=contract.target_identity_sha256,
        checkpoint=contract.alembic_checkpoint)


def certify_development_step7_observation(contract, observation):
    """Check source-defined invariants; remain INCOMPLETE absent reviewed Dev evidence.

    This function compares an observation with closed universal checks. The
    observation is never accepted as its own expectation or authority.
    """
    if (type(contract) is not DevelopmentStep7CertificationContract or
            contract is not _DEV_CONTRACT):
        raise DevelopmentStep7CertificationRejected(
            "DEVELOPMENT_STEP7_CERTIFICATION_CONTRACT_REJECTED")
    if type(observation) is not Step7SecurityObservation:
        return _result(contract, CertificationStatus.INCOMPLETE,
                       ("OBSERVATION_MISSING_OR_INVALID",))

    failures = []
    identity = observation.target_identity
    if (type(identity) is not DatabaseTargetIdentity or
            identity != contract.target_identity or
            observation.target_identity_sha256 != contract.target_identity_sha256 or
            _identity_digest(identity) != contract.target_identity_sha256 or
            observation.ca_sha256 != contract.ca_sha256):
        failures.append("TARGET_OR_CA_BINDING_MISMATCH")
    if (observation.postgres_version != contract.postgres_version or
            observation.server_version_num != contract.server_version_num):
        failures.append("POSTGRES_COMPATIBILITY_MISMATCH")
    if observation.checkpoint != contract.alembic_checkpoint:
        failures.append("ALEMBIC_CHECKPOINT_MISMATCH")

    if (type(observation.rls_enabled_tables) is not tuple or
            type(observation.rls_forced_tables) is not tuple or
            any(type(name) is not str for name in
                observation.rls_enabled_tables + observation.rls_forced_tables) or
            not set(_CORE_TABLES).issubset(observation.rls_enabled_tables) or
            not set(_CORE_TABLES).issubset(observation.rls_forced_tables)):
        failures.append("CORE_RLS_INVARIANT_MISMATCH")
    if (type(observation.core_policy_names) is not tuple or
            any(type(name) is not str for name in observation.core_policy_names) or
            tuple(sorted(observation.core_policy_names)) != _CORE_POLICY_NAMES):
        failures.append("CORE_POLICY_INVARIANT_MISMATCH")

    if type(observation.roles) is not tuple:
        return _result(contract, CertificationStatus.INCOMPLETE,
                       ("OBSERVATION_SCHEMA_INVALID",))
    if any(type(r) is not RoleObservation or type(r.name) is not str or
           any(type(getattr(r, field)) is not bool for field in
               ("login", "inherit", "superuser", "createdb", "createrole",
                "replication", "bypassrls")) for r in observation.roles):
        return _result(contract, CertificationStatus.INCOMPLETE,
                       ("OBSERVATION_SCHEMA_INVALID",))
    role_map = {r.name: r for r in observation.roles
                if type(r) is RoleObservation}
    if len(role_map) != len(observation.roles) or set(role_map) != set(_ROLE_REQUIREMENTS):
        failures.append("ROLE_INVENTORY_MISMATCH")
    else:
        for name, (login, inherit) in _ROLE_REQUIREMENTS.items():
            role = role_map[name]
            if (role.login is not login or role.inherit is not inherit or
                    role.superuser or role.createdb or role.createrole or
                    role.replication or role.bypassrls):
                failures.append("ROLE_SECURITY_INVARIANT_MISMATCH")
                break
    if (type(observation.jous_role_memberships) is not tuple or
            observation.jous_role_memberships):
        failures.append("ROLE_MEMBERSHIP_INVARIANT_MISMATCH")

    if type(observation.evidence_digests) is not tuple or any(
            type(pair) is not tuple or len(pair) != 2 or
            type(pair[0]) is not str or type(pair[1]) is not str
            for pair in observation.evidence_digests):
        return _result(contract, CertificationStatus.INCOMPLETE,
                       ("OBSERVATION_SCHEMA_INVALID",))
    digests = dict(observation.evidence_digests)
    if (len(digests) != len(observation.evidence_digests) or
            set(digests) != _EVIDENCE_KINDS or
            any(type(value) is not str or not _SHA256.fullmatch(value)
                for value in digests.values())):
        failures.append("SECURITY_EVIDENCE_INCOMPLETE")

    if failures:
        return _result(contract, CertificationStatus.FAIL, failures)
    # Observed digests are evidence outputs, not expectations. Until reviewed
    # Development target/catalog/policy evidence is separately registered, a
    # self-comparison or Production fallback must never yield PASS.
    return _result(contract, CertificationStatus.INCOMPLETE,
                   ("NO_REVIEWED_DEVELOPMENT_STEP7_EXPECTATIONS",))


def required_observation_evidence_kinds():
    """Closed evidence buckets future Development approval must bind by hash."""
    return tuple(sorted(_EVIDENCE_KINDS))
