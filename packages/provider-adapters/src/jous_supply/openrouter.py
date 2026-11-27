"""OpenRouter chat transport. This route fixture is never admission-ready."""
import asyncio
import json
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import httpx

from .contracts import ExecutionRequest, Outcome, ResolvedSupplierCredential

DESTINATION = "https://openrouter.ai/api/v1/chat/completions"


@dataclass(frozen=True)
class OpenRouterRouteFixture:
    """Server-owned offline transport identity; deliberately outside route catalog."""
    route_id: str = "openrouter-gemma3-27b-deepinfra-offline-v1"
    logical_model_id: str = "jous.text.general.v1"
    supplier_id: str = "openrouter"
    supplier_native_model_id: str = "google/gemma-3-27b-it"
    underlying_provider: str = "deepinfra"
    real_execution_eligible: bool = False
    ineligibility_reason: str = "OPENROUTER_TRANSPORT_FIXTURE_ONLY"


OPENROUTER_OFFLINE_ROUTE = OpenRouterRouteFixture()


class OpenRouterAdapter:
    async def execute(self, request: ExecutionRequest, credential=None):
        if not _valid_request(request) or not _valid_credential(credential):
            return Outcome("known_error", error_code="not_dispatched")
        return await self._exchange(request, credential, transport=None)

    async def exercise_offline(self, request: ExecutionRequest, transport: httpx.MockTransport,
                               credential: ResolvedSupplierCredential | None = None):
        if type(transport) is not httpx.MockTransport:
            raise ValueError("In-memory transport required")
        if not _valid_request(request) or not _valid_credential(credential):
            return Outcome("known_error", error_code="not_dispatched")
        return await self._exchange(request, credential, transport)

    async def _exchange(self, request, credential, transport):
        started = datetime.now(timezone.utc)
        remaining = (request.deadline - started).total_seconds()
        if remaining <= 0 or not 1 <= request.max_tokens <= 1024:
            return Outcome("known_error", error_code="not_dispatched")
        timeout = min(remaining, 20)
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(transport=transport, verify=True, trust_env=False,
                    follow_redirects=False, http2=False, timeout=timeout,
                    limits=httpx.Limits(max_connections=2, max_keepalive_connections=0)) as client:
                    async with client.stream("POST", DESTINATION, headers={
                        "Authorization": f"Bearer {credential.secret}",
                        "Content-Type": "application/json",
                        "Accept-Encoding": "identity",
                        "X-OpenRouter-Metadata": "enabled",
                    }, json={
                        "model": OPENROUTER_OFFLINE_ROUTE.supplier_native_model_id,
                        "messages": [
                            {"role": "system", "content": request.system},
                            {"role": "user", "content": request.user},
                        ],
                        "provider": {
                            "order": [OPENROUTER_OFFLINE_ROUTE.underlying_provider],
                            "only": [OPENROUTER_OFFLINE_ROUTE.underlying_provider],
                            "allow_fallbacks": False,
                        },
                        "max_tokens": request.max_tokens,
                        "temperature": 0.7,
                        "stream": False,
                    }) as response:
                        received = datetime.now(timezone.utc)
                        stamp = {"request_started_at": started, "response_received_at": received}
                        if response.headers.get("content-encoding", "identity") != "identity":
                            return _credential_evidence(Outcome("known_error", error_code="malformed_response", **stamp), credential)
                        if response.status_code == 429:
                            return _credential_evidence(Outcome("known_error", error_code="rate_limited", **stamp), credential)
                        if response.status_code in (408, 524):
                            return Outcome("unknown", error_code="provider_timeout",
                                request_started_at=started, response_received_at=received,
                                credential_authority_ref=credential.credential_authority_ref)
                        if response.status_code >= 500:
                            return Outcome("unknown", error_code="transport_ambiguous",
                                request_started_at=started, response_received_at=received,
                                credential_authority_ref=credential.credential_authority_ref)
                        if response.status_code != 200:
                            return _credential_evidence(Outcome("known_error", error_code="supplier_rejected", **stamp), credential)
                        raw = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            if len(raw) + len(chunk) > 1048576:
                                return _credential_evidence(Outcome("known_error", error_code="response_too_large", **stamp), credential)
                            raw.extend(chunk)
                        return _credential_evidence(normalize(bytes(raw), started,
                            datetime.now(timezone.utc)), credential)
        except (TimeoutError, httpx.TimeoutException):
            return Outcome("unknown", error_code="provider_timeout", request_started_at=started,
                           credential_authority_ref=credential.credential_authority_ref)
        except httpx.HTTPError:
            return Outcome("unknown", error_code="transport_ambiguous", request_started_at=started,
                           credential_authority_ref=credential.credential_authority_ref)


def _valid_request(request):
    route = OPENROUTER_OFFLINE_ROUTE
    return (isinstance(request, ExecutionRequest) and request.route_id == route.route_id and
            request.supplier_id == route.supplier_id and
            request.supplier_native_model_id == route.supplier_native_model_id and
            request.underlying_provider == route.underlying_provider)


def _valid_credential(credential):
    route = OPENROUTER_OFFLINE_ROUTE
    return (isinstance(credential, ResolvedSupplierCredential) and
            credential.supplier_id == route.supplier_id and
            credential.underlying_provider == route.underlying_provider and
            bool(credential.credential_authority_ref.strip()) and
            bool(credential.secret) and len(credential.secret) <= 4096 and
            all(32 < ord(char) < 127 for char in credential.secret))


def _credential_evidence(outcome, credential):
    if outcome.error_code == "not_dispatched":
        return outcome
    return replace(outcome, credential_authority_ref=credential.credential_authority_ref)


def _identifier(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 255:
        raise ValueError("invalid identifier")
    return value


def _provider_from_metadata(body):
    metadata = body.get("openrouter_metadata")
    if metadata is None:
        return None
    if not isinstance(metadata, dict):
        raise ValueError("invalid routing metadata")
    endpoints = metadata.get("endpoints")
    if endpoints is None:
        return None
    if not isinstance(endpoints, dict):
        raise ValueError("invalid routing metadata")
    available = endpoints.get("available")
    if available is None:
        return None
    if not isinstance(available, list):
        raise ValueError("invalid routing metadata")
    selected = [item for item in available if isinstance(item, dict) and item.get("selected") is True]
    if not selected:
        return None
    if len(selected) != 1:
        raise ValueError("ambiguous routing metadata")
    return _identifier(selected[0].get("provider"))


def normalize(raw, started, received):
    stamp = {"request_started_at": started, "response_received_at": received}
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("invalid body")
        choices = body["choices"]
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ValueError("invalid choices")
        choice = choices[0]
        message = choice["message"]
        if not isinstance(message, dict):
            raise ValueError("invalid message")
        refusal = message.get("refusal")
        content = refusal if isinstance(refusal, str) else message.get("content")
        if not isinstance(content, str):
            raise ValueError("missing response text")
        if len(content.encode("utf-8")) > 65536:
            return Outcome("known_error", error_code="response_too_large", **stamp)
        model = _identifier(body.get("model"))
        if model != OPENROUTER_OFFLINE_ROUTE.supplier_native_model_id:
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        provider = _provider_from_metadata(body)
        direct_provider = _identifier(body.get("provider"))
        if direct_provider is not None:
            if provider is not None and direct_provider.casefold() != provider.casefold():
                return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
            provider = direct_provider
        if provider is not None and provider.casefold() != OPENROUTER_OFFLINE_ROUTE.underlying_provider.casefold():
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        usage = {}
        supplied = body.get("usage")
        if supplied is not None:
            if not isinstance(supplied, dict):
                raise ValueError("invalid usage")
            for upstream, local in (("prompt_tokens", "input_tokens"),
                                    ("completion_tokens", "output_tokens"),
                                    ("total_tokens", "total_tokens")):
                if upstream in supplied:
                    value = supplied[upstream]
                    if type(value) is not int or value < 0:
                        raise ValueError("invalid usage")
                    usage[local] = value
            for outer, inner, local in (("prompt_tokens_details", "cached_tokens", "cached_input_tokens"),
                                        ("completion_tokens_details", "reasoning_tokens", "reasoning_tokens")):
                details = supplied.get(outer)
                if details is not None:
                    if not isinstance(details, dict):
                        raise ValueError("invalid usage")
                    if inner in details:
                        value = details[inner]
                        if type(value) is not int or value < 0:
                            raise ValueError("invalid usage")
                        usage[local] = value
        if len(json.dumps(usage).encode("utf-8")) > 8192:
            raise ValueError("invalid usage")
        if ({"input_tokens", "output_tokens", "total_tokens"} <= usage.keys() and
                usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        return Outcome(
            "refused" if isinstance(refusal, str) else "succeeded", response_text=content,
            reported_model_id=model, reported_provider_id=provider,
            provider_response_id=_identifier(body.get("id")),
            finish_reason=_identifier(choice.get("finish_reason")),
            usage=usage or None,
            usage_status=("available" if {"input_tokens", "output_tokens", "total_tokens"} <= usage.keys()
                          else "partial" if usage else "unavailable"), **stamp)
    except (ValueError, KeyError, TypeError, UnicodeError):
        return Outcome("known_error", error_code="malformed_response", **stamp)
