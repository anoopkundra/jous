"""DeepInfra Native raw-prompt transport for a closed offline Qwen fixture."""
import asyncio
import json
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import httpx

from .contracts import ExecutionRequest, Outcome, ResolvedSupplierCredential
from .token_budget import render_prompt

DESTINATION = "https://api.deepinfra.com/v1/inference/Qwen/Qwen3-32B"


@dataclass(frozen=True)
class DeepInfraRouteFixture:
    """Offline transport identity; not in production admission/selection."""
    route_id: str = "deepinfra-qwen3-32b-native-raw-offline-v1"
    route_version: int = 1
    logical_model_id: str = "jous.text.general.v1"
    supplier_id: str = "deepinfra_direct"
    supplier_native_model_id: str = "Qwen/Qwen3-32B"
    underlying_provider: str = "DeepInfra"
    context_cap: int = 32768
    output_cap: int = 1024
    local_tokenizer_revision: str = "9216db5781bf21249d130ec9da846c4624c16137"
    local_tokenizer_method: str = "LOCAL_PROVISIONAL"
    serving_tokenizer_identity_confirmed: bool = False
    pre_dispatch_token_authority: str = "CONDITIONAL"
    real_execution_eligible: bool = False
    admission_ready: bool = False
    ineligibility_reason: str = "DEEPINFRA_SERVING_TOKENIZER_IDENTITY_UNRESOLVED"


DEEPINFRA_DIRECT_OFFLINE_ROUTE = DeepInfraRouteFixture()


class DeepInfraAdapter:
    """One authenticated Native raw-prompt request; no retry or fallback."""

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
        if remaining <= 0 or not 1 <= request.max_tokens <= DEEPINFRA_DIRECT_OFFLINE_ROUTE.output_cap:
            return Outcome("known_error", error_code="not_dispatched")
        try:
            prompt = render_prompt(request.system, request.user)
        except (ValueError, TypeError):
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
                    }, json={"input": prompt, "max_new_tokens": request.max_tokens,
                            "stream": False}) as response:
                        received = datetime.now(timezone.utc)
                        stamp = {"request_started_at": started, "response_received_at": received}
                        if response.headers.get("content-encoding", "identity") != "identity":
                            return _with_credential(Outcome("known_error", error_code="malformed_response", **stamp), credential)
                        if response.status_code == 429:
                            return _with_credential(Outcome("known_error", error_code="rate_limited", **stamp), credential)
                        if response.status_code in (408, 524):
                            return Outcome("unknown", error_code="provider_timeout", **stamp,
                                           credential_authority_ref=credential.credential_authority_ref)
                        if response.status_code >= 500:
                            return Outcome("unknown", error_code="transport_ambiguous", **stamp,
                                           credential_authority_ref=credential.credential_authority_ref)
                        if response.status_code != 200:
                            return _with_credential(Outcome("known_error", error_code="supplier_rejected", **stamp), credential)
                        raw = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            if len(raw) + len(chunk) > 1048576:
                                return _with_credential(Outcome("known_error", error_code="response_too_large", **stamp), credential)
                            raw.extend(chunk)
                        return _with_credential(normalize(bytes(raw), started,
                            datetime.now(timezone.utc)), credential)
        except (TimeoutError, httpx.TimeoutException):
            return Outcome("unknown", error_code="provider_timeout", request_started_at=started,
                           credential_authority_ref=credential.credential_authority_ref)
        except httpx.HTTPError:
            return Outcome("unknown", error_code="transport_ambiguous", request_started_at=started,
                           credential_authority_ref=credential.credential_authority_ref)


def _valid_request(request):
    route = DEEPINFRA_DIRECT_OFFLINE_ROUTE
    return (isinstance(request, ExecutionRequest) and request.route_id == route.route_id and
            request.supplier_id == route.supplier_id and
            request.supplier_native_model_id == route.supplier_native_model_id and
            request.underlying_provider == route.underlying_provider)


def _valid_credential(credential):
    route = DEEPINFRA_DIRECT_OFFLINE_ROUTE
    return (isinstance(credential, ResolvedSupplierCredential) and
            credential.supplier_id == route.supplier_id and
            credential.underlying_provider == route.underlying_provider and
            bool(credential.credential_authority_ref.strip()) and
            bool(credential.secret) and len(credential.secret) <= 4096 and
            all(32 < ord(char) < 127 for char in credential.secret))


def _with_credential(outcome, credential):
    if outcome.error_code == "not_dispatched":
        return outcome
    return replace(outcome, credential_authority_ref=credential.credential_authority_ref)


def _identifier(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 255:
        raise ValueError("invalid identifier")
    return value


def _token_count(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid token count")
    return value


def normalize(raw, started, received):
    stamp = {"request_started_at": started, "response_received_at": received}
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("invalid body")
        results = body["results"]
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise ValueError("invalid results")
        result = results[0]
        text = result.get("generated_text")
        if not isinstance(text, str):
            raise ValueError("missing generated text")
        if len(text.encode("utf-8")) > 65536:
            return Outcome("known_error", error_code="response_too_large", **stamp)
        # Native API may omit identity metadata. Validate it when returned; never infer it.
        model = _identifier(body.get("model"))
        if model is not None and model != DEEPINFRA_DIRECT_OFFLINE_ROUTE.supplier_native_model_id:
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        provider = _identifier(body.get("provider"))
        if provider is not None and provider.casefold() != DEEPINFRA_DIRECT_OFFLINE_ROUTE.underlying_provider.casefold():
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        usage = {}
        if "num_input_tokens" in body:
            usage["input_tokens"] = _token_count(body["num_input_tokens"])
        # The Native response field `num_tokens` is the generated-token count.
        if "num_tokens" in body:
            usage["output_tokens"] = _token_count(body["num_tokens"])
        if "input_tokens" in usage and "output_tokens" in usage:
            usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        finish = _identifier(result.get("finish_reason"))
        return Outcome("succeeded", response_text=text, reported_model_id=model,
            reported_provider_id=provider, provider_request_id=_identifier(body.get("request_id")),
            provider_response_id=_identifier(body.get("id")), finish_reason=finish,
            usage=usage or None,
            usage_status=("available" if {"input_tokens", "output_tokens", "total_tokens"} <= usage.keys()
                          else "partial" if usage else "unavailable"), **stamp)
    except (ValueError, KeyError, TypeError, UnicodeError):
        return Outcome("known_error", error_code="malformed_response", **stamp)
