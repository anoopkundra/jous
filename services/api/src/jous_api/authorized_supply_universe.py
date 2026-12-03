"""Pure, provider-neutral contract for a server-issued supply universe.

This module does not load policy, persist evidence, select routes, resolve
credentials, or dispatch work. The application composition root must supply a
trusted server-side authority source; request data is never such a source.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Protocol, Sequence

from .customer_supply_policy import (
    CommercialEligibilityEvidence,
    CustomerSupplyPolicy,
    SupplyAuthority,
    SupplyCandidate,
    SupplyEligibilityDecision,
    evaluate_customer_supply,
)


_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+_-]{0,254}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
UNIVERSE_SCHEMA_VERSION = 1


class SupplyUniverseError(ValueError):
    """Invalid, incomplete, stale, or broadened supply-universe evidence."""


def _identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise SupplyUniverseError(f"Invalid {field}")
    return value


def _version(value: int, field: str) -> int:
    if type(value) is not int or value < 1:
        raise SupplyUniverseError(f"Invalid {field}")
    return value


def _sha256(value: str, field: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise SupplyUniverseError(f"Invalid {field}")
    return value


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SupplyRouteBinding:
    """Server-discovered candidate identity bound to one exact route version."""

    candidate: SupplyCandidate
    route_id: str
    route_version: int

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, SupplyCandidate):
            raise SupplyUniverseError("Unknown supply candidate")
        _identifier(self.route_id, "route id")
        _version(self.route_version, "route version")

    def evidence(self) -> dict[str, object]:
        return {**self.candidate.evidence(), "route_id": self.route_id,
                "route_version": self.route_version}


@dataclass(frozen=True)
class CurrentSupplyEvidence:
    """AUTO.1A evidence returned by the trusted server authority boundary.

    A trusted source must resolve current server-owned policy and commercial
    evidence for the requested candidate, and return None if it cannot prove
    current authority. This value is not a signature or a source of authority.
    """

    authority_source_id: str
    authority_source_version: int
    candidate_sha256: str
    policy: CustomerSupplyPolicy
    commercial: CommercialEligibilityEvidence
    decision: SupplyEligibilityDecision

    def __post_init__(self) -> None:
        _identifier(self.authority_source_id, "authority source id")
        _version(self.authority_source_version, "authority source version")
        _sha256(self.candidate_sha256, "candidate digest")
        if not isinstance(self.policy, CustomerSupplyPolicy):
            raise SupplyUniverseError("Customer policy authority is unavailable")
        if not isinstance(self.commercial, CommercialEligibilityEvidence):
            raise SupplyUniverseError("Commercial evidence is unavailable")
        if not isinstance(self.decision, SupplyEligibilityDecision):
            raise SupplyUniverseError("AUTO.1A decision is unavailable")


class SupplyAuthoritySource(Protocol):
    """Server-only interface; implementations must reject stale/unknown state.

    The source is injected by trusted server composition, never constructed
    from a browser, task payload, or route candidate. It must return only the
    current policy/commercial snapshots and their matching AUTO.1A decision.
    """

    def resolve_current(self, candidate: SupplyCandidate) -> CurrentSupplyEvidence | None: ...


@dataclass(frozen=True)
class AuthorizedSupplyMember:
    """Exact route membership plus its AUTO.1A decision/evidence bindings."""

    organization_id: str
    project_id: str
    capability_id: str
    logical_model_id: str
    supplier_id: str
    supply_authority: SupplyAuthority
    route_id: str
    route_version: int
    authority_source_id: str
    authority_source_version: int
    policy_id: str
    policy_version: int
    policy_sha256: str
    commercial_evidence_id: str
    commercial_authority_id: str
    commercial_evidence_version: int
    commercial_evidence_sha256: str
    candidate_sha256: str
    eligibility_decision_sha256: str

    def __post_init__(self) -> None:
        for field in ("organization_id", "project_id", "capability_id", "logical_model_id",
                      "supplier_id", "route_id", "authority_source_id", "policy_id",
                      "commercial_evidence_id", "commercial_authority_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.supply_authority, SupplyAuthority):
            raise SupplyUniverseError("Unknown supply authority")
        for field in ("route_version", "authority_source_version", "policy_version",
                      "commercial_evidence_version"):
            _version(getattr(self, field), field)
        for field in ("policy_sha256", "commercial_evidence_sha256", "candidate_sha256",
                      "eligibility_decision_sha256"):
            _sha256(getattr(self, field), field)

    @property
    def route_binding(self) -> SupplyRouteBinding:
        return SupplyRouteBinding(
            SupplyCandidate(self.organization_id, self.project_id, self.capability_id,
                            self.logical_model_id, self.supplier_id, self.supply_authority),
            self.route_id, self.route_version,
        )

    def evidence(self) -> dict[str, object]:
        return {
            "organization_id": self.organization_id,
            "project_id": self.project_id,
            "capability_id": self.capability_id,
            "logical_model_id": self.logical_model_id,
            "supplier_id": self.supplier_id,
            "supply_authority": self.supply_authority.value,
            "route_id": self.route_id,
            "route_version": self.route_version,
            "authority_source_id": self.authority_source_id,
            "authority_source_version": self.authority_source_version,
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "policy_sha256": self.policy_sha256,
            "commercial_evidence_id": self.commercial_evidence_id,
            "commercial_authority_id": self.commercial_authority_id,
            "commercial_evidence_version": self.commercial_evidence_version,
            "commercial_evidence_sha256": self.commercial_evidence_sha256,
            "candidate_sha256": self.candidate_sha256,
            "eligibility_decision_sha256": self.eligibility_decision_sha256,
        }

    @property
    def binding_sha256(self) -> str:
        return _digest(self.evidence())


@dataclass(frozen=True)
class AuthorizedSupplySubset:
    """A downstream narrowed set, explicitly bound to its source universe."""

    parent_universe_sha256: str
    members: tuple[AuthorizedSupplyMember, ...]

    def __post_init__(self) -> None:
        _sha256(self.parent_universe_sha256, "parent universe digest")
        members = tuple(self.members)
        if any(not isinstance(member, AuthorizedSupplyMember) for member in members):
            raise SupplyUniverseError("Unknown downstream candidate")
        _unique_sorted(members)
        object.__setattr__(self, "members", tuple(sorted(members, key=_member_key)))

    def evidence(self) -> dict[str, object]:
        return {"schema_version": UNIVERSE_SCHEMA_VERSION,
                "parent_universe_sha256": self.parent_universe_sha256,
                "members": [member.evidence() for member in self.members]}

    @property
    def binding_sha256(self) -> str:
        return _digest(self.evidence())

    def require_member(self, selected: AuthorizedSupplyMember) -> None:
        if not isinstance(selected, AuthorizedSupplyMember) or selected not in self.members:
            raise SupplyUniverseError("Selected candidate is outside the authorized subset")

def _member_key(member: AuthorizedSupplyMember) -> tuple[str, int]:
    return member.route_id, member.route_version


def _unique_sorted(members: Sequence[AuthorizedSupplyMember]) -> None:
    keys = [_member_key(member) for member in members]
    if len(set(keys)) != len(keys):
        raise SupplyUniverseError("Duplicate route membership")


def _member_from_evidence(
    binding: SupplyRouteBinding,
    evidence: CurrentSupplyEvidence,
) -> AuthorizedSupplyMember:
    candidate = binding.candidate
    decision = evaluate_customer_supply(candidate, evidence.policy, evidence.commercial)
    if (evidence.candidate_sha256 != decision.candidate_sha256
            or evidence.decision != decision
            or not decision.eligible):
        raise SupplyUniverseError("AUTO.1A eligibility evidence is invalid or denied")
    if evidence.policy.status.value != "ACTIVE":
        raise SupplyUniverseError("Current customer supply policy is unavailable")
    return AuthorizedSupplyMember(
        candidate.organization_id, candidate.project_id, candidate.capability_id,
        candidate.logical_model_id, candidate.supplier_id, candidate.authority,
        binding.route_id, binding.route_version, evidence.authority_source_id,
        evidence.authority_source_version, evidence.policy.policy_id,
        evidence.policy.version, evidence.policy.evidence_sha256,
        evidence.commercial.evidence_id, evidence.commercial.authority_id,
        evidence.commercial.version, evidence.commercial.evidence_sha256,
        decision.candidate_sha256, decision.decision_sha256,
    )


@dataclass(frozen=True)
class AuthorizedSupplyUniverse:
    """Immutable authorized candidates for one scope/capability/logical model."""

    organization_id: str
    project_id: str
    capability_id: str
    logical_model_id: str
    members: tuple[AuthorizedSupplyMember, ...]
    authority_source_id: str
    authority_source_version: int
    policy_id: str
    policy_version: int
    policy_sha256: str

    def __post_init__(self) -> None:
        for field in ("organization_id", "project_id", "capability_id", "logical_model_id",
                      "authority_source_id", "policy_id"):
            _identifier(getattr(self, field), field)
        _version(self.authority_source_version, "authority source version")
        _version(self.policy_version, "policy version")
        _sha256(self.policy_sha256, "policy digest")
        members = tuple(self.members)
        if not members or any(not isinstance(member, AuthorizedSupplyMember) for member in members):
            raise SupplyUniverseError("Authorized supply universe is empty or invalid")
        _unique_sorted(members)
        for member in members:
            if (member.organization_id, member.project_id, member.capability_id,
                    member.logical_model_id, member.authority_source_id,
                    member.authority_source_version, member.policy_id, member.policy_version,
                    member.policy_sha256) != (
                    self.organization_id, self.project_id, self.capability_id,
                    self.logical_model_id, self.authority_source_id,
                    self.authority_source_version, self.policy_id, self.policy_version,
                    self.policy_sha256):
                raise SupplyUniverseError("Universe member authority or scope mismatch")
        object.__setattr__(self, "members", tuple(sorted(members, key=_member_key)))

    @classmethod
    def build(
        cls,
        bindings: Sequence[SupplyRouteBinding],
        authority_source: SupplyAuthoritySource | None,
    ) -> "AuthorizedSupplyUniverse":
        """Issue a universe only from current, matching server-owned evidence.

        Candidates with denied or unavailable AUTO.1A evidence are excluded.
        If no candidate can be proven eligible, construction fails closed.
        """
        if authority_source is None or not callable(getattr(authority_source, "resolve_current", None)):
            raise SupplyUniverseError("Trusted supply authority source is unavailable")
        bindings = tuple(bindings)
        if not bindings or any(not isinstance(item, SupplyRouteBinding) for item in bindings):
            raise SupplyUniverseError("Server candidate bindings are unavailable")
        _unique_bindings(bindings)
        first = bindings[0].candidate
        scope = (first.organization_id, first.project_id, first.capability_id, first.logical_model_id)
        if any((item.candidate.organization_id, item.candidate.project_id,
                item.candidate.capability_id, item.candidate.logical_model_id) != scope
               for item in bindings):
            raise SupplyUniverseError("Candidate bindings do not share one scope")

        members: list[AuthorizedSupplyMember] = []
        for binding in bindings:
            evidence = authority_source.resolve_current(binding.candidate)
            if evidence is None:
                continue
            try:
                members.append(_member_from_evidence(binding, evidence))
            except SupplyUniverseError:
                continue
        if not members:
            raise SupplyUniverseError("No candidate has proven current authorization")
        # A mixed policy snapshot or source revision cannot form one coherent universe.
        base = members[0]
        if any((member.authority_source_id, member.authority_source_version,
                member.policy_id, member.policy_version, member.policy_sha256) != (
                base.authority_source_id, base.authority_source_version,
                base.policy_id, base.policy_version, base.policy_sha256)
               for member in members):
            raise SupplyUniverseError("Candidate authority snapshots are inconsistent")
        # Rejected candidates stay out; the caller receives only proven members.
        return cls(*scope, tuple(members), base.authority_source_id,
                   base.authority_source_version, base.policy_id, base.policy_version,
                   base.policy_sha256)

    def evidence(self) -> dict[str, object]:
        return {
            "schema_version": UNIVERSE_SCHEMA_VERSION,
            "organization_id": self.organization_id,
            "project_id": self.project_id,
            "capability_id": self.capability_id,
            "logical_model_id": self.logical_model_id,
            "authority_source_id": self.authority_source_id,
            "authority_source_version": self.authority_source_version,
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "policy_sha256": self.policy_sha256,
            "members": [member.evidence() for member in self.members],
        }

    @property
    def binding_sha256(self) -> str:
        return _digest(self.evidence())

    def require_member(self, selected: AuthorizedSupplyMember) -> None:
        if not isinstance(selected, AuthorizedSupplyMember) or selected not in self.members:
            raise SupplyUniverseError("Selected candidate is outside the authorized universe")

    def narrow(self, members: Sequence[AuthorizedSupplyMember]) -> AuthorizedSupplySubset:
        """Return a bound subset; unknown candidates cannot be appended."""
        narrowed = tuple(members)
        if any(not isinstance(member, AuthorizedSupplyMember) or member not in self.members
               for member in narrowed):
            raise SupplyUniverseError("Downstream candidate expansion is forbidden")
        _unique_sorted(narrowed)
        return AuthorizedSupplySubset(self.binding_sha256, narrowed)

    def validate_subset(self, subset: AuthorizedSupplySubset) -> None:
        """Prove a downstream subset is an exact subset of this universe."""
        if (not isinstance(subset, AuthorizedSupplySubset)
                or subset.parent_universe_sha256 != self.binding_sha256):
            raise SupplyUniverseError("Downstream subset has no matching parent universe")
        if any(member not in self.members for member in subset.members):
            raise SupplyUniverseError("Downstream candidate expansion is forbidden")

    def validate_current(self, authority_source: SupplyAuthoritySource | None) -> None:
        """Recheck source currency and exact evidence before a protected handoff.

        The universe digest alone does not establish freshness. Missing source
        evidence or any changed policy/evidence binding invalidates the universe.
        """
        if authority_source is None or not callable(getattr(authority_source, "resolve_current", None)):
            raise SupplyUniverseError("Current supply authority cannot be established")
        for member in self.members:
            evidence = authority_source.resolve_current(member.route_binding.candidate)
            if evidence is None:
                raise SupplyUniverseError("Current supply authority cannot be established")
            current = _member_from_evidence(member.route_binding, evidence)
            if current != member:
                raise SupplyUniverseError("Supply authority evidence is stale or changed")


def _unique_bindings(bindings: Sequence[SupplyRouteBinding]) -> None:
    keys = [(item.candidate.organization_id, item.candidate.project_id,
             item.candidate.capability_id, item.candidate.logical_model_id,
             item.candidate.supplier_id, item.candidate.authority,
             item.route_id, item.route_version) for item in bindings]
    if len(set(keys)) != len(keys):
        raise SupplyUniverseError("Duplicate server candidate binding")
