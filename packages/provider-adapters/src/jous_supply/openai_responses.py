"""Exact-route OpenAI Responses transport for customer-authorized calls."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from dataclasses import replace

from .contracts import ExecutionRequest, Outcome, ResolvedSupplierCredential

OPENAI_ROUTE_ID = "openai.gpt-6-2-sol.customer-direct.v1"
OPENAI_MODEL_ID = "gpt-6.2-sol"
OPENAI_PROVIDER_ID = "openai"
OPENAI_REQUEST_FORMAT = "responses-system-user-text-v1"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
MAX_RESPONSE_BYTES = 1_048_576


def _identifier(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 255:
        raise ValueError("invalid identifier")
    return value


def _token(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid token count")
    return value


def _payload(request: ExecutionRequest) -> dict:
    if (request.route_id != OPENAI_ROUTE_ID or request.supplier_id != OPENAI_PROVIDER_ID
            or request.underlying_provider != OPENAI_PROVIDER_ID
            or request.supplier_native_model_id != OPENAI_MODEL_ID or request.max_tokens != 1024):
        raise ValueError("OpenAI route mismatch")
    return {
        "model": OPENAI_MODEL_ID,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": request.system}]},
            {"role": "user", "content": [{"type": "input_text", "text": request.user}]},
        ],
        "max_output_tokens": 1024,
        "stream": False,
        "store": False,
    }


def _usage(body):
    value = body.get("usage")
    if value is None:
        return None, "unavailable"
    if type(value) is not dict:
        raise ValueError("invalid usage")
    usage = {}
    for source, target in (("input_tokens", "input_tokens"),
                           ("output_tokens", "output_tokens"),
                           ("total_tokens", "total_tokens")):
        if source in value:
            usage[target] = _token(value[source])
    for parent, source, target in (("input_tokens_details", "cached_tokens", "cached_input_tokens"),
                                   ("output_tokens_details", "reasoning_tokens", "reasoning_tokens")):
        details = value.get(parent)
        if details is not None:
            if type(details) is not dict:
                raise ValueError("invalid usage details")
            if source in details:
                usage[target] = _token(details[source])
    if ("input_tokens" in usage and "cached_input_tokens" in usage
            and usage["cached_input_tokens"] > usage["input_tokens"]):
        raise ValueError("inconsistent cached usage")
    if {"input_tokens", "output_tokens", "total_tokens"} <= usage.keys() and (
            usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
        raise ValueError("inconsistent total usage")
    status = ("available" if {"input_tokens", "output_tokens", "total_tokens"} <= usage.keys()
              else "partial" if usage else "unavailable")
    return usage or None, status


def normalize_response(raw: bytes, *, started: datetime, received: datetime,
                       request_id: str | None = None) -> Outcome:
    stamp = {"request_started_at": started, "response_received_at": received}
    try:
        body = json.loads(raw)
        if type(body) is not dict or body.get("status") != "completed":
            raise ValueError("invalid response")
        model = _identifier(body.get("model"))
        if model != OPENAI_MODEL_ID:
            return Outcome("known_error", error_code="metadata_inconsistent", **stamp)
        response_id = _identifier(body.get("id"))
        output = body.get("output")
        if type(output) is not list:
            raise ValueError("invalid output")
        text_parts, refusals = [], []
        for item in output:
            if type(item) is not dict or item.get("type") != "message":
                continue
            content = item.get("content")
            if type(content) is not list:
                raise ValueError("invalid content")
            for part in content:
                if type(part) is not dict:
                    raise ValueError("invalid content item")
                if part.get("type") == "output_text":
                    text_parts.append(part.get("text"))
                elif part.get("type") == "refusal":
                    refusals.append(part.get("refusal"))
        if any(not isinstance(item, str) for item in text_parts + refusals):
            raise ValueError("invalid output text")
        result_text = "".join(text_parts)
        if refusals:
            result_text = "".join(refusals)
        if len(result_text.encode("utf-8")) > 65536:
            return Outcome("known_error", error_code="response_too_large", **stamp)
        if not result_text and not refusals:
            raise ValueError("missing output text")
        usage, usage_status = _usage(body)
        return Outcome(
            "refused" if refusals else "succeeded", response_text=result_text,
            reported_model_id=model, reported_provider_id=OPENAI_PROVIDER_ID,
            provider_request_id=_identifier(request_id), provider_response_id=response_id,
            finish_reason="completed", usage=usage, usage_status=usage_status, **stamp)
    except (ValueError, KeyError, TypeError, UnicodeError, json.JSONDecodeError):
        return Outcome("known_error", error_code="malformed_response", **stamp)


class OpenAIResponsesAdapter:
    """Single fixed endpoint/model. No redirects, proxy inheritance, retry, or fallback."""
    def __init__(self, *, transport=None, timeout_seconds: float = 20.0, clock=lambda: datetime.now(timezone.utc)):
        if not 0 < timeout_seconds <= 30:
            raise ValueError("Invalid OpenAI timeout")
        self._transport, self._timeout, self._clock = transport, timeout_seconds, clock

    async def execute(self, request: ExecutionRequest, credential: ResolvedSupplierCredential) -> Outcome:
        if (not isinstance(credential, ResolvedSupplierCredential)
                or credential.supplier_id != OPENAI_PROVIDER_ID
                or credential.underlying_provider != OPENAI_PROVIDER_ID
                or not credential.secret or len(credential.secret) > 4096):
            return Outcome("known_error", error_code="not_dispatched")
        try:
            payload = _payload(request)
            started = self._clock()
        except Exception:
            return Outcome("known_error", error_code="not_dispatched")
        try:
            import httpx
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout,
                                         verify=True, trust_env=False, follow_redirects=False,
                                         http2=False) as client:
                async with client.stream("POST", OPENAI_RESPONSES_URL,
                    headers={"Authorization": f"Bearer {credential.secret}",
                             "Content-Type": "application/json"}, json=payload) as response:
                    received = self._clock()
                    if response.status_code == 429:
                        return Outcome("known_error", error_code="rate_limited",
                                       request_started_at=started, response_received_at=received,
                                       credential_authority_ref=credential.credential_authority_ref)
                    if 400 <= response.status_code < 500:
                        return Outcome("known_error", error_code="supplier_rejected",
                                       request_started_at=started, response_received_at=received,
                                       credential_authority_ref=credential.credential_authority_ref)
                    if response.status_code != 200:
                        return Outcome("unknown", error_code="transport_ambiguous",
                                       request_started_at=started, response_received_at=received,
                                       credential_authority_ref=credential.credential_authority_ref)
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            return Outcome("known_error", error_code="response_too_large",
                                           request_started_at=started, response_received_at=received,
                                           credential_authority_ref=credential.credential_authority_ref)
                    request_id = response.headers.get("x-request-id")
            outcome = normalize_response(bytes(data), started=started, received=received,
                                         request_id=request_id)
            return replace(outcome, credential_authority_ref=credential.credential_authority_ref)
        except Exception:
            # The request may have reached OpenAI; callers must persist ambiguity and never replay.
            return Outcome("unknown", error_code="transport_ambiguous", request_started_at=started,
                           credential_authority_ref=credential.credential_authority_ref)
