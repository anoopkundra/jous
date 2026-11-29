"""Dedicated transport validation for the economic processor connection."""
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import runtime_transport
from .database_target import TargetContractRejected, approved_target, is_loopback_host


class TransportRejected(ValueError):
    pass


def validate_target(secret, *, environment, target_contract=None):
    try:
        parsed = urlsplit(secret)
        username = unquote(parsed.username or "")
        if environment == "test" or (environment == "development" and is_loopback_host(parsed.hostname)):
            valid = (parsed.scheme in ("postgres", "postgresql")
                     and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                     and username == "jous_economic_processor" and bool(parsed.password)
                     and bool(parsed.path.strip("/")) and not parsed.query and not parsed.fragment
                     and 1 <= (parsed.port or 5432) <= 65535)
        else:
            contract = approved_target(environment, target_contract)
            expected_user = contract.economic_processor_role + "." + contract.project_ref
            valid = (parsed.scheme in ("postgres", "postgresql")
                     and parsed.hostname == contract.host and parsed.port == contract.port
                     and parsed.path == "/" + contract.database and username == expected_user
                     and bool(parsed.password) and not parsed.query and not parsed.fragment)
        if not valid:
            raise ValueError
    except TargetContractRejected:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED") from None
    except Exception:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED") from None


def connection_arguments(settings):
    secret = settings.economic_processor_database_url.get_secret_value()
    validate_target(secret, environment=settings.environment,
                    target_contract=settings.database_target_contract)
    if settings.environment == "test" or (
            settings.environment == "development" and
            is_loopback_host(urlsplit(secret).hostname)):
        return {"timeout": settings.database_timeout_seconds,
                "target_session_attrs": "any"}
    if settings.database_ca_file is None:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED")
    try:
        context = runtime_transport.pinned_context(
            Path(settings.database_ca_file).read_text(encoding="ascii"),
            approved_target(settings.environment, settings.database_target_contract),
        )
    except Exception:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED") from None
    return {"ssl": context, "timeout": settings.database_timeout_seconds,
            "target_session_attrs": "any"}
