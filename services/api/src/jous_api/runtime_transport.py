"""Mandatory production transport. No credential acquisition or network I/O."""
import base64
import hashlib
import re
import ssl
from pathlib import Path
from urllib.parse import urlsplit, unquote

from .database_target import PRODUCTION_TARGET, TargetContractRejected, approved_target

HOST = PRODUCTION_TARGET.host
PROJECT = PRODUCTION_TARGET.project_ref
CA_SHA = PRODUCTION_TARGET.ca_sha256


class TransportRejected(ValueError):
    pass


def require(value):
    if not value:
        raise TransportRejected('RUNTIME_TRANSPORT_REJECTED')


def pinned_context(pem, contract=PRODUCTION_TARGET):
    try:
        require(type(pem) is str and re.fullmatch(
            r'\s*-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n\t ]+\r?\n-----END CERTIFICATE-----\s*', pem))
        payload = re.search(r'-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----', pem, re.S).group(1)
        compact = re.sub(r'[\r\n\t ]', '', payload)
        der = base64.b64decode(compact, validate=True)
        require(base64.b64encode(der).decode('ascii') == compact)
        require(hashlib.sha256(der).hexdigest() == contract.ca_sha256)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=der)
        validate_context(context, der, contract)
        return context
    except Exception:
        raise TransportRejected('RUNTIME_TRANSPORT_REJECTED') from None


def validate_context(context, der, contract=PRODUCTION_TARGET):
    require(isinstance(context, ssl.SSLContext) and
            context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname and
            context.get_ca_certs(binary_form=True) == [der] and
            hashlib.sha256(der).hexdigest() == contract.ca_sha256)


def validate_target(secret, contract=PRODUCTION_TARGET):
    try:
        parsed = urlsplit(secret)
        contract.validate()
        require(parsed.scheme in ('postgres', 'postgresql') and parsed.hostname == contract.host and
                parsed.port == contract.port and parsed.path == '/' + contract.database and
                not parsed.query and not parsed.fragment and
                unquote(parsed.username or '') == contract.runtime_role + '.' + contract.project_ref and
                bool(parsed.password))
    except Exception:
        raise TransportRejected('RUNTIME_TRANSPORT_REJECTED') from None


def connection_arguments(settings):
    try:
        contract = approved_target(settings.environment, settings.database_target_contract)
        validate_target(settings.database_url.get_secret_value(), contract)
    except TargetContractRejected:
        raise TransportRejected('RUNTIME_TRANSPORT_REJECTED') from None
    try:
        require(settings.database_ca_file is not None)
        context = pinned_context(Path(settings.database_ca_file).read_text(encoding='ascii'), contract)
    except Exception:
        raise TransportRejected('RUNTIME_TRANSPORT_REJECTED') from None
    return {'ssl': context, 'timeout': settings.database_timeout_seconds,
            'target_session_attrs': 'any'}
