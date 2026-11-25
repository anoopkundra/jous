"""Dedicated transport validation for the economic processor connection."""
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import runtime_transport


class TransportRejected(ValueError):
    pass


def validate_target(secret, *, environment):
    try:
        parsed = urlsplit(secret)
        username = unquote(parsed.username or "")
        if environment == "production":
            expected_user = "jous_economic_processor." + runtime_transport.PROJECT
            valid = (parsed.scheme in ("postgres", "postgresql")
                     and parsed.hostname == runtime_transport.HOST and parsed.port == 5432
                     and parsed.path == "/postgres" and username == expected_user
                     and bool(parsed.password) and not parsed.query and not parsed.fragment)
        else:
            valid = (parsed.scheme in ("postgres", "postgresql")
                     and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                     and username == "jous_economic_processor" and bool(parsed.password)
                     and bool(parsed.path.strip("/")) and not parsed.query and not parsed.fragment
                     and 1 <= (parsed.port or 5432) <= 65535)
        if not valid:
            raise ValueError
    except Exception:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED") from None


def connection_arguments(settings):
    secret = settings.economic_processor_database_url.get_secret_value()
    validate_target(secret, environment=settings.environment)
    if settings.environment != "production":
        return {"timeout": settings.database_timeout_seconds,
                "target_session_attrs": "any"}
    if settings.database_ca_file is None:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED")
    try:
        context = runtime_transport.pinned_context(
            Path(settings.database_ca_file).read_text(encoding="ascii")
        )
    except Exception:
        raise TransportRejected("ECONOMIC_PROCESSOR_TRANSPORT_REJECTED") from None
    return {"ssl": context, "timeout": settings.database_timeout_seconds,
            "target_session_attrs": "any"}
