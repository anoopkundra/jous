"""Closed authority for the pre-Step-7 Development database bootstrap only.

This contract carries database identity and CA evidence, not Step 7 evidence.
It is intentionally not a DatabaseTargetContract and cannot resolve Step 7.
"""
from dataclasses import dataclass
from enum import Enum
from contextlib import contextmanager

from .database_target import (
    DatabaseTargetIdentity,
    PRODUCTION_PROJECT,
    TargetContractRejected,
)


INITIAL_CHECKPOINT = "0001_identity_project"
_AUTHORITY_SEAL = object()


class BootstrapRejected(ValueError):
    """Sanitized pre-Step-7 bootstrap rejection."""


class BootstrapPurpose(str, Enum):
    PREFLIGHT = "preflight"
    ROLE_BOOTSTRAP = "role_bootstrap"
    MIGRATE_TO_0001 = "migrate_to_0001"
    VERIFY_0001 = "verify_0001"
    READ_ONLY_EVIDENCE = "read_only_evidence"


@dataclass(frozen=True)
class DevelopmentBootstrapTarget(DatabaseTargetIdentity):
    """Development identity accepted only for explicit bootstrap purposes."""

    def validate(self):
        self.validate_identity()
        if self.environment != "development" or self.project_ref == PRODUCTION_PROJECT:
            raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_TARGET_REQUIRED")
        return self


@dataclass(frozen=True, init=False)
class DevelopmentBootstrapAuthority:
    target: DevelopmentBootstrapTarget
    purpose: BootstrapPurpose
    checkpoint: str | None
    writes_allowed: bool

    def __init__(self, target, purpose, checkpoint, writes_allowed, *, _seal=None):
        if _seal is not _AUTHORITY_SEAL:
            raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_AUTHORITY_CLOSED")
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "purpose", purpose)
        object.__setattr__(self, "checkpoint", checkpoint)
        object.__setattr__(self, "writes_allowed", writes_allowed)


def _issue_authority(target, purpose, checkpoint, writes_allowed):
    return DevelopmentBootstrapAuthority(target, purpose, checkpoint,
                                         writes_allowed, _seal=_AUTHORITY_SEAL)


def resolve_bootstrap_target(environment, configured):
    """Resolve identity from the existing trusted target setting, without Step 7 digest."""
    if environment != "development":
        raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_TARGET_REQUIRED")
    try:
        identity = DatabaseTargetIdentity.from_identity_json(configured)
        return DevelopmentBootstrapTarget(**identity.__dict__).validate()
    except (TargetContractRejected, TypeError, ValueError):
        raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_TARGET_REJECTED") from None


def resolve_bootstrap_authority(environment, configured, purpose):
    """Issue only one of the closed bootstrap capabilities for a reviewed target."""
    target = resolve_bootstrap_target(environment, configured)
    try:
        purpose = BootstrapPurpose(purpose)
    except (TypeError, ValueError):
        raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_PURPOSE_REJECTED") from None
    if purpose is BootstrapPurpose.MIGRATE_TO_0001:
        return _issue_authority(target, purpose, INITIAL_CHECKPOINT, True)
    if purpose is BootstrapPurpose.READ_ONLY_EVIDENCE:
        return _issue_authority(target, purpose, INITIAL_CHECKPOINT, False)
    if purpose is BootstrapPurpose.VERIFY_0001:
        return _issue_authority(target, purpose, INITIAL_CHECKPOINT, False)
    if purpose in (BootstrapPurpose.PREFLIGHT, BootstrapPurpose.ROLE_BOOTSTRAP):
        return _issue_authority(target, purpose, None,
                                purpose is BootstrapPurpose.ROLE_BOOTSTRAP)
    raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_PURPOSE_REJECTED")


def authorize_migration(authority, *, command, revision, current_revision):
    """Enforce the sole Development Alembic operation: upgrade to exactly 0001."""
    if (type(authority) is not DevelopmentBootstrapAuthority or
            authority.purpose is not BootstrapPurpose.MIGRATE_TO_0001 or
            authority.target.environment != "development" or
            authority.checkpoint != INITIAL_CHECKPOINT or
            authority.writes_allowed is not True or
            command != "upgrade" or revision != INITIAL_CHECKPOINT or
            current_revision not in (None, INITIAL_CHECKPOINT)):
        raise BootstrapRejected("DEVELOPMENT_MIGRATION_CEILING")
    return INITIAL_CHECKPOINT


def authorize_checkpoint_verification(authority, *, command, revision, current_revision):
    if (type(authority) is not DevelopmentBootstrapAuthority or
            authority.purpose is not BootstrapPurpose.VERIFY_0001 or
            authority.target.environment != "development" or
            authority.checkpoint != INITIAL_CHECKPOINT or
            authority.writes_allowed is not False or command != "current" or
            revision is not None or current_revision != INITIAL_CHECKPOINT):
        raise BootstrapRejected("DEVELOPMENT_CHECKPOINT_VERIFICATION_REJECTED")
    return INITIAL_CHECKPOINT


def resolve_alembic_authority(environment, configured, migration_purpose, *, command, revision):
    """Resolve the only Development Alembic operations permitted before Step 7."""
    if migration_purpose != "development_bootstrap":
        raise BootstrapRejected("DEVELOPMENT_BOOTSTRAP_PURPOSE_REQUIRED")
    if command == "upgrade" and revision == INITIAL_CHECKPOINT:
        purpose = BootstrapPurpose.MIGRATE_TO_0001
    elif command == "current":
        purpose = BootstrapPurpose.VERIFY_0001
    else:
        raise BootstrapRejected("DEVELOPMENT_MIGRATION_CEILING")
    return resolve_bootstrap_authority(environment, configured, purpose)


def authorize_read_only_evidence(authority, *, current_revision, read_only):
    """Require the exact 0001 checkpoint and an explicitly read-only transaction."""
    if (type(authority) is not DevelopmentBootstrapAuthority or
            authority.purpose is not BootstrapPurpose.READ_ONLY_EVIDENCE or
            authority.target.environment != "development" or
            authority.checkpoint != INITIAL_CHECKPOINT or
            authority.writes_allowed is not False or
            current_revision != INITIAL_CHECKPOINT or read_only is not True):
        raise BootstrapRejected("DEVELOPMENT_EVIDENCE_READ_ONLY_REQUIRED")
    return True


@contextmanager
def read_only_evidence_transaction(connection, authority):
    """Yield only within a forced read-only transaction at the exact checkpoint."""
    if (type(authority) is not DevelopmentBootstrapAuthority or
            authority.purpose is not BootstrapPurpose.READ_ONLY_EVIDENCE or
            authority.target.environment != "development" or
            authority.checkpoint != INITIAL_CHECKPOINT or
            authority.writes_allowed is not False):
        raise BootstrapRejected("DEVELOPMENT_EVIDENCE_READ_ONLY_REQUIRED")
    transaction = connection.begin()
    try:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        present = connection.exec_driver_sql(
            "SELECT pg_catalog.to_regclass('public.alembic_version') IS NOT NULL").scalar_one()
        if not present:
            current = None
        else:
            revisions = list(connection.exec_driver_sql(
                "SELECT version_num FROM public.alembic_version").scalars())
            current = revisions[0] if len(revisions) == 1 else "UNEXPECTED_REVISION_STATE"
        authorize_read_only_evidence(authority, current_revision=current, read_only=True)
        yield connection
    finally:
        if transaction.is_active:
            transaction.rollback()
