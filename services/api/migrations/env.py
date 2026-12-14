"""Asyncpg migrations through Jous settings; offline SQL requires no credentials."""

import asyncio
import os
import re
import sys

from alembic import context

from jous_api.config import ConfigurationError, load_migration_settings
from jous_api.database import Database
from jous_api.development_bootstrap import (
    authorize_checkpoint_verification,
    authorize_migration,
    resolve_alembic_authority,
)
from jous_api.development_migration_authority import (
    ControlledDevelopmentMigrationAuthority,
    DevelopmentMigrationRejected,
    validate_authority as validate_controlled_development_authority,
)
from jous_api.models import Base
from jous_api import task_models  # explicitly register only approved additive tables
from jous_api import usage_event_models  # V1.4B UsageEvent table metadata
from jous_api import economic_models  # V1.4C immutable receipt and ledger metadata


_FAILURE_STAGE = "SETTINGS"
_SAFE_STAGES = {
    "SETTINGS", "DATABASE_CONSTRUCTION", "CONNECTION",
    "ALEMBIC_MIGRATION", "CLEANUP",
}
_SQLSTATE_PATTERN = re.compile(r"[0-9A-Z]{5}\Z")
_URI_PATTERN = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\]\[()<>]+", re.IGNORECASE)
_SENSITIVE_KV_PATTERN = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|"
    r"username|user|dsn|database[_-]?url|database|host|port|dbname|"
    r"sslmode|sslrootcert|application[_-]?name|options|passfile)\s*[:=]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_QUOTED_FRAGMENT_PATTERN = re.compile(r"(['\"]).*?\1")
_SQL_STATEMENT_PATTERN = re.compile(
    r"(?i)\b(select|insert|update|delete|truncate|create|alter|drop|grant|"
    r"revoke|execute|set\s+(?:local|session))\b"
)


def _exception_chain(candidate):
    """Yield exception objects without rendering them or their arguments."""
    pending = [candidate]
    seen = set()
    while pending:
        current = pending.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        for attribute in ("__cause__", "__context__", "orig"):
            try:
                nested = getattr(current, attribute, None)
            except Exception:
                nested = None
            if isinstance(nested, BaseException):
                pending.append(nested)


def _sanitized_primary_message(candidate):
    for current in _exception_chain(candidate):
        try:
            diagnostic = getattr(current, "diag", None)
            message = getattr(diagnostic, "message_primary", None)
        except Exception:
            continue
        if not isinstance(message, str):
            continue

        message = re.sub(r"[\x00-\x1f\x7f]+", " ", message)
        message = _URI_PATTERN.sub("[REDACTED_URI]", message)
        message = _SENSITIVE_KV_PATTERN.sub(r"\1=[REDACTED]", message)
        # PostgreSQL often quotes the token near a syntax error. Do not emit
        # quoted fragments, which could otherwise reproduce part of the SQL.
        message = _QUOTED_FRAGMENT_PATTERN.sub("[REDACTED]", message)
        if _URI_PATTERN.search(message) or _SENSITIVE_KV_PATTERN.search(message):
            return "UNAVAILABLE"
        if _SQL_STATEMENT_PATTERN.search(message):
            return "UNAVAILABLE"
        message = " ".join(message.split())[:300]
        return message or "UNAVAILABLE"
    return "UNAVAILABLE"


def _safe_sqlstate(candidate):
    for current in _exception_chain(candidate):
        for attribute in ("sqlstate", "pgcode"):
            try:
                value = getattr(current, attribute, None)
            except Exception:
                value = None
            if isinstance(value, str) and _SQLSTATE_PATTERN.fullmatch(value):
                return value
        try:
            diagnostic = getattr(current, "diag", None)
            value = getattr(diagnostic, "sqlstate", None)
        except Exception:
            value = None
        if isinstance(value, str) and _SQLSTATE_PATTERN.fullmatch(value):
            return value
    return "NONE"


def _format_failure_diagnostic(candidate, stage):
    stage = stage if stage in _SAFE_STAGES else "ALEMBIC_MIGRATION"
    class_name = type(candidate).__name__
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", class_name):
        class_name = "Exception"
    return (
        f"MIGRATION_FAILURE_STAGE={stage}\n"
        f"MIGRATION_EXCEPTION_CLASS={class_name}\n"
        f"MIGRATION_SQLSTATE={_safe_sqlstate(candidate)}\n"
        f"MIGRATION_PRIMARY_MESSAGE={_sanitized_primary_message(candidate)}"
    )


def _emit_failure_diagnostic(candidate, stage):
    print(_format_failure_diagnostic(candidate, stage), file=sys.stderr)


def include_name(name, type_, parent_names):
    """Never autogenerate against Supabase-managed or unrelated objects."""
    if type_ == "schema":
        return name in (None, "public")
    if type_ == "table":
        return name in {table.name for table in Base.metadata.tables.values()}
    return True


def run_migrations(connection, *, controlled_authority=None):
    if os.environ.get("JOUS_ENVIRONMENT") == "development":
        command = (context.config.attributes.get("_jous_controlled_development_operation")
                   if controlled_authority is not None else _alembic_command_name())
        revision = context.get_revision_argument()
        current = _current_revision_without_creating_table(connection)
        if controlled_authority is not None:
            validate_controlled_development_authority(
                controlled_authority, environment="development", command=command,
                target=revision, current_revision=current)
        else:
            authority = _development_command_authority(
                os.environ.get("JOUS_ENVIRONMENT"),
                os.environ.get("JOUS_DATABASE_TARGET_CONTRACT"),
                os.environ.get("JOUS_MIGRATION_PURPOSE"), command, revision)
            if command == "upgrade":
                authorize_migration(authority, command=command, revision=revision,
                                    current_revision=current)
            else:
                authorize_checkpoint_verification(authority, command=command,
                    revision=None, current_revision=current)
    caller_transaction = connection.get_transaction() if connection.in_transaction() else None
    if controlled_authority is not None and caller_transaction is None:
        raise DevelopmentMigrationRejected("CALLER_TRANSACTION_REQUIRED")
    context.configure(connection=connection, target_metadata=Base.metadata,
                      include_schemas=True, include_name=include_name,
                      version_table_schema="public", compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
    if controlled_authority is not None and (
            not connection.in_transaction() or connection.get_transaction() is not caller_transaction):
        raise DevelopmentMigrationRejected("CALLER_TRANSACTION_OWNERSHIP_LOST")


def _alembic_command_name():
    options = getattr(context.config, "cmd_opts", None)
    command = getattr(options, "cmd", None)
    if isinstance(command, tuple) and command:
        command = command[0]
    return getattr(command, "__name__", None)


def _development_command_authority(environment, target_configuration, purpose,
                                    command, revision):
    return resolve_alembic_authority(environment, target_configuration, purpose,
        command=command, revision=revision)


def _current_revision_without_creating_table(connection):
    present = connection.exec_driver_sql(
        "SELECT pg_catalog.to_regclass('public.alembic_version') IS NOT NULL").scalar_one()
    if not present:
        return None
    revisions = list(connection.exec_driver_sql(
        "SELECT version_num FROM public.alembic_version").scalars())
    if len(revisions) != 1:
        return "UNEXPECTED_REVISION_STATE"
    return revisions[0]


async def run_online():
    global _FAILURE_STAGE
    _FAILURE_STAGE = "SETTINGS"
    environment = os.environ.get("JOUS_ENVIRONMENT")
    if environment == "development":
        command = _alembic_command_name()
        revision = context.get_revision_argument()
        authority = _development_command_authority(environment,
            os.environ.get("JOUS_DATABASE_TARGET_CONTRACT"),
            os.environ.get("JOUS_MIGRATION_PURPOSE"), command, revision)
        if command == "upgrade":
            authorize_migration(authority, command=command, revision=revision,
                                current_revision=None)
    settings = load_migration_settings()
    _FAILURE_STAGE = "DATABASE_CONSTRUCTION"
    database = Database(settings)
    if database.engine is None:
        raise ConfigurationError("Migrations require JOUS_MIGRATION_DATABASE_URL")
    try:
        _FAILURE_STAGE = "CONNECTION"
        async with database.engine.connect() as connection:
            _FAILURE_STAGE = "ALEMBIC_MIGRATION"
            await connection.run_sync(run_migrations)
    finally:
        if sys.exc_info()[0] is None:
            _FAILURE_STAGE = "CLEANUP"
        await database.dispose()


def main():
    if context.is_offline_mode():
        if os.environ.get("JOUS_ENVIRONMENT") == "development":
            command = _alembic_command_name()
            revision = context.get_revision_argument()
            authority = _development_command_authority(
                os.environ.get("JOUS_ENVIRONMENT"),
                os.environ.get("JOUS_DATABASE_TARGET_CONTRACT"),
                os.environ.get("JOUS_MIGRATION_PURPOSE"), command, revision)
            authorize_migration(authority, command=command,
                revision=revision, current_revision=None)
        context.configure(dialect_name="postgresql", literal_binds=True,
                          target_metadata=Base.metadata, version_table_schema="public")
        with context.begin_transaction():
            context.run_migrations()
    elif context.config.attributes.get("connection") is not None:
        if os.environ.get("JOUS_ENVIRONMENT") == "development":
            injected = context.config.attributes["connection"]
            authority = context.config.attributes.get("_jous_controlled_development_authority")
            if type(authority) is not ControlledDevelopmentMigrationAuthority:
                raise RuntimeError("DEVELOPMENT_CONNECTION_INJECTION_REJECTED")
            if not injected.in_transaction():
                raise RuntimeError("DEVELOPMENT_CALLER_TRANSACTION_REQUIRED")
            run_migrations(injected, controlled_authority=authority)
        else:
            if context.config.attributes.get("_jous_controlled_development_authority") is not None:
                raise RuntimeError("CONTROLLED_DEVELOPMENT_AUTHORITY_ENVIRONMENT_MISMATCH")
            run_migrations(context.config.attributes["connection"])
    else:
        # Migration failures must not print driver exceptions containing secrets.
        try:
            asyncio.run(run_online())
        except ConfigurationError:
            raise
        except Exception as exc:
            _emit_failure_diagnostic(exc, _FAILURE_STAGE)
            raise RuntimeError("Jous migration failed; inspect target and configuration securely") from None


if __name__ in {"env_py", "__main__"}:
    main()
