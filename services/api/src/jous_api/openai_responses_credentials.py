"""Purpose-bound, server-internal credential resolution for one OpenAI call."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from uuid import UUID

from jous_supply.contracts import ResolvedSupplierCredential

from .credential_authority import CredentialAuthorityUnavailable
from .provider_data_transmission import OPENAI_RESPONSES_EXECUTION

_ROUTE = "openai.gpt-6-2-sol.customer-direct.v1"
_MODEL = "gpt-6.2-sol"
_POLICY = "jous.openai.data-transmission.v1"


@dataclass(frozen=True)
class OpenAIResponsesExecutionAuthorization:
    """Short-lived in-memory capability minted only after CUSTOMER_DIRECT E1C."""
    organization_id: UUID
    task_id: UUID
    dispatch_claim_id: UUID = field(repr=False)
    connection_id: UUID
    provider_id: str
    authorization_type: str
    credential_version: int
    transmission_authorization_id: UUID
    transmission_authorization_version: int
    policy_version: str
    route_id: str
    route_version: int
    model_id: str
    request_sha256: bytes = field(repr=False)
    context_sha256: bytes = field(repr=False)
    admission_evidence_sha256: bytes = field(repr=False)
    credential_authority_ref: str = field(repr=False)
    operation: str = OPENAI_RESPONSES_EXECUTION
    issued_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc), repr=False)
    expires_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(seconds=15))

    def __post_init__(self):
        if (self.provider_id != "openai" or self.authorization_type != "API_KEY"
                or self.route_id != _ROUTE or self.route_version != 1 or self.model_id != _MODEL
                or self.operation != OPENAI_RESPONSES_EXECUTION or self.policy_version != _POLICY
                or type(self.credential_version) is not int or self.credential_version < 1
                or type(self.transmission_authorization_version) is not int
                or self.transmission_authorization_version < 1
                or any(type(value) is not bytes or len(value) != 32 for value in
                       (self.request_sha256, self.context_sha256, self.admission_evidence_sha256))
                or not isinstance(self.credential_authority_ref, str)
                or self.credential_authority_ref !=
                   f"customer-provider-connection:{self.connection_id}:v{self.credential_version}"
                or self.issued_at.tzinfo is None or self.issued_at.utcoffset() is None
                or self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None
                or self.expires_at <= self.issued_at
                or self.expires_at - self.issued_at > timedelta(seconds=15)):
            raise ValueError("OpenAI execution authorization denied")

    def active(self, now: datetime) -> bool:
        return (isinstance(now, datetime) and now.tzinfo is not None
                and self.issued_at <= now.astimezone(timezone.utc) < self.expires_at)

    def __repr__(self):
        return ("OpenAIResponsesExecutionAuthorization(operation='OPENAI_RESPONSES_EXECUTION', "
                f"organization_id={self.organization_id!r}, connection_id={self.connection_id!r}, "
                f"credential_version={self.credential_version}, route_id={self.route_id!r}, "
                "request/context/admission digests=<bound>)")


class OpenAIResponsesSecretAuthority(Protocol):
    async def resolve_openai_responses_version(
        self, authorization: OpenAIResponsesExecutionAuthorization, secret_handle: UUID,
        *, now: datetime,
    ) -> str: ...


class OpenAIResponsesCredentialResolver:
    """Resolve one exact version after E1C; this is not a generic resolver."""
    def __init__(self, authority: OpenAIResponsesSecretAuthority, *, clock=lambda: datetime.now(timezone.utc)):
        self._authority, self._clock = authority, clock

    async def resolve_for_openai_responses(self, authorization: OpenAIResponsesExecutionAuthorization,
                                           connection: Any) -> ResolvedSupplierCredential:
        now = self._clock()
        if (not isinstance(authorization, OpenAIResponsesExecutionAuthorization)
                or not authorization.active(now)
                or getattr(connection, "id", None) != authorization.connection_id
                or getattr(connection, "organization_id", None) != authorization.organization_id
                or getattr(connection, "provider_id", None) != "openai"
                or getattr(connection, "authorization_type", None) != "API_KEY"
                or getattr(connection, "status", None) != "ACTIVE"
                or getattr(connection, "credential_version", None) != authorization.credential_version
                or not isinstance(getattr(connection, "secret_handle", None), UUID)):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            secret = await self._authority.resolve_openai_responses_version(
                authorization, connection.secret_handle, now=now)
            return ResolvedSupplierCredential(authorization.credential_authority_ref,
                                               "openai", "openai", secret)
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None


class OpenAIInputCountCredentialResolver:
    """Purpose-specific exact-version bridge for the existing count operation."""
    def __init__(self, authority):
        self._authority = authority

    async def resolve_for_openai_input_count(self, authorization, *, connection, now):
        from .openai_input_count import OpenAIInputCountPreflight, OPENAI_COUNT_OPERATION
        if (not isinstance(authorization, OpenAIInputCountPreflight)
                or authorization.operation != OPENAI_COUNT_OPERATION
                or authorization.provider_id != "openai"
                or authorization.authorization_type != "API_KEY"
                or authorization.connection_id != getattr(connection, "id", None)
                or authorization.organization_id != getattr(connection, "organization_id", None)
                or authorization.credential_version != getattr(connection, "credential_version", None)
                or getattr(connection, "status", None) != "ACTIVE"
                or not isinstance(getattr(connection, "secret_handle", None), UUID)
                or now.tzinfo is None or now.astimezone(timezone.utc) >= authorization.expires_at):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            return await self._authority.resolve_openai_input_count_version(
                authorization, connection.secret_handle, now=now)
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None
