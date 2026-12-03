"""Pure customer supply permission and commercial eligibility gate.

This contract is intentionally provider-neutral and non-dispatching. It does
not perform capability, context, privacy, placement, technical, or economic
evaluation; those remain separate ordered gates.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import re


_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+_-]{0,254}$")
SCHEMA_VERSION = 1


class SupplyPolicyContractError(ValueError):
    """Invalid or unbounded policy evidence."""


class SupplyAuthority(StrEnum):
    CUSTOMER_AUTHORIZED = "CUSTOMER_AUTHORIZED"
    JOUS_QUALIFIED = "JOUS_QUALIFIED"


class PolicyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    UNKNOWN = "UNKNOWN"
    REVOKED = "REVOKED"


class CommercialEligibilityStatus(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    UNKNOWN = "UNKNOWN"


class EligibilityReason(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    CUSTOMER_POLICY_MISSING = "CUSTOMER_POLICY_MISSING"
    CUSTOMER_POLICY_UNKNOWN = "CUSTOMER_POLICY_UNKNOWN"
    CUSTOMER_POLICY_REVOKED = "CUSTOMER_POLICY_REVOKED"
    SUPPLY_NOT_AUTHORIZED = "SUPPLY_NOT_AUTHORIZED"
    COMMERCIAL_EVIDENCE_MISSING = "COMMERCIAL_EVIDENCE_MISSING"
    COMMERCIAL_EVIDENCE_MISMATCH = "COMMERCIAL_EVIDENCE_MISMATCH"
    COMMERCIAL_STATUS_UNKNOWN = "COMMERCIAL_STATUS_UNKNOWN"
    COMMERCIALLY_INELIGIBLE = "COMMERCIALLY_INELIGIBLE"


def _identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise SupplyPolicyContractError(f"Invalid {field}")
    return value


def _version(value: int, field: str) -> int:
    if type(value) is not int or value < 1:
        raise SupplyPolicyContractError(f"Invalid {field}")
    return value


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SupplyCandidate:
    """Candidate identity; logical model and supplier remain independent."""

    organization_id: str
    project_id: str
    capability_id: str
    logical_model_id: str
    supplier_id: str
    authority: SupplyAuthority

    def __post_init__(self) -> None:
        for field in ("organization_id", "project_id", "capability_id",
                      "logical_model_id", "supplier_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.authority, SupplyAuthority):
            raise SupplyPolicyContractError("Unknown supply authority")

    def evidence(self) -> dict[str, str]:
        return {
            "organization_id": self.organization_id,
            "project_id": self.project_id,
            "capability_id": self.capability_id,
            "logical_model_id": self.logical_model_id,
            "supplier_id": self.supplier_id,
            "authority": self.authority.value,
        }


@dataclass(frozen=True)
class CustomerSupplyPolicy:
    """Versioned organization/project/capability policy snapshot."""

    policy_id: str
    version: int
    organization_id: str
    project_id: str
    capability_id: str
    status: PolicyStatus
    permitted_authorities: tuple[SupplyAuthority, ...]

    def __post_init__(self) -> None:
        for field in ("policy_id", "organization_id", "project_id", "capability_id"):
            _identifier(getattr(self, field), field)
        _version(self.version, "policy version")
        if not isinstance(self.status, PolicyStatus):
            raise SupplyPolicyContractError("Unknown policy status")
        values = tuple(self.permitted_authorities)
        if any(not isinstance(value, SupplyAuthority) for value in values):
            raise SupplyPolicyContractError("Unknown permitted supply authority")
        if len(set(values)) != len(values):
            raise SupplyPolicyContractError("Duplicate permitted supply authority")
        object.__setattr__(self, "permitted_authorities", tuple(sorted(values, key=lambda item: item.value)))

    def evidence(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "policy_id": self.policy_id,
            "version": self.version,
            "organization_id": self.organization_id,
            "project_id": self.project_id,
            "capability_id": self.capability_id,
            "status": self.status.value,
            "permitted_authorities": [item.value for item in self.permitted_authorities],
        }

    @property
    def evidence_sha256(self) -> str:
        return _digest(self.evidence())


@dataclass(frozen=True)
class CommercialEligibilityEvidence:
    """Versioned, candidate-bound commercial decision from Jous authority."""

    evidence_id: str
    authority_id: str
    version: int
    organization_id: str
    project_id: str
    capability_id: str
    logical_model_id: str
    supplier_id: str
    supply_authority: SupplyAuthority
    status: CommercialEligibilityStatus

    def __post_init__(self) -> None:
        for field in ("evidence_id", "authority_id", "organization_id", "project_id",
                      "capability_id", "logical_model_id", "supplier_id"):
            _identifier(getattr(self, field), field)
        _version(self.version, "commercial evidence version")
        if not isinstance(self.supply_authority, SupplyAuthority):
            raise SupplyPolicyContractError("Unknown commercial supply authority")
        if not isinstance(self.status, CommercialEligibilityStatus):
            raise SupplyPolicyContractError("Unknown commercial eligibility status")

    @classmethod
    def for_candidate(cls, candidate: SupplyCandidate, *, evidence_id: str,
                      authority_id: str, version: int,
                      status: CommercialEligibilityStatus) -> "CommercialEligibilityEvidence":
        return cls(evidence_id, authority_id, version, candidate.organization_id,
                   candidate.project_id, candidate.capability_id, candidate.logical_model_id,
                   candidate.supplier_id, candidate.authority, status)

    def evidence(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "evidence_id": self.evidence_id,
            "authority_id": self.authority_id,
            "version": self.version,
            "organization_id": self.organization_id,
            "project_id": self.project_id,
            "capability_id": self.capability_id,
            "logical_model_id": self.logical_model_id,
            "supplier_id": self.supplier_id,
            "supply_authority": self.supply_authority.value,
            "status": self.status.value,
        }

    @property
    def evidence_sha256(self) -> str:
        return _digest(self.evidence())


@dataclass(frozen=True)
class SupplyEligibilityDecision:
    eligible: bool
    reason_codes: tuple[EligibilityReason, ...]
    candidate_sha256: str
    policy_sha256: str | None
    commercial_evidence_sha256: str | None
    decision_sha256: str


def evaluate_customer_supply(
    candidate: SupplyCandidate,
    policy: CustomerSupplyPolicy | None,
    commercial: CommercialEligibilityEvidence | None,
) -> SupplyEligibilityDecision:
    """Evaluate only permission then commercial eligibility; fail closed."""
    reasons: list[EligibilityReason] = []
    if policy is None:
        reasons.append(EligibilityReason.CUSTOMER_POLICY_MISSING)
    elif (policy.organization_id, policy.project_id, policy.capability_id) != (
            candidate.organization_id, candidate.project_id, candidate.capability_id):
        reasons.append(EligibilityReason.CUSTOMER_POLICY_UNKNOWN)
    elif policy.status is PolicyStatus.UNKNOWN:
        reasons.append(EligibilityReason.CUSTOMER_POLICY_UNKNOWN)
    elif policy.status is PolicyStatus.REVOKED:
        reasons.append(EligibilityReason.CUSTOMER_POLICY_REVOKED)
    elif candidate.authority not in policy.permitted_authorities:
        reasons.append(EligibilityReason.SUPPLY_NOT_AUTHORIZED)

    if commercial is None:
        reasons.append(EligibilityReason.COMMERCIAL_EVIDENCE_MISSING)
    elif (commercial.organization_id, commercial.project_id, commercial.capability_id,
          commercial.logical_model_id, commercial.supplier_id, commercial.supply_authority) != (
          candidate.organization_id, candidate.project_id, candidate.capability_id,
          candidate.logical_model_id, candidate.supplier_id, candidate.authority):
        reasons.append(EligibilityReason.COMMERCIAL_EVIDENCE_MISMATCH)
    elif commercial.status is CommercialEligibilityStatus.UNKNOWN:
        reasons.append(EligibilityReason.COMMERCIAL_STATUS_UNKNOWN)
    elif commercial.status is CommercialEligibilityStatus.INELIGIBLE:
        reasons.append(EligibilityReason.COMMERCIALLY_INELIGIBLE)

    eligible = not reasons
    if eligible:
        reasons.append(EligibilityReason.ELIGIBLE)
    candidate_digest = _digest(candidate.evidence())
    policy_digest = policy.evidence_sha256 if policy is not None else None
    commercial_digest = commercial.evidence_sha256 if commercial is not None else None
    decision_body = {
        "schema_version": SCHEMA_VERSION,
        "eligible": eligible,
        "reason_codes": [reason.value for reason in reasons],
        "candidate_sha256": candidate_digest,
        "policy_sha256": policy_digest,
        "commercial_evidence_sha256": commercial_digest,
    }
    return SupplyEligibilityDecision(
        eligible, tuple(reasons), candidate_digest, policy_digest,
        commercial_digest, _digest(decision_body),
    )
