"""Read-only certification authority for the reviewed existing Dev target.

This capability authorizes observation at one exact target/checkpoint. It is
not a database transport, migration capability, or operational target.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from types import MappingProxyType

from .database_target import (
    DEVELOPMENT_TARGET_IDENTITY,
    DatabaseTargetIdentity,
    TargetContractRejected,
    approved_identity,
)


EXPECTED_POSTGRES_VERSION = "17.11"
EXPECTED_SERVER_VERSION_NUM = 170011
EXPECTED_ALEMBIC_CHECKPOINT = "0009_economic_ledger_core"
_AUTHORITY_SEAL = object()


class ExistingTargetCertificationRejected(ValueError):
    """Sanitized rejection for existing-target observation authority."""


class ExistingTargetCertificationPurpose(str, Enum):
    TARGET_IDENTITY_VERIFY = "target_identity_verify"
    TLS_CA_VERIFY = "tls_ca_verify"
    POSTGRES_VERSION_VERIFY = "postgres_version_verify"
    ALEMBIC_CHECKPOINT_VERIFY = "alembic_checkpoint_verify"
    READ_ONLY_SECURITY_OBSERVE = "read_only_security_observe"
    READ_ONLY_CATALOG_OBSERVE = "read_only_catalog_observe"


def _identity_digest(identity: DatabaseTargetIdentity) -> str:
    body = json.dumps(identity.__dict__, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)
    return hashlib.sha256(body.encode("ascii")).hexdigest()


@dataclass(frozen=True, init=False)
class DevelopmentExistingTargetCertificationAuthority:
    target_identity: DatabaseTargetIdentity
    target_identity_sha256: str
    ca_sha256: str
    postgres_version: str
    server_version_num: int
    alembic_checkpoint: str
    allowed_purposes: frozenset[ExistingTargetCertificationPurpose]

    def __init__(self, target_identity, target_identity_sha256, ca_sha256,
                 postgres_version, server_version_num, alembic_checkpoint,
                 allowed_purposes, *, _seal=None):
        if _seal is not _AUTHORITY_SEAL:
            raise ExistingTargetCertificationRejected(
                "DEVELOPMENT_EXISTING_TARGET_AUTHORITY_CLOSED")
        object.__setattr__(self, "target_identity", target_identity)
        object.__setattr__(self, "target_identity_sha256", target_identity_sha256)
        object.__setattr__(self, "ca_sha256", ca_sha256)
        object.__setattr__(self, "postgres_version", postgres_version)
        object.__setattr__(self, "server_version_num", server_version_num)
        object.__setattr__(self, "alembic_checkpoint", alembic_checkpoint)
        object.__setattr__(self, "allowed_purposes", frozenset(allowed_purposes))


_DEV_AUTHORITY = DevelopmentExistingTargetCertificationAuthority(
    target_identity=DEVELOPMENT_TARGET_IDENTITY,
    target_identity_sha256=_identity_digest(DEVELOPMENT_TARGET_IDENTITY),
    # Explicit Development binding, sourced from its own closed identity.
    ca_sha256=DEVELOPMENT_TARGET_IDENTITY.ca_sha256,
    postgres_version=EXPECTED_POSTGRES_VERSION,
    server_version_num=EXPECTED_SERVER_VERSION_NUM,
    alembic_checkpoint=EXPECTED_ALEMBIC_CHECKPOINT,
    allowed_purposes=frozenset(ExistingTargetCertificationPurpose),
    _seal=_AUTHORITY_SEAL,
)

_REGISTERED_AUTHORITIES = MappingProxyType({"development": _DEV_AUTHORITY})


def registered_existing_target_certification_authorities():
    """Expose the immutable closed registration for offline review."""
    return _REGISTERED_AUTHORITIES


def resolve_development_existing_target_certification_authority(
        environment: str | None, configured_identity: str | None = None
        ) -> DevelopmentExistingTargetCertificationAuthority:
    """Resolve only the repository-registered Development identity authority."""
    try:
        identity = approved_identity(environment, configured_identity)
    except TargetContractRejected:
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_EXISTING_TARGET_AUTHORITY_REJECTED") from None
    authority = _REGISTERED_AUTHORITIES.get(environment)
    if (authority is None or type(identity) is not DatabaseTargetIdentity or
            identity != authority.target_identity or
            _identity_digest(identity) != authority.target_identity_sha256 or
            identity.ca_sha256 != authority.ca_sha256):
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_EXISTING_TARGET_AUTHORITY_REJECTED")
    return authority


def authorize_observation(authority, purpose, *, observed_checkpoint=None):
    """Check one closed read-only purpose; this does not create a connection."""
    try:
        normalized = ExistingTargetCertificationPurpose(purpose)
    except (TypeError, ValueError):
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_CERTIFICATION_PURPOSE_REJECTED") from None
    if (type(authority) is not DevelopmentExistingTargetCertificationAuthority or
            authority is not _DEV_AUTHORITY or normalized not in authority.allowed_purposes):
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_CERTIFICATION_PURPOSE_REJECTED")
    if (normalized in (ExistingTargetCertificationPurpose.READ_ONLY_SECURITY_OBSERVE,
                       ExistingTargetCertificationPurpose.READ_ONLY_CATALOG_OBSERVE) and
            observed_checkpoint != authority.alembic_checkpoint):
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_ALEMBIC_CHECKPOINT_MISMATCH")
    return normalized


def verify_observed_target_identity(authority, candidate):
    """Require an exact registered identity and its deterministic digest."""
    authorize_observation(authority, ExistingTargetCertificationPurpose.TARGET_IDENTITY_VERIFY)
    if (type(candidate) is not DatabaseTargetIdentity or
            candidate != authority.target_identity or
            _identity_digest(candidate) != authority.target_identity_sha256):
        raise ExistingTargetCertificationRejected(
            "DEVELOPMENT_TARGET_IDENTITY_MISMATCH")
    return True


def verify_observed_ca_fingerprint(authority, fingerprint):
    authorize_observation(authority, ExistingTargetCertificationPurpose.TLS_CA_VERIFY)
    if type(fingerprint) is not str or fingerprint != authority.ca_sha256:
        raise ExistingTargetCertificationRejected("DEVELOPMENT_CA_MISMATCH")
    return True


def verify_observed_postgres_version(authority, *, version, server_version_num):
    authorize_observation(authority, ExistingTargetCertificationPurpose.POSTGRES_VERSION_VERIFY)
    if (type(version) is not str or version != authority.postgres_version or
            type(server_version_num) is not int or
            server_version_num != authority.server_version_num):
        raise ExistingTargetCertificationRejected("DEVELOPMENT_POSTGRES_VERSION_MISMATCH")
    return True


def verify_observed_alembic_checkpoint(authority, revision):
    authorize_observation(authority,
                          ExistingTargetCertificationPurpose.ALEMBIC_CHECKPOINT_VERIFY)
    if type(revision) is not str or revision != authority.alembic_checkpoint:
        raise ExistingTargetCertificationRejected("DEVELOPMENT_ALEMBIC_CHECKPOINT_MISMATCH")
    return True
