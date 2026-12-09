"""Pinned transport for explicitly constructed migration/admin settings."""

from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import runtime_transport
from .database_target import PRODUCTION_TARGET, TargetContractRejected, approved_target
from .development_bootstrap import (
    BootstrapPurpose,
    resolve_bootstrap_authority,
)
from .development_migration_authority import (
    ControlledDevelopmentMigrationAuthority,
    DevelopmentMigrationRejected,
    validate_requested_target,
)

HOST = PRODUCTION_TARGET.host
PROJECT = PRODUCTION_TARGET.project_ref
CA_SHA = PRODUCTION_TARGET.ca_sha256


class TransportRejected(ValueError):
    """Safe migration transport rejection without supplied configuration."""


def validate_target(secret, contract=PRODUCTION_TARGET):
    try:
        validator = getattr(contract, "validate", None) or getattr(contract, "validate_identity")
        validator()
        parsed = urlsplit(secret)
        if not (parsed.scheme in ("postgres", "postgresql")
                and parsed.hostname == contract.host
                and parsed.port == contract.port
                and parsed.path == "/" + contract.database
                and not parsed.query and not parsed.fragment
                and unquote(parsed.username or "") == contract.migration_role + "." + contract.project_ref
                and bool(parsed.password)):
            raise ValueError
    except Exception:
        raise TransportRejected("MIGRATION_TRANSPORT_REJECTED") from None


def connection_arguments(settings, *, authority=None):
    try:
        if authority is not None:
            if (settings.environment != "development" or
                    type(authority) is not ControlledDevelopmentMigrationAuthority):
                raise DevelopmentMigrationRejected("CONTROLLED_DEVELOPMENT_TRANSPORT_REJECTED")
            validate_requested_target(authority, authority.target_revision)
            contract = authority.target_identity
            validate_target(settings.database_url.get_secret_value(), contract)
        elif (settings.environment == "development" and
                getattr(settings, "migration_purpose", "standard") == "development_bootstrap"):
            authority = resolve_bootstrap_authority(
                settings.environment, settings.database_target_contract,
                BootstrapPurpose.MIGRATE_TO_0001)
            contract = authority.target
        else:
            contract = approved_target(settings.environment, settings.database_target_contract)
        if authority is None:
            validate_target(settings.database_url.get_secret_value(), contract)
    except Exception:
        raise TransportRejected("MIGRATION_TRANSPORT_REJECTED") from None
    try:
        if not settings.database_ca_file:
            raise ValueError
        # Share the exact certificate pinning and mandatory hostname-verifying
        # CERT_REQUIRED context implementation used by the runtime contract.
        context = runtime_transport.pinned_context(
            Path(settings.database_ca_file).read_text(encoding="ascii"), contract)
        return {"ssl": context, "timeout": settings.database_timeout_seconds,
                "target_session_attrs": "any"}
    except Exception:
        raise TransportRejected("MIGRATION_TRANSPORT_REJECTED") from None
