"""Provider-neutral, server-owned request admission evidence.

Admission proves a bounded request/context is compatible with a route. It is
separate from an optional pre-dispatch economic quantity and post-execution
provider usage. The only implementation in this slice is the frozen Qwen
local-tokenizer authority; its historic evidence remains unchanged.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from .task_context import canonical


@dataclass(frozen=True)
class ContextAdmission:
    value: int
    unit: str
    authority_id: str
    authority_version: int
    status: str
    compatibility_identity: str

    def __post_init__(self):
        if type(self.value) is not int or self.value < 0:
            raise ValueError("Invalid context admission bound")
        if self.unit != "input_tokens" or self.status != "VERIFIED":
            raise ValueError("Unsupported context admission bound")
        if not self.authority_id or type(self.authority_version) is not int or self.authority_version < 1:
            raise ValueError("Invalid context admission authority")
        if type(self.compatibility_identity) is not str or len(self.compatibility_identity) != 64:
            raise ValueError("Invalid context admission compatibility")


@dataclass(frozen=True)
class EconomicQuantity:
    value: int
    unit: str
    authority_id: str
    authority_version: int
    status: str

    def __post_init__(self):
        if type(self.value) is not int or self.value < 0:
            raise ValueError("Invalid economic quantity")
        if self.unit != "input_tokens" or self.status not in {"VERIFIED", "PROVISIONAL"}:
            raise ValueError("Unsupported economic quantity")
        if not self.authority_id or type(self.authority_version) is not int or self.authority_version < 1:
            raise ValueError("Invalid economic quantity authority")


@dataclass(frozen=True)
class AdmissionResult:
    bound_value: int
    bound_unit: str
    context_admission: ContextAdmission
    legacy_evidence: dict[str, Any]
    tokenizer_manifest_sha256: bytes
    generic_evidence: dict[str, Any]
    generic_evidence_sha256: bytes
    economic_quantity: EconomicQuantity


class QwenAdmissionAuthority:
    """Frozen implementation adapter for the sole currently registered route."""

    authority_type = "LOCAL_TOKENIZER"
    authority_id = "hf_qwen3_tokenizer"
    authority_version = 1

    def __init__(self, counter):
        self._counter = counter

    def admit(self, system: str, user: str, context_sha256: bytes, route: Any) -> AdmissionResult:
        return qwen_evidence(system, user, context_sha256, route, self._counter)


def _request_context_digest(system: str, user: str) -> bytes:
    return hashlib.sha256(canonical({"system": system, "user": user})).digest()


def _generic_evidence(system: str, user: str, context_sha256: bytes, route: Any,
                     bound: int, legacy: dict[str, Any], manifest: bytes) -> dict[str, Any]:
    from jous_supply.registry import admission_contract

    declared = admission_contract(route)
    compatibility = {
        "logical_capability": declared["logical_capability"],
        "logical_model_id": route.logical_model_id,
        "logical_model_version": 1,
        "route_id": route.route_id,
        "route_version": 1,
        "route_admission_version": route.admission_version,
        "request_format_id": declared["request_format_id"],
    }
    provisional = legacy.get("hosted_authority_state") != "VERIFIED"
    generic = {
        "schema_version": 1,
        "authority_type": declared["authority_type"],
        "authority_id": declared["authority_id"],
        "authority_version": declared["authority_version"],
        "compatibility": compatibility,
        "context_sha256": context_sha256.hex(),
        "request_context_sha256": _request_context_digest(system, user).hex(),
        "context_bound": {"value": bound, "unit": "input_tokens"},
        "economic_quantity": {
            "value": bound,
            "unit": "input_tokens",
            "authority_id": declared["authority_id"],
            "authority_version": declared["authority_version"],
            # The measured quantity is available to the existing estimator;
            # route/template execution remains governed separately by the
            # source-owned route token_authority_status gate.
            "status": "VERIFIED",
        },
        "evidence_provenance": {
            "legacy_evidence_sha256": hashlib.sha256(canonical(legacy)).hexdigest(),
            "tokenizer_manifest_sha256": manifest.hex(),
            "verification_status": "PROVISIONAL" if provisional else "VERIFIED",
        },
    }
    generic["evidence_sha256"] = hashlib.sha256(canonical(generic)).hexdigest()
    return generic


def qwen_evidence(system: str, user: str, context_sha256: bytes, route: Any,
                  counter) -> AdmissionResult:
    """Run Qwen's unchanged counter and wrap it in the generic evidence contract."""
    from jous_supply.registry import HF_ROUTE, admission_contract

    admission_contract(route)
    if route.route_id != HF_ROUTE.route_id:
        raise ValueError("Admission authority is incompatible with route")
    bound, legacy, manifest = counter(system, user)
    if (type(bound) is not int or not 0 <= bound <= 28467 or
            type(manifest) is not bytes or len(manifest) != 32 or
            type(context_sha256) is not bytes or len(context_sha256) != 32):
        raise ValueError("Invalid Qwen admission evidence")
    generic = _generic_evidence(system, user, context_sha256, route, bound, legacy, manifest)
    digest = bytes.fromhex(generic["evidence_sha256"])
    from jous_supply.registry import admission_compatibility_id
    compatibility_identity = admission_compatibility_id(route)
    return AdmissionResult(
        bound, "input_tokens", ContextAdmission(bound, "input_tokens", "hf_qwen3_tokenizer", 1,
                                                  "VERIFIED", compatibility_identity),
        legacy, manifest, generic, digest,
        EconomicQuantity(bound, "input_tokens", "hf_qwen3_tokenizer", 1,
                         "VERIFIED"),
    )


def verify_qwen_evidence(generic: Any, legacy: Any, *, system: str, user: str,
                         context_sha256: bytes, manifest: bytes, route: Any) -> dict[str, Any]:
    """Rebuild evidence from the pinned authority; reject unknown/forged claims."""
    from jous_supply.registry import admission_contract
    from jous_supply.contracts import RouteUnavailable

    try:
        contract = admission_contract(route)
    except RouteUnavailable:
        raise ValueError("Admission authority is incompatible with route") from None
    if type(generic) is not dict or generic.get("authority_type") != contract["authority_type"]:
        raise ValueError("Unknown admission authority")
    if (generic.get("authority_version") != contract["authority_version"] or
            generic.get("authority_id") != contract["authority_id"]):
        raise ValueError("Unknown admission authority version")
    if type(legacy) is not dict or type(legacy.get("input_token_upper_bound")) is not int:
        raise ValueError("Invalid legacy admission evidence")
    expected = _generic_evidence(system, user, context_sha256, route,
                                 legacy["input_token_upper_bound"], legacy, manifest)
    if canonical(generic) != canonical(expected):
        raise ValueError("Invalid generic admission evidence")
    if (type(manifest) is not bytes or len(manifest) != 32 or
            type(context_sha256) is not bytes or len(context_sha256) != 32):
        raise ValueError("Invalid admission binding")
    return expected
