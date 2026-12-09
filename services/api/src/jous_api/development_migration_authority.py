"""Sealed authority for the single reviewed Development migration operation.

This is deliberately separate from the historical 0001 bootstrap authority.
Only the operator runner should import the private issuer.
"""
from dataclasses import dataclass
import inspect
from pathlib import Path
import weakref

from .database_target import DEVELOPMENT_TARGET_IDENTITY

START_REVISION = "0009_economic_ledger_core"
TARGET_REVISION = "0018_customer_price_authority"
_AUTHORITY_SEAL = object()
_ISSUED_AUTHORITIES = {}


class DevelopmentMigrationRejected(ValueError):
    """Sanitized rejection; never includes configuration or credential values."""


@dataclass(frozen=True, init=False, repr=False)
class ControlledDevelopmentMigrationAuthority:
    environment: str
    purpose: str
    command: str
    expected_start_revision: str
    target_revision: str
    target_identity: object

    def __init__(self, environment, purpose, command, start, target, identity, *, _seal=None):
        if _seal is not _AUTHORITY_SEAL:
            raise DevelopmentMigrationRejected("DEVELOPMENT_MIGRATION_AUTHORITY_CLOSED")
        object.__setattr__(self, "environment", environment)
        object.__setattr__(self, "purpose", purpose)
        object.__setattr__(self, "command", command)
        object.__setattr__(self, "expected_start_revision", start)
        object.__setattr__(self, "target_revision", target)
        object.__setattr__(self, "target_identity", identity)

    def __repr__(self):
        return "<ControlledDevelopmentMigrationAuthority sealed>"


def _issue_for_operator_runner():
    """Issue only inside the runner's process-environment entry coroutine.

    The capability is never returned by a runner import API. Checking the
    immediate caller (rather than only its filename) prevents wrappers such
    as the former ``_new_authority`` from becoming an issuance oracle.
    """
    caller = inspect.currentframe().f_back
    caller_name = caller.f_code.co_name
    caller_module = caller.f_globals.get("__name__")
    caller_file = Path(caller.f_globals.get("__file__", "")).resolve()
    expected_file = Path(__file__).resolve().parents[2] / "infrastructure" / "run_development_migration.py"
    if (caller_name != "_run_from_process_environment" or
            caller_module not in {"run_development_migration", "__main__"} or
            caller_file != expected_file.resolve() or
            caller.f_globals.get("_OPERATOR_ENTRY_ACTIVE") is not True):
        raise DevelopmentMigrationRejected("DEVELOPMENT_MIGRATION_ISSUER_CLOSED")
    authority = ControlledDevelopmentMigrationAuthority(
        "development", "controlled_managed_migration", "upgrade", START_REVISION, TARGET_REVISION,
        DEVELOPMENT_TARGET_IDENTITY, _seal=_AUTHORITY_SEAL)
    identity = id(authority)
    _ISSUED_AUTHORITIES[identity] = weakref.ref(
        authority, lambda reference, identity=identity: _ISSUED_AUTHORITIES.pop(identity, None))
    return authority


def _was_issued_here(authority):
    reference = _ISSUED_AUTHORITIES.get(id(authority))
    return reference is not None and reference() is authority


def validate_authority(authority, *, environment, command, target, current_revision):
    if (type(authority) is not ControlledDevelopmentMigrationAuthority or
            not _was_issued_here(authority) or
            authority.environment != "development" or
            authority.purpose != "controlled_managed_migration" or
            authority.command != "upgrade" or
            authority.expected_start_revision != START_REVISION or
            authority.target_revision != TARGET_REVISION or
            authority.target_identity != DEVELOPMENT_TARGET_IDENTITY or
            environment != "development" or command != "upgrade" or
            target != TARGET_REVISION or current_revision != START_REVISION):
        raise DevelopmentMigrationRejected("CONTROLLED_DEVELOPMENT_MIGRATION_REJECTED")
    return TARGET_REVISION


def validate_requested_target(authority, target):
    if (type(authority) is not ControlledDevelopmentMigrationAuthority or
            not _was_issued_here(authority) or
            authority.environment != "development" or
            authority.purpose != "controlled_managed_migration" or
            target != TARGET_REVISION or authority.target_revision != TARGET_REVISION):
        raise DevelopmentMigrationRejected("CONTROLLED_DEVELOPMENT_TARGET_REJECTED")
    return TARGET_REVISION
