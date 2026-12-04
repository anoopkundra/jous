"""Pure persistence and dispatch binding for AUTO authorized supply members.

SHA-256 values bind deterministic evidence; they do not authenticate its issuer.
Trusted server composition and the immutable RouteDecision row remain the
authority boundary.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

from .authorized_supply_universe import AuthorizedSupplyMember
from .customer_supply_policy import SupplyAuthority


ENVELOPE_VERSION = 1
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class AutoContinuityError(ValueError):
    """Missing, malformed, or mismatched AUTO dispatch provenance."""


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sha256(value: object, name: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise AutoContinuityError(f"Invalid AUTO {name}")
    return value


def build_auto_envelope(
    universe_sha256: str | None,
    member: AuthorizedSupplyMember | None,
    logical_model_version: int,
) -> dict[str, object]:
    if not isinstance(member, AuthorizedSupplyMember):
        raise AutoContinuityError("AUTO selected member is unavailable")
    universe_digest = _sha256(universe_sha256, "universe digest")
    if type(logical_model_version) is not int or logical_model_version < 1:
        raise AutoContinuityError("Invalid AUTO logical model version")
    evidence = member.evidence()
    return {
        "envelope_version": ENVELOPE_VERSION,
        "selection_mode": "AUTO",
        "logical_model_version": logical_model_version,
        "authorized_universe_sha256": universe_digest,
        "authorized_member_sha256": _digest(evidence),
        "member": evidence,
    }


def canonical_snapshot_with_auto(
    snapshot: str,
    envelope: Mapping[str, object],
) -> tuple[str, bytes]:
    try:
        value = json.loads(snapshot)
    except (TypeError, ValueError):
        raise AutoContinuityError("Invalid base decision snapshot") from None
    if type(value) is not dict or "auto_continuity" in value:
        raise AutoContinuityError("Decision snapshot cannot accept AUTO evidence")
    value["auto_continuity"] = dict(envelope)
    encoded = _canonical(value)
    data = encoded.encode("utf-8")
    # route_decisions.decision_snapshot is bounded to 65,536 bytes.
    if not data or len(data) > 65536:
        raise AutoContinuityError("AUTO decision snapshot exceeds persistence bound")
    return encoded, hashlib.sha256(data).digest()


def verify_snapshot_digest(snapshot_text: object, snapshot_sha256: object) -> dict[str, object]:
    if not isinstance(snapshot_text, str) or not isinstance(snapshot_sha256, (bytes, bytearray, memoryview)):
        raise AutoContinuityError("Persisted decision snapshot binding is malformed")
    encoded = snapshot_text.encode("utf-8")
    if hashlib.sha256(encoded).digest() != bytes(snapshot_sha256):
        raise AutoContinuityError("Persisted decision snapshot digest mismatch")
    try:
        value = json.loads(snapshot_text)
    except (TypeError, ValueError):
        raise AutoContinuityError("Persisted decision snapshot is malformed") from None
    if type(value) is not dict:
        raise AutoContinuityError("Persisted decision snapshot is malformed")
    return value


def _member_from_evidence(value: object) -> AuthorizedSupplyMember:
    if type(value) is not dict:
        raise AutoContinuityError("AUTO member evidence is malformed")
    fields = {
        "organization_id", "project_id", "capability_id", "logical_model_id",
        "supplier_id", "supply_authority", "route_id", "route_version",
        "authority_source_id", "authority_source_version", "policy_id",
        "policy_version", "policy_sha256", "commercial_evidence_id",
        "commercial_authority_id", "commercial_evidence_version",
        "commercial_evidence_sha256", "candidate_sha256",
        "eligibility_decision_sha256",
    }
    if set(value) != fields:
        raise AutoContinuityError("AUTO member evidence fields are incomplete or unknown")
    try:
        return AuthorizedSupplyMember(
            organization_id=value["organization_id"],
            project_id=value["project_id"],
            capability_id=value["capability_id"],
            logical_model_id=value["logical_model_id"],
            supplier_id=value["supplier_id"],
            supply_authority=SupplyAuthority(value["supply_authority"]),
            route_id=value["route_id"],
            route_version=value["route_version"],
            authority_source_id=value["authority_source_id"],
            authority_source_version=value["authority_source_version"],
            policy_id=value["policy_id"], policy_version=value["policy_version"],
            policy_sha256=value["policy_sha256"],
            commercial_evidence_id=value["commercial_evidence_id"],
            commercial_authority_id=value["commercial_authority_id"],
            commercial_evidence_version=value["commercial_evidence_version"],
            commercial_evidence_sha256=value["commercial_evidence_sha256"],
            candidate_sha256=value["candidate_sha256"],
            eligibility_decision_sha256=value["eligibility_decision_sha256"],
        )
    except (TypeError, ValueError):
        raise AutoContinuityError("AUTO member evidence is invalid") from None


def validate_provenance(
    task_parameters: object,
    snapshot: object,
) -> tuple[dict[str, object], AuthorizedSupplyMember] | None:
    """Require task marker and snapshot envelope to be both AUTO or both absent."""
    params = task_parameters if type(task_parameters) is dict else None
    payload = snapshot if type(snapshot) is dict else None
    if params is None or payload is None:
        raise AutoContinuityError("AUTO provenance source is malformed")
    has_marker = "selection_mode" in params
    has_envelope = "auto_continuity" in payload
    if not has_marker and not has_envelope:
        return None
    if not has_marker or not has_envelope or params.get("selection_mode") != "AUTO":
        raise AutoContinuityError("AUTO task and decision provenance disagree")
    envelope = payload["auto_continuity"]
    fields = {
        "envelope_version", "selection_mode", "authorized_universe_sha256",
        "authorized_member_sha256", "logical_model_version", "member",
    }
    if type(envelope) is not dict or set(envelope) != fields:
        raise AutoContinuityError("AUTO continuity envelope is malformed")
    if type(envelope.get("envelope_version")) is not int or envelope["envelope_version"] != ENVELOPE_VERSION:
        raise AutoContinuityError("Unsupported AUTO continuity envelope version")
    if envelope.get("selection_mode") != "AUTO":
        raise AutoContinuityError("AUTO continuity mode is invalid")
    if (type(envelope.get("logical_model_version")) is not int
            or envelope["logical_model_version"] < 1):
        raise AutoContinuityError("AUTO logical model version is invalid")
    _sha256(envelope.get("authorized_universe_sha256"), "universe digest")
    member = _member_from_evidence(envelope.get("member"))
    if _digest(member.evidence()) != _sha256(
            envelope.get("authorized_member_sha256"), "member digest"):
        raise AutoContinuityError("AUTO member digest does not match evidence")
    selected = payload.get("selected")
    route_snapshot = params.get("route_snapshot")
    if (payload.get("logical_model_id") != member.logical_model_id
            or payload.get("logical_model_version") != envelope["logical_model_version"]
            or type(selected) is not dict
            or selected.get("route_id") != member.route_id
            or selected.get("route_version") != member.route_version
            or params.get("route_id") != member.route_id
            or type(route_snapshot) is not dict
            or route_snapshot.get("route_id") != member.route_id
            or route_snapshot.get("logical_model_id") != member.logical_model_id
            or route_snapshot.get("supplier_id") != member.supplier_id):
        raise AutoContinuityError("AUTO snapshot, task, and member identity disagree")
    return envelope, member


def validate_dispatch_identity(
    member: AuthorizedSupplyMember,
    task: Any,
    decision: Mapping[str, Any],
    route: Any,
) -> None:
    """Bind persisted authorization to the exact route resolved for dispatch."""
    if not isinstance(member, AuthorizedSupplyMember):
        raise AutoContinuityError("AUTO dispatch member is unavailable")
    expected_scope = (str(task.organization_id), str(task.project_id), task.logical_model_id)
    member_scope = (member.organization_id, member.project_id, member.logical_model_id)
    decision_scope = (str(decision.get("organization_id")),
                      str(decision.get("project_id")), decision.get("logical_model_id"))
    route_identity = (getattr(route, "route_id", None),
                      getattr(route, "logical_model_id", None),
                      getattr(route, "supplier_id", None),
                      getattr(route, "version", 1))
    if (member_scope != expected_scope or decision_scope != expected_scope
            or member.route_id != decision.get("selected_route_id")
            or member.route_version != decision.get("selected_route_version")
            or member.route_id != route_identity[0]
            or member.logical_model_id != route_identity[1]
            or member.supplier_id != route_identity[2]
            or member.route_version != route_identity[3]):
        raise AutoContinuityError("AUTO persisted member does not match dispatch identity")


def assert_final_dispatch_identity(
    member: AuthorizedSupplyMember,
    task: Any,
    decision: Mapping[str, Any],
    route: Any,
) -> None:
    """Repeat only the local identity comparison immediately before provider I/O."""
    validate_dispatch_identity(member, task, decision, route)
