"""Provider-neutral secret storage boundary for customer-owned credentials.

The public provider-connection service depends on this interface, never on a
cloud SDK. Resolve is intentionally absent from this lifecycle-only milestone.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import timezone
from typing import Protocol
from uuid import UUID


class CredentialAuthorityUnavailable(RuntimeError):
    """Safe error: never contains a credential, cloud response, or resource name."""


class CredentialAuthority(Protocol):
    async def store(self, secret_handle: UUID, secret_value: str) -> int: ...
    async def replace(self, secret_handle: UUID, secret_value: str) -> int: ...
    async def retire(self, secret_handle: UUID, credential_version: int) -> None: ...
    async def revoke(self, secret_handle: UUID, credential_version: int) -> None: ...


@dataclass(frozen=True)
class CredentialMutation:
    """A transient secret-bearing value; repr and str never include its value."""
    secret_handle: UUID
    secret_value: str = field(repr=False)

    def __repr__(self) -> str:
        return f"CredentialMutation(secret_handle={self.secret_handle!r}, secret_value=<redacted>)"


class UnconfiguredCredentialAuthority:
    async def store(self, secret_handle: UUID, secret_value: str) -> int:
        raise CredentialAuthorityUnavailable("Credential authority unavailable")

    async def replace(self, secret_handle: UUID, secret_value: str) -> int:
        raise CredentialAuthorityUnavailable("Credential authority unavailable")

    async def retire(self, secret_handle: UUID, credential_version: int) -> None:
        raise CredentialAuthorityUnavailable("Credential authority unavailable")

    async def revoke(self, secret_handle: UUID, credential_version: int) -> None:
        raise CredentialAuthorityUnavailable("Credential authority unavailable")

    async def resolve_openai_responses_version(self, authorization, secret_handle, *, now):
        raise CredentialAuthorityUnavailable("Credential authority unavailable")

    async def resolve_openai_input_count_version(self, authorization, secret_handle, *, now):
        raise CredentialAuthorityUnavailable("Credential authority unavailable")


class GoogleSecretManagerAuthority:
    """Google Secret Manager adapter; ADC/workload identity, never key files.

    A Jous random handle names one secret within the configured Jous project.
    The cloud resource name is computed transiently and never persisted or
    returned. The client may be injected for offline tests.
    """
    _PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")

    def __init__(self, project_id: str, client=None):
        if not isinstance(project_id, str) or not self._PROJECT.fullmatch(project_id):
            raise ValueError("Invalid credential authority configuration")
        if client is None:
            try:
                from google.cloud import secretmanager
                client = secretmanager.SecretManagerServiceClient()
            except Exception:
                raise CredentialAuthorityUnavailable("Credential authority unavailable") from None
        self._project_id = project_id
        self._client = client

    def _secret_name(self, handle: UUID) -> str:
        return f"projects/{self._project_id}/secrets/jous-provider-{handle.hex}"

    @staticmethod
    def _version_number(response) -> int:
        name = getattr(response, "name", "")
        match = re.search(r"/versions/([1-9][0-9]*)\Z", name) if isinstance(name, str) else None
        if not match:
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        return int(match.group(1))

    async def store(self, secret_handle: UUID, secret_value: str) -> int:
        if not isinstance(secret_handle, UUID) or not isinstance(secret_value, str):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            name = self._secret_name(secret_handle)
            await asyncio.to_thread(self._client.create_secret, request={
                "parent": f"projects/{self._project_id}",
                "secret_id": f"jous-provider-{secret_handle.hex}",
                "secret": {"replication": {"automatic": {}}},
            })
            try:
                result = await asyncio.to_thread(self._client.add_secret_version, request={
                    "parent": name, "payload": {"data": secret_value.encode("utf-8")},
                })
            except Exception:
                # Best-effort cleanup; the generic error below remains secret-free.
                try:
                    await asyncio.to_thread(self._client.delete_secret, request={"name": name})
                except Exception:
                    pass
                raise
            return self._version_number(result)
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None

    async def replace(self, secret_handle: UUID, secret_value: str) -> int:
        if not isinstance(secret_handle, UUID) or not isinstance(secret_value, str):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            result = await asyncio.to_thread(self._client.add_secret_version, request={
                "parent": self._secret_name(secret_handle),
                "payload": {"data": secret_value.encode("utf-8")},
            })
            return self._version_number(result)
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None

    async def retire(self, secret_handle: UUID, credential_version: int) -> None:
        await self._disable(secret_handle, credential_version)

    async def revoke(self, secret_handle: UUID, credential_version: int) -> None:
        await self._disable(secret_handle, credential_version)

    async def resolve_openai_responses_version(self, authorization, secret_handle: UUID, *, now):
        """Resolve only the exact version for a short-lived Responses capability."""
        from .openai_responses_credentials import OpenAIResponsesExecutionAuthorization
        if (not isinstance(authorization, OpenAIResponsesExecutionAuthorization)
                or not authorization.active(now) or not isinstance(secret_handle, UUID)
                or authorization.operation != "OPENAI_RESPONSES_EXECUTION"):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            response = await asyncio.to_thread(self._client.access_secret_version, request={
                "name": f"{self._secret_name(secret_handle)}/versions/{authorization.credential_version}",
            })
            data = response.payload.data
            if not isinstance(data, bytes):
                raise ValueError()
            value = data.decode("utf-8")
            if not value or len(value) > 4096:
                raise ValueError()
            return value
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None

    async def resolve_openai_input_count_version(self, authorization, secret_handle: UUID, *, now):
        from .openai_input_count import OpenAIInputCountPreflight, OPENAI_COUNT_OPERATION
        if (not isinstance(authorization, OpenAIInputCountPreflight)
                or authorization.operation != OPENAI_COUNT_OPERATION
                or now.tzinfo is None or now.astimezone(timezone.utc) >= authorization.expires_at
                or not isinstance(secret_handle, UUID)):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            response = await asyncio.to_thread(self._client.access_secret_version, request={
                "name": f"{self._secret_name(secret_handle)}/versions/{authorization.credential_version}",
            })
            data = response.payload.data
            if not isinstance(data, bytes):
                raise ValueError()
            value = data.decode("utf-8")
            if not value or len(value) > 4096:
                raise ValueError()
            return value
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None

    async def _disable(self, secret_handle: UUID, credential_version: int) -> None:
        if (not isinstance(secret_handle, UUID) or isinstance(credential_version, bool)
                or not isinstance(credential_version, int) or credential_version < 1):
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        try:
            await asyncio.to_thread(self._client.disable_secret_version, request={
                "name": f"{self._secret_name(secret_handle)}/versions/{credential_version}",
            })
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None
