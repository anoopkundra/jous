"""Purpose-bound OpenAI input counting and admission evidence contracts.

Input counting is a distinct preflight operation. Responses execution uses a
separate adapter and separate transmission/credential authorization.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from uuid import UUID

from .admission_authority import ContextAdmission, EconomicQuantity
from .task_context import canonical

OPENAI_COUNT_OPERATION = "OPENAI_INPUT_COUNT"
OPENAI_AUTHORITY_TYPE = "PROVIDER_COUNT"
OPENAI_AUTHORITY_ID = "openai_responses_input_count"
OPENAI_AUTHORITY_VERSION = 1
OPENAI_COUNT_METHOD = "OPENAI_RESPONSES_INPUT_COUNT_V1"
OPENAI_COUNT_URL = "https://api.openai.com/v1/responses/input_tokens"
MAX_REQUEST_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 4096
PREFLIGHT_TTL = timedelta(seconds=30)


@dataclass(frozen=True)
class OpenAIResponsesTextRequest:
    """One server-created payload shared by count and future response calls."""
    model_id: str
    system: str = field(repr=False)
    user: str = field(repr=False)
    max_output_tokens: int
    request_format_id: str = "responses-system-user-text-v1"

    def __post_init__(self):
        if (not isinstance(self.model_id, str) or not self.model_id.strip()
                or len(self.model_id) > 128 or any(ord(c) < 32 for c in self.model_id)):
            raise ValueError("Invalid OpenAI request model")
        if (not isinstance(self.system, str) or not isinstance(self.user, str)
                or "\x00" in self.system or "\x00" in self.user
                or len(self.system.encode("utf-8")) + len(self.user.encode("utf-8")) > 48 * 1024):
            raise ValueError("Invalid OpenAI request input")
        if type(self.max_output_tokens) is not int or not 1 <= self.max_output_tokens <= 32768:
            raise ValueError("Invalid OpenAI output allowance")
        if self.request_format_id != "responses-system-user-text-v1":
            raise ValueError("Unsupported OpenAI request format")

    def payload(self) -> dict[str, Any]:
        """Documented input-count body; output allowance is bound separately."""
        return {
            "model": self.model_id,
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": self.system}]},
                {"role": "user", "content": [{"type": "input_text", "text": self.user}]},
            ],
        }

    def responses_payload(self) -> dict[str, Any]:
        """Future Responses body reuses byte-identical model/input values."""
        return {**self.payload(), "max_output_tokens": self.max_output_tokens,
                "stream": False, "store": False}

    def canonical_bytes(self) -> bytes:
        body = canonical(self.payload())
        if len(body) > MAX_REQUEST_BYTES:
            raise ValueError("OpenAI count request exceeds limit")
        return body

    @property
    def request_sha256(self) -> bytes:
        return hashlib.sha256(self.canonical_bytes()).digest()


@dataclass(frozen=True)
class OpenAIInputCountRoute:
    """Server-owned qualification target; distinct logical and provider model IDs."""
    route_id: str
    route_version: int
    logical_capability: str
    logical_model_id: str
    provider_model_id: str
    logical_model_version: int
    provider_id: str
    request_format_id: str
    admission_version: str
    context_capacity: int
    output_allowance: int = 1024

    def __post_init__(self):
        if (self.provider_id != "openai" or not self.route_id
                or not self.logical_capability or not self.logical_model_id
                or not self.provider_model_id
                or self.request_format_id != "responses-system-user-text-v1"
                or type(self.route_version) is not int or self.route_version < 1
                or type(self.logical_model_version) is not int or self.logical_model_version < 1
                or type(self.context_capacity) is not int or self.context_capacity < 1):
            raise ValueError("Invalid OpenAI admission target")
        if type(self.output_allowance) is not int or not 1 <= self.output_allowance < self.context_capacity:
            raise ValueError("Invalid OpenAI admission target")

    @property
    def maximum_input_count(self) -> int:
        return self.context_capacity - self.output_allowance


@dataclass(frozen=True)
class OpenAIInputCountPreflight:
    """Short-lived internal capability. It cannot authorize inference."""
    organization_id: UUID
    connection_id: UUID
    transmission_authorization_id: UUID
    transmission_authorization_version: int
    transmission_policy_version: str
    provider_id: str
    authorization_type: str
    credential_version: int
    model_id: str
    route_id: str
    route_version: int
    logical_capability: str
    logical_model_id: str
    provider_model_id: str
    logical_model_version: int
    admission_version: str
    request_format_id: str
    max_output_tokens: int
    context_capacity: int
    request_sha256: bytes
    context_sha256: bytes
    operation: str
    expires_at: datetime
    _signature: bytes = field(repr=False)

    def __repr__(self):
        return ("OpenAIInputCountPreflight(operation='OPENAI_INPUT_COUNT', "
                f"organization_id={self.organization_id!r}, connection_id={self.connection_id!r}, "
                f"credential_version={self.credential_version}, model_id={self.model_id!r}, "
                "request_sha256=<bound>, context_sha256=<bound>, expires_at=<bounded>)")


class OpenAIInputCountPreflightAuthorizer:
    """Issues/verifies process-local MAC-bound count-only authorization."""
    def __init__(self, signing_key: bytes):
        if not isinstance(signing_key, bytes) or len(signing_key) < 32:
            raise ValueError("Invalid preflight authority configuration")
        self._key = signing_key

    @staticmethod
    def _payload(org_id, connection, request, route, transmission_authorization,
                 context_sha256, expires_at):
        return canonical({
            "organization_id": str(org_id), "connection_id": str(connection.id),
            "transmission_authorization_id": str(transmission_authorization.id),
            "transmission_authorization_version": transmission_authorization.authorization_version,
            "transmission_policy_version": transmission_authorization.policy_version,
            "transmission_purposes": sorted(transmission_authorization.purposes),
            "provider_id": connection.provider_id, "authorization_type": connection.authorization_type,
            "credential_version": connection.credential_version, "model_id": request.model_id,
            "logical_model_id": route.logical_model_id,
            "provider_model_id": route.provider_model_id,
            "route_id": route.route_id, "route_version": route.route_version,
            "logical_capability": route.logical_capability,
            "logical_model_version": route.logical_model_version,
            "admission_version": route.admission_version,
            "request_format_id": route.request_format_id,
            "max_output_tokens": request.max_output_tokens,
            "context_capacity": route.context_capacity, "output_allowance": route.output_allowance,
            "request_sha256": request.request_sha256.hex(), "context_sha256": context_sha256.hex(),
            "operation": OPENAI_COUNT_OPERATION, "expires_at": expires_at.isoformat(),
        })

    def issue(self, *, organization_id: UUID, connection: Any, request: OpenAIResponsesTextRequest,
              route: OpenAIInputCountRoute, transmission_authorization: Any,
              context_sha256: bytes, now: datetime) -> OpenAIInputCountPreflight:
        from .provider_data_transmission import require_transmission_authorization
        try:
            require_transmission_authorization(transmission_authorization,
                organization_id=organization_id, connection=connection,
                purpose="OPENAI_INPUT_COUNT")
        except ValueError:
            raise ValueError("OpenAI input-count preflight denied") from None
        if (type(organization_id) is not UUID or type(getattr(connection, "organization_id", None)) is not UUID
                or connection.organization_id != organization_id or connection.provider_id != "openai"
                or connection.authorization_type != "API_KEY" or connection.status != "ACTIVE"
                or type(connection.credential_version) is not int or connection.credential_version < 1
                or route.provider_id != connection.provider_id or request.model_id != route.provider_model_id
                or request.max_output_tokens != route.output_allowance
                or request.request_format_id != route.request_format_id
                or type(context_sha256) is not bytes or len(context_sha256) != 32
                or now.tzinfo is None):
            raise ValueError("OpenAI input-count preflight denied")
        expiry = now.astimezone(timezone.utc) + PREFLIGHT_TTL
        payload = self._payload(organization_id, connection, request, route,
                                transmission_authorization, context_sha256, expiry)
        signature = hmac.new(self._key, payload, hashlib.sha256).digest()
        return OpenAIInputCountPreflight(
            organization_id, connection.id, transmission_authorization.id,
            transmission_authorization.authorization_version, transmission_authorization.policy_version,
            connection.provider_id, connection.authorization_type,
            connection.credential_version, request.model_id, route.route_id, route.route_version,
            route.logical_capability, route.logical_model_id, route.provider_model_id,
            route.logical_model_version, route.admission_version,
            route.request_format_id, request.max_output_tokens, route.context_capacity,
            request.request_sha256,
            context_sha256, OPENAI_COUNT_OPERATION, expiry, signature)

    def verify(self, grant: OpenAIInputCountPreflight, *, organization_id: UUID,
               connection: Any, request: OpenAIResponsesTextRequest,
               transmission_authorization: Any,
               route: OpenAIInputCountRoute, context_sha256: bytes, now: datetime) -> None:
        from .provider_data_transmission import require_transmission_authorization
        try:
            require_transmission_authorization(transmission_authorization,
                organization_id=organization_id, connection=connection,
                purpose="OPENAI_INPUT_COUNT")
        except ValueError:
            raise ValueError("OpenAI input-count preflight denied") from None
        if (not isinstance(grant, OpenAIInputCountPreflight) or now.tzinfo is None
                or now.astimezone(timezone.utc) >= grant.expires_at
                or grant.operation != OPENAI_COUNT_OPERATION
                or grant.organization_id != organization_id
                or grant.connection_id != getattr(connection, "id", None)
                or grant.transmission_authorization_id != getattr(transmission_authorization, "id", None)
                or grant.transmission_authorization_version != getattr(transmission_authorization, "authorization_version", None)
                or grant.transmission_policy_version != getattr(transmission_authorization, "policy_version", None)
                or grant.provider_id != getattr(connection, "provider_id", None)
                or grant.authorization_type != getattr(connection, "authorization_type", None)
                or grant.credential_version != getattr(connection, "credential_version", None)
                or getattr(connection, "organization_id", None) != organization_id
                or getattr(connection, "provider_id", None) != "openai"
                or getattr(connection, "authorization_type", None) != "API_KEY"
                or getattr(connection, "status", None) != "ACTIVE"
                or grant.model_id != request.model_id or request.model_id != route.provider_model_id
                or grant.route_id != route.route_id or grant.route_version != route.route_version
                or grant.logical_capability != route.logical_capability
                or grant.logical_model_id != route.logical_model_id
                or grant.provider_model_id != route.provider_model_id
                or grant.logical_model_version != route.logical_model_version
                or grant.admission_version != route.admission_version
                or grant.request_format_id != route.request_format_id
                or grant.max_output_tokens != request.max_output_tokens
                or grant.context_capacity != route.context_capacity
                or request.max_output_tokens != route.output_allowance
                or route.provider_id != "openai" or route.request_format_id != request.request_format_id
                or grant.request_sha256 != request.request_sha256
                or grant.context_sha256 != context_sha256):
            raise ValueError("OpenAI input-count preflight denied")
        payload = self._payload(organization_id, connection, request, route,
                                transmission_authorization, context_sha256, grant.expires_at)
        expected = hmac.new(self._key, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(grant._signature, expected):
            raise ValueError("OpenAI input-count preflight denied")


class OpenAIInputCountCredentialResolver(Protocol):
    async def resolve_for_openai_input_count(
        self, authorization: OpenAIInputCountPreflight, *, connection: Any, now: datetime,
    ) -> str: ...


class OpenAIInputCountClient(Protocol):
    async def count(self, request: OpenAIResponsesTextRequest, *, credential: str) -> int: ...


class OpenAIResponsesInputCountHTTPClient:
    """Fixed-origin, bounded HTTPS transport. Tests inject an httpx transport."""
    def __init__(self, *, transport=None, timeout_seconds: float = 10.0):
        if not 0 < timeout_seconds <= 30:
            raise ValueError("Invalid OpenAI count timeout")
        self._transport = transport
        self._timeout = timeout_seconds

    async def count(self, request: OpenAIResponsesTextRequest, *, credential: str) -> int:
        import httpx
        if not isinstance(credential, str) or not credential or len(credential) > 4096:
            raise RuntimeError("OpenAI input count unavailable")
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout, verify=True,
                trust_env=False, follow_redirects=False,
            ) as client:
                async with client.stream(
                    "POST", OPENAI_COUNT_URL,
                    headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
                    content=request.canonical_bytes(),
                ) as response:
                    if response.status_code != 200:
                        raise RuntimeError("OpenAI input count unavailable")
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=1024):
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise RuntimeError("OpenAI input count unavailable")
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate JSON key")
                    result[key] = value
                return result
            parsed = json.loads(bytes(data), object_pairs_hook=unique_pairs)
            if (type(parsed) is not dict or set(parsed) != {"object", "input_tokens"}
                    or parsed.get("object") != "response.input_tokens"
                    or type(parsed.get("input_tokens")) is not int or parsed["input_tokens"] < 0):
                raise RuntimeError("OpenAI input count unavailable")
            return parsed["input_tokens"]
        except Exception:
            raise RuntimeError("OpenAI input count unavailable") from None


@dataclass(frozen=True)
class OpenAIAdmissionResult:
    context_admission: ContextAdmission
    economic_quantity: EconomicQuantity
    generic_evidence: dict[str, Any]
    generic_evidence_sha256: bytes
    persistence_evidence: dict[str, Any]
    count_request: OpenAIResponsesTextRequest = field(repr=False)


def _compatibility(route: OpenAIInputCountRoute) -> dict[str, Any]:
    return {
        "authority_type": OPENAI_AUTHORITY_TYPE,
        "authority_id": OPENAI_AUTHORITY_ID,
        "authority_version": OPENAI_AUTHORITY_VERSION,
        "provider_id": "openai", "logical_capability": route.logical_capability,
        "logical_model_id": route.logical_model_id,
        "provider_model_id": route.provider_model_id,
        "logical_model_version": route.logical_model_version,
        "route_id": route.route_id, "route_version": route.route_version,
        "route_admission_version": route.admission_version,
        "request_format_id": route.request_format_id,
        "context_capacity": route.context_capacity,
        "output_allowance": route.output_allowance,
    }


def _compatibility_id(route: OpenAIInputCountRoute) -> str:
    return hashlib.sha256(canonical(_compatibility(route))).hexdigest()


def _evidence(*, request: OpenAIResponsesTextRequest, route: OpenAIInputCountRoute,
              context_sha256: bytes, grant: OpenAIInputCountPreflight, count: int) -> dict[str, Any]:
    request_digest = request.request_sha256.hex()
    payload = {
        "schema_version": 1,
        "authority_type": OPENAI_AUTHORITY_TYPE,
        "authority_id": OPENAI_AUTHORITY_ID,
        "authority_version": OPENAI_AUTHORITY_VERSION,
        "compatibility": _compatibility(route),
        "context_sha256": context_sha256.hex(),
        "request_context_sha256": hashlib.sha256(canonical({"system": request.system, "user": request.user})).hexdigest(),
        "context_bound": {
            "value": count, "unit": "input_tokens",
            "output_allowance": request.max_output_tokens,
            "context_capacity": route.context_capacity,
        },
        "economic_quantity": {"value": count, "unit": "input_tokens",
                              "authority_id": OPENAI_AUTHORITY_ID,
                              "authority_version": OPENAI_AUTHORITY_VERSION, "status": "VERIFIED"},
        "evidence_provenance": {
            "operation": OPENAI_COUNT_OPERATION,
            "response_object": "response.input_tokens", "provider_count": count,
            "provider_id": grant.provider_id, "authorization_type": grant.authorization_type,
            "connection_id": str(grant.connection_id),
            "credential_version": grant.credential_version,
            "transmission_authorization_id": str(grant.transmission_authorization_id),
            "transmission_authorization_version": grant.transmission_authorization_version,
            "transmission_policy_version": grant.transmission_policy_version,
            "model_id": grant.model_id, "request_sha256": request_digest,
            "preflight_authorization_sha256": hashlib.sha256(grant._signature).hexdigest(),
            "preflight_expires_at": grant.expires_at.isoformat(),
            "verification_status": "VERIFIED",
            "output_allowance": request.max_output_tokens,
            "context_capacity": route.context_capacity,
        },
    }
    payload["evidence_sha256"] = hashlib.sha256(canonical(payload)).hexdigest()
    return payload


class OpenAIInputCountAdmissionAuthority:
    """Counts only after a matching count-only capability and exact credential."""
    authority_type = OPENAI_AUTHORITY_TYPE
    authority_id = OPENAI_AUTHORITY_ID
    authority_version = OPENAI_AUTHORITY_VERSION

    def __init__(self, *, client: OpenAIInputCountClient,
                 credential_resolver: OpenAIInputCountCredentialResolver,
                 preflight_authorizer: OpenAIInputCountPreflightAuthorizer,
                 clock=lambda: datetime.now(timezone.utc)):
        self._client = client
        self._resolver = credential_resolver
        self._preflight = preflight_authorizer
        self._clock = clock

    async def admit(self, *, organization_id: UUID, connection: Any,
                    authorization: OpenAIInputCountPreflight,
                    transmission_authorization: Any,
                    request: OpenAIResponsesTextRequest, route: OpenAIInputCountRoute,
                    context_sha256: bytes) -> OpenAIAdmissionResult:
        current = self._clock()
        self._preflight.verify(authorization, organization_id=organization_id,
                               connection=connection, request=request,
                               transmission_authorization=transmission_authorization, route=route,
                               context_sha256=context_sha256, now=current)
        try:
            credential = await self._resolver.resolve_for_openai_input_count(
                authorization, connection=connection, now=current)
        except Exception:
            raise RuntimeError("OpenAI input count unavailable") from None
        try:
            current = self._clock()
            revalidate = getattr(self._resolver, "revalidate_openai_input_count", None)
            if revalidate is not None:
                connection, transmission_authorization = await revalidate(
                    authorization, connection=connection,
                    transmission_authorization=transmission_authorization, now=current)
            self._preflight.verify(authorization, organization_id=organization_id,
                                   connection=connection, request=request,
                                   transmission_authorization=transmission_authorization, route=route,
                                   context_sha256=context_sha256, now=current)
            try:
                count = await self._client.count(request, credential=credential)
            except Exception:
                raise RuntimeError("OpenAI input count unavailable") from None
        finally:
            credential = None
        if type(count) is not int or not 0 <= count <= 2_147_483_647:
            raise ValueError("OpenAI input count unavailable")
        if count > route.maximum_input_count:
            raise ValueError("OpenAI request exceeds admitted context")
        evidence = _evidence(request=request, route=route, context_sha256=context_sha256,
                             grant=authorization, count=count)
        digest = bytes.fromhex(evidence["evidence_sha256"])
        admission = ContextAdmission(count, "input_tokens", OPENAI_AUTHORITY_ID,
                                     OPENAI_AUTHORITY_VERSION, "VERIFIED", _compatibility_id(route))
        quantity = EconomicQuantity(count, "input_tokens", OPENAI_AUTHORITY_ID,
                                    OPENAI_AUTHORITY_VERSION, "VERIFIED")
        persistence = {
            "schema_version": 1, "operation": OPENAI_COUNT_OPERATION,
            "model_id": request.model_id, "request_sha256": request.request_sha256.hex(),
            "request_format_id": authorization.request_format_id,
            "context_sha256": context_sha256.hex(), "provider_count": count,
            "response_object": "response.input_tokens",
            "provider_id": authorization.provider_id,
            "authorization_type": authorization.authorization_type,
            "connection_id": str(authorization.connection_id),
            "transmission_authorization_id": str(authorization.transmission_authorization_id),
            "transmission_authorization_version": authorization.transmission_authorization_version,
            "transmission_policy_version": authorization.transmission_policy_version,
            "route_id": authorization.route_id,
            "route_version": authorization.route_version,
            "logical_capability": authorization.logical_capability,
            "logical_model_id": authorization.logical_model_id,
            "provider_model_id": authorization.provider_model_id,
            "credential_version": authorization.credential_version,
            "preflight_expires_at": authorization.expires_at.isoformat(),
            "preflight_authorization_sha256": hashlib.sha256(authorization._signature).hexdigest(),
            "verification_status": "VERIFIED",
            "output_allowance": request.max_output_tokens,
            "context_capacity": route.context_capacity,
        }
        return OpenAIAdmissionResult(admission, quantity, evidence, digest, persistence, request)


def verify_openai_input_count_evidence(*, evidence: Any, request: OpenAIResponsesTextRequest,
                                       route: OpenAIInputCountRoute, context_sha256: bytes,
                                       authorization: OpenAIInputCountPreflight,
                                       preflight_authorizer: OpenAIInputCountPreflightAuthorizer,
                                       transmission_authorization: Any,
                                       connection: Any, organization_id: UUID,
                                       now: datetime) -> dict[str, Any]:
    preflight_authorizer.verify(authorization, organization_id=organization_id,
                                connection=connection, request=request,
                                transmission_authorization=transmission_authorization, route=route,
                                context_sha256=context_sha256, now=now)
    if (type(evidence) is not dict or authorization.operation != OPENAI_COUNT_OPERATION
            or now.tzinfo is None or now.astimezone(timezone.utc) >= authorization.expires_at
            or request.model_id != route.provider_model_id
            or authorization.model_id != request.model_id
            or authorization.request_sha256 != request.request_sha256
            or authorization.context_sha256 != context_sha256
            or type(context_sha256) is not bytes or len(context_sha256) != 32):
        raise ValueError("Invalid OpenAI admission evidence")
    value = evidence.get("context_bound", {}).get("value") if isinstance(evidence.get("context_bound"), dict) else None
    if type(value) is not int or not 0 <= value <= route.maximum_input_count:
        raise ValueError("Invalid OpenAI admission evidence")
    expected = _evidence(request=request, route=route, context_sha256=context_sha256,
                         grant=authorization, count=value)
    if canonical(evidence) != canonical(expected):
        raise ValueError("Invalid OpenAI admission evidence")
    return expected
