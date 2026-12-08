"""Provider-neutral customer commercial price authority primitives.

This module answers what an already-authorized supply would cost a customer.
It deliberately does not grant supply, funding, credential, or route authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum
import hashlib
import json
from typing import Any, Iterable


class PriceAuthorityError(ValueError):
    """The price evidence is incomplete, ambiguous, or not applicable."""


class CommercialAuthorityKind(str, Enum):
    CUSTOMER_PROVIDER_TERMS = "CUSTOMER_PROVIDER_TERMS"
    JOUS_CUSTOMER_OFFER = "JOUS_CUSTOMER_OFFER"


class PriceEventKind(str, Enum):
    REVOKED = "REVOKED"
    SUPERSEDED_FOR_NEW_SELECTION = "SUPERSEDED_FOR_NEW_SELECTION"


class CommercialEvidenceType(str, Enum):
    CUSTOMER_ACCOUNT_TERMS = "CUSTOMER_ACCOUNT_TERMS"
    CUSTOMER_CONTRACT_SCHEDULE = "CUSTOMER_CONTRACT_SCHEDULE"
    VERIFIED_PUBLIC_PRICE_APPLICABILITY = "VERIFIED_PUBLIC_PRICE_APPLICABILITY"
    JOUS_APPROVED_OFFER = "JOUS_APPROVED_OFFER"
    PUBLIC_REFERENCE_ONLY = "PUBLIC_REFERENCE_ONLY"


@dataclass(frozen=True)
class PriceIdentity:
    authority_id: str
    version: int
    organization_id: str
    project_id: str | None
    logical_model_id: str
    logical_model_version: int
    supplier_id: str
    route_id: str
    route_version: int
    supply_authority: str
    authority_kind: CommercialAuthorityKind

    def __post_init__(self) -> None:
        for name in ("authority_id", "organization_id", "logical_model_id", "supplier_id", "route_id",
                     "supply_authority"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise PriceAuthorityError(f"{name} is required")
        if self.project_id is not None and (not isinstance(self.project_id, str) or not self.project_id.strip()):
            raise PriceAuthorityError("project_id must be absent or nonempty")
        for name in ("version", "logical_model_version", "route_version"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise PriceAuthorityError(f"{name} must be a positive integer")
        if not isinstance(self.authority_kind, CommercialAuthorityKind):
            raise PriceAuthorityError("unknown commercial authority kind")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise PriceAuthorityError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _money(value: Decimal | str | int, field: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise PriceAuthorityError(f"{field} must use exact decimal arithmetic")
    try:
        result = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PriceAuthorityError(f"invalid {field}") from exc
    if (not result.is_finite() or result < 0 or result >= Decimal("100000000")
            or result.as_tuple().exponent < -12):
        raise PriceAuthorityError(f"invalid {field}")
    with localcontext() as ctx:
        ctx.prec = 32
        return result.quantize(Decimal("0.000000000001"))


def _identity_payload(identity: PriceIdentity) -> dict[str, object]:
    return {
        "authority_id": identity.authority_id, "version": identity.version,
        "organization_id": identity.organization_id, "project_id": identity.project_id,
        "logical_model_id": identity.logical_model_id,
        "logical_model_version": identity.logical_model_version,
        "supplier_id": identity.supplier_id, "route_id": identity.route_id,
        "route_version": identity.route_version, "supply_authority": identity.supply_authority,
        "authority_kind": identity.authority_kind.value,
    }


@dataclass(frozen=True)
class CustomerCommercialPriceVersion:
    identity: PriceIdentity
    service_tier: str
    billing_basis: str
    currency: str
    input_rate_per_million: Decimal | str | int
    output_rate_per_million: Decimal | str | int
    cached_input_rate_per_million: Decimal | str | int | None
    request_fee_usd: Decimal | str | int | None
    request_fee_applicable: bool
    fee_basis_verified: bool
    source_id: str
    source_version: str
    evidence_reference: str
    evidence_digest: str
    evidence_type: CommercialEvidenceType
    approved: bool
    approved_by: str
    approved_at: datetime
    effective_from: datetime
    created_at: datetime
    valid_until: datetime | None = None
    authority_digest: str | None = None

    def __post_init__(self) -> None:
        i = self.identity
        for label, value in (("authority_id", i.authority_id), ("organization_id", i.organization_id),
                             ("logical_model_id", i.logical_model_id), ("supplier_id", i.supplier_id),
                             ("route_id", i.route_id), ("service_tier", self.service_tier),
                             ("source_id", self.source_id), ("source_version", self.source_version),
                             ("evidence_reference", self.evidence_reference), ("approved_by", self.approved_by)):
            if not isinstance(value, str) or not value.strip():
                raise PriceAuthorityError(f"{label} is required")
        if i.supply_authority not in {"CUSTOMER_AUTHORIZED", "JOUS_QUALIFIED"}:
            raise PriceAuthorityError("unknown supply authority")
        expected_kind = (CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS
                         if i.supply_authority == "CUSTOMER_AUTHORIZED"
                         else CommercialAuthorityKind.JOUS_CUSTOMER_OFFER)
        if i.authority_kind is not expected_kind:
            raise PriceAuthorityError("commercial evidence kind does not match its bound supply class")
        if not isinstance(self.evidence_type, CommercialEvidenceType):
            raise PriceAuthorityError("unknown commercial evidence type")
        customer_evidence = {CommercialEvidenceType.CUSTOMER_ACCOUNT_TERMS,
                             CommercialEvidenceType.CUSTOMER_CONTRACT_SCHEDULE,
                             CommercialEvidenceType.VERIFIED_PUBLIC_PRICE_APPLICABILITY}
        if (i.authority_kind is CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS
                and self.evidence_type not in customer_evidence):
            raise PriceAuthorityError("public/reference pricing alone is not customer price authority")
        if (i.authority_kind is CommercialAuthorityKind.JOUS_CUSTOMER_OFFER
                and self.evidence_type is not CommercialEvidenceType.JOUS_APPROVED_OFFER):
            raise PriceAuthorityError("Jous customer offer requires Jous commercial approval evidence")
        if self.currency != "USD" or self.billing_basis != "token_linear_customer_price_v1":
            raise PriceAuthorityError("unsupported currency or billing basis")
        for name in ("input_rate_per_million", "output_rate_per_million"):
            object.__setattr__(self, name, _money(getattr(self, name), name))
        if self.cached_input_rate_per_million is not None:
            object.__setattr__(self, "cached_input_rate_per_million",
                               _money(self.cached_input_rate_per_million, "cached input rate"))
        if not isinstance(self.request_fee_applicable, bool) or not isinstance(self.fee_basis_verified, bool):
            raise PriceAuthorityError("fee applicability and verification must be explicit booleans")
        if self.request_fee_applicable:
            if self.request_fee_usd is None or not self.fee_basis_verified:
                raise PriceAuthorityError("applicable request fee requires verified fee evidence")
            object.__setattr__(self, "request_fee_usd", _money(self.request_fee_usd, "request fee"))
        elif self.request_fee_usd is not None:
            raise PriceAuthorityError("non-applicable request fee must be absent")
        if (not isinstance(self.evidence_digest, str) or len(self.evidence_digest) != 64
                or any(c not in "0123456789abcdef" for c in self.evidence_digest)):
            raise PriceAuthorityError("evidence digest must be lowercase SHA-256 hex")
        approved_at, effective_from = _utc(self.approved_at), _utc(self.effective_from)
        valid_until = _utc(self.valid_until) if self.valid_until is not None else None
        created_at = _utc(self.created_at)
        if (self.approved is not True or approved_at > effective_from or created_at < approved_at
                or (valid_until and valid_until <= effective_from)):
            raise PriceAuthorityError("price authority is unapproved or has an invalid effective interval")
        object.__setattr__(self, "approved_at", approved_at)
        object.__setattr__(self, "effective_from", effective_from)
        object.__setattr__(self, "valid_until", valid_until)
        object.__setattr__(self, "created_at", created_at)
        digest = hashlib.sha256(self.canonical_evidence().encode("utf-8")).hexdigest()
        if self.authority_digest is not None and self.authority_digest != digest:
            raise PriceAuthorityError("authority digest does not bind the schedule")
        object.__setattr__(self, "authority_digest", digest)

    def canonical_evidence(self) -> str:
        def dec(v):
            return format(v, "f") if isinstance(v, Decimal) else v
        payload = {
            "schema_version": "jous.customer-commercial-price.v1",
            **_identity_payload(self.identity), "service_tier": self.service_tier,
            "billing_basis": self.billing_basis, "currency": self.currency,
            "input_rate_per_million": dec(self.input_rate_per_million),
            "cached_input_rate_per_million": dec(self.cached_input_rate_per_million),
            "output_rate_per_million": dec(self.output_rate_per_million),
            "request_fee_usd": dec(self.request_fee_usd),
            "request_fee_applicable": self.request_fee_applicable,
            "fee_basis_verified": self.fee_basis_verified, "source_id": self.source_id,
            "source_version": self.source_version, "evidence_reference": self.evidence_reference,
            "evidence_digest": self.evidence_digest, "evidence_type": self.evidence_type.value,
            "approved": self.approved,
            "approved_by": self.approved_by, "approved_at": self.approved_at.isoformat(),
            "effective_from": self.effective_from.isoformat(),
            "valid_until": self.valid_until.isoformat() if self.valid_until else None,
            "created_at": self.created_at.isoformat(),
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    def cepc(self, input_token_bound: int, output_allowance: int) -> Decimal:
        if (isinstance(input_token_bound, bool) or isinstance(output_allowance, bool)
                or not isinstance(input_token_bound, int) or not isinstance(output_allowance, int)
                or min(input_token_bound, output_allowance) < 0
                or max(input_token_bound, output_allowance) > 2_147_483_647):
            raise PriceAuthorityError("token bounds must be nonnegative integers")
        with localcontext() as ctx:
            ctx.prec = 50
            amount = (Decimal(input_token_bound) * self.input_rate_per_million
                      + Decimal(output_allowance) * self.output_rate_per_million) / Decimal(1_000_000)
            if self.request_fee_applicable:
                amount += self.request_fee_usd
            return amount


@dataclass(frozen=True)
class AuthorizedCEPCCandidate:
    """Internal join of an already-authorized member, route and customer price."""

    authorized_member: Any
    route_candidate: Any
    supplier_pricing_version_id: str
    supplier_estimated_cost_usd: Decimal
    price_authority: CustomerCommercialPriceVersion
    customer_effective_cost_usd: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        member, candidate, authority = self.authorized_member, self.route_candidate, self.price_authority
        if not hasattr(member, "binding_sha256") or not hasattr(candidate, "route"):
            raise PriceAuthorityError("authorized CEPC candidate requires exact server objects")
        route, identity = candidate.route, authority.identity
        if (member.organization_id, member.project_id, member.logical_model_id, member.supplier_id,
            member.supply_authority.value, member.route_id, member.route_version) != (
            identity.organization_id, identity.project_id, identity.logical_model_id,
            identity.supplier_id, identity.supply_authority, identity.route_id, identity.route_version):
            raise PriceAuthorityError("commercial price does not match exact authorized member")
        if (route.route_id, route.version, route.supplier_id, route.logical_model_id,
            route.logical_model_version, candidate.supply_authority.value) != (
            identity.route_id, identity.route_version, identity.supplier_id, identity.logical_model_id,
            identity.logical_model_version, identity.supply_authority):
            raise PriceAuthorityError("commercial price does not match exact route candidate")
        if (candidate.pricing is None or
                candidate.pricing.route_id != route.route_id or
                candidate.pricing.route_version != route.version):
            raise PriceAuthorityError("supplier price prerequisite is missing or mismatched")
        if (not isinstance(self.supplier_pricing_version_id, str)
                or self.supplier_pricing_version_id != candidate.pricing.pricing_version_id):
            raise PriceAuthorityError("supplier pricing identity mismatch")
        object.__setattr__(self, "supplier_estimated_cost_usd", _decision_money(
            self.supplier_estimated_cost_usd, "supplier estimate"))
        object.__setattr__(self, "customer_effective_cost_usd", _decision_money(
            self.customer_effective_cost_usd, "customer effective cost"))
        if self.currency != "USD":
            raise PriceAuthorityError("AUTO CEPC currency must be USD")


def _decision_money(value: Decimal | str | int, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise PriceAuthorityError(f"{field} must use exact Decimal arithmetic")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise PriceAuthorityError(f"invalid {field}") from None
    if not amount.is_finite() or amount < 0 or amount.adjusted() >= 20 or max(0, -amount.as_tuple().exponent) > 18:
        raise PriceAuthorityError(f"{field} exceeds RouteDecision numeric(38,18)")
    return amount


@dataclass(frozen=True)
class PriceAuthorityEvent:
    event_id: str
    kind: PriceEventKind
    authority_id: str
    authority_version: int
    authority_digest: str
    occurred_at: datetime
    evidence_reference: str
    evidence_digest: str
    replacement_id: str | None = None
    replacement_version: int | None = None
    replacement_digest: str | None = None
    effective_boundary: datetime | None = None
    dispatch_honor_until: datetime | None = None

    def __post_init__(self) -> None:
        for field in ("event_id", "authority_id", "evidence_reference"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise PriceAuthorityError(f"{field} is required")
        if not isinstance(self.kind, PriceEventKind):
            raise PriceAuthorityError("unknown customer price event kind")
        if isinstance(self.authority_version, bool) or not isinstance(self.authority_version, int):
            raise PriceAuthorityError("invalid event authority version")
        digests = (self.authority_digest, self.evidence_digest,
                   self.replacement_digest) if self.replacement_digest is not None else (
                       self.authority_digest, self.evidence_digest)
        if (self.authority_version <= 0 or any(not isinstance(d, str) or len(d) != 64 or
                any(c not in "0123456789abcdef" for c in d) for d in digests)):
            raise PriceAuthorityError("invalid event authority/evidence binding")
        object.__setattr__(self, "occurred_at", _utc(self.occurred_at))
        if self.kind is PriceEventKind.REVOKED:
            if any(v is not None for v in (self.replacement_id, self.replacement_version,
                                           self.replacement_digest, self.effective_boundary,
                                           self.dispatch_honor_until)):
                raise PriceAuthorityError("revocation cannot carry supersession fields")
        else:
            if not all((self.replacement_id, self.replacement_version, self.replacement_digest,
                        self.effective_boundary, self.dispatch_honor_until)):
                raise PriceAuthorityError("supersession requires exact replacement and honoring boundary")
            if (isinstance(self.replacement_version, bool) or not isinstance(self.replacement_version, int)
                    or self.replacement_version <= self.authority_version
                    or not isinstance(self.replacement_id, str) or not self.replacement_id.strip()):
                raise PriceAuthorityError("replacement version must increase")
            boundary, honor = _utc(self.effective_boundary), _utc(self.dispatch_honor_until)
            if honor < boundary or self.occurred_at > boundary:
                raise PriceAuthorityError("dispatch honor deadline precedes supersession")
            object.__setattr__(self, "effective_boundary", boundary)
            object.__setattr__(self, "dispatch_honor_until", honor)


def select_price_version(versions: Iterable[CustomerCommercialPriceVersion], *,
                         organization_id: str, project_id: str | None, logical_model_id: str,
                         logical_model_version: int, supplier_id: str, route_id: str,
                         route_version: int, supply_authority: str, service_tier: str,
                         at: datetime, events: Iterable[PriceAuthorityEvent] = ()) -> CustomerCommercialPriceVersion:
    at = _utc(at)
    versions, events = tuple(versions), tuple(events)
    _validate_event_bindings(versions, events)
    applicable = []
    for version in versions:
        i = version.identity
        if (i.organization_id, i.logical_model_id, i.logical_model_version, i.supplier_id,
            i.route_id, i.route_version, i.supply_authority, version.service_tier) != (
            organization_id, logical_model_id, logical_model_version, supplier_id, route_id,
            route_version, supply_authority, service_tier):
            continue
        if i.project_id not in (None, project_id) or version.effective_from > at or (
                version.valid_until is not None and at >= version.valid_until):
            continue
        bound_events = [e for e in events if (e.authority_id, e.authority_version, e.authority_digest) ==
                        (i.authority_id, i.version, version.authority_digest)]
        if any(e.kind is PriceEventKind.REVOKED and e.occurred_at <= at for e in bound_events):
            continue
        if any(e.kind is PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION and at >= e.effective_boundary
               for e in bound_events):
            continue
        applicable.append(version)
    if not applicable:
        raise PriceAuthorityError("no current applicable customer price authority")
    project = [v for v in applicable if v.identity.project_id == project_id and project_id is not None]
    winners = project or [v for v in applicable if v.identity.project_id is None]
    if len(winners) != 1:
        raise PriceAuthorityError("ambiguous customer price authority at winning scope")
    return winners[0]


def _validate_event_bindings(versions, events) -> None:
    by_identity = {(v.identity.authority_id, v.identity.version, v.authority_digest): v for v in versions}
    for event in events:
        old = by_identity.get((event.authority_id, event.authority_version, event.authority_digest))
        if old is None or event.kind is PriceEventKind.REVOKED:
            continue
        replacement = by_identity.get((event.replacement_id, event.replacement_version,
                                       event.replacement_digest))
        if replacement is None:
            raise PriceAuthorityError("supersession replacement is not present in trusted authority evidence")
        oi, ni = old.identity, replacement.identity
        old_binding = (oi.organization_id, oi.project_id, oi.logical_model_id, oi.logical_model_version,
                       oi.supplier_id, oi.route_id, oi.route_version, oi.supply_authority, oi.authority_kind,
                       old.service_tier, old.billing_basis, old.currency)
        new_binding = (ni.organization_id, ni.project_id, ni.logical_model_id, ni.logical_model_version,
                       ni.supplier_id, ni.route_id, ni.route_version, ni.supply_authority, ni.authority_kind,
                       replacement.service_tier, replacement.billing_basis, replacement.currency)
        if (old_binding != new_binding or replacement.effective_from > event.effective_boundary
                or (replacement.valid_until is not None and event.effective_boundary >= replacement.valid_until)
                or (old.valid_until is not None and event.dispatch_honor_until > old.valid_until)
                or old.effective_from >= event.effective_boundary):
            raise PriceAuthorityError("supersession does not bind matching valid price versions")


def validate_price_for_dispatch(version: CustomerCommercialPriceVersion, *, at: datetime,
                                events: Iterable[PriceAuthorityEvent],
                                selected_at: datetime,
                                versions: Iterable[CustomerCommercialPriceVersion] = ()) -> None:
    at, selected_at = _utc(at), _utc(selected_at)
    if at < selected_at or version.effective_from > selected_at:
        raise PriceAuthorityError("invalid price decision time")
    if version.valid_until is not None and at >= version.valid_until:
        raise PriceAuthorityError("price authority expired")
    bound_events = [e for e in events if (e.authority_id, e.authority_version, e.authority_digest) ==
                    (version.identity.authority_id, version.identity.version, version.authority_digest)]
    versions = tuple(versions)
    if any(e.kind is PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION for e in bound_events):
        if version not in versions:
            raise PriceAuthorityError("supersession validation requires trusted replacement evidence")
        _validate_event_bindings(versions, bound_events)
    if any(e.kind is PriceEventKind.REVOKED and e.occurred_at <= at for e in bound_events):
        raise PriceAuthorityError("price authority revoked")
    for event in bound_events:
        if event.kind is PriceEventKind.SUPERSEDED_FOR_NEW_SELECTION:
            if selected_at >= event.effective_boundary or at >= event.dispatch_honor_until:
                raise PriceAuthorityError("selected price is outside its dispatch honoring interval")
            if version.valid_until is not None and event.dispatch_honor_until > version.valid_until:
                raise PriceAuthorityError("dispatch honor deadline exceeds original validity")


@dataclass(frozen=True)
class ValidatedCommercialPriceEvidence:
    """Exact immutable customer-price evidence validated for one dispatch."""

    authority_id: str
    authority_version: int
    authority_digest: str
    authority_kind: str
    customer_effective_cost_usd: Decimal
    organization_id: str
    project_id: str | None
    dispatch_project_id: str
    logical_model_id: str
    logical_model_version: int
    supplier_id: str
    route_id: str
    route_version: int
    supply_authority: str
    service_tier: str
    selected_at: datetime
    validated_at: datetime


async def validate_exact_price_authority_for_dispatch(
    source: Any, *, authority_id: str, authority_version: int, authority_digest: str,
    customer_effective_cost_usd: Decimal | str, organization_id: str, project_id: str,
    logical_model_id: str, logical_model_version: int, supplier_id: str, route_id: str,
    route_version: int, supply_authority: str, service_tier: str,
    input_token_bound: int, output_allowance: int, selected_at: datetime,
    at: datetime,
) -> ValidatedCommercialPriceEvidence:
    """Load and validate one exact persisted price authority; never select a price.

    ``source`` is the trusted server-owned dispatch unit. It must expose a
    bounded exact-identity read and cannot be supplied by the task/request.
    """
    try:
        loader = getattr(source, "customer_commercial_price_dispatch_inputs", None)
        if not callable(loader):
            raise PriceAuthorityError("trusted dispatch price source is unavailable")
        versions, events = await loader(authority_id, authority_version, organization_id)
        versions, events = tuple(versions), tuple(events)
        if not isinstance(authority_id, str) or not authority_id or type(authority_version) is not int:
            raise PriceAuthorityError("persisted price authority identity is malformed")
        if len(authority_digest) != 64 or any(c not in "0123456789abcdef" for c in authority_digest):
            raise PriceAuthorityError("persisted price authority digest is malformed")
        exact = [v for v in versions if (v.identity.authority_id, v.identity.version,
                                         v.authority_digest) ==
                 (authority_id, authority_version, authority_digest)]
        if len(exact) != 1:
            raise PriceAuthorityError("exact commercial price authority is missing or ambiguous")
        version = exact[0]
        identity = version.identity
        if (identity.authority_id, identity.version, version.authority_digest,
            identity.organization_id, identity.logical_model_id,
            identity.logical_model_version, identity.supplier_id, identity.route_id,
            identity.route_version, identity.supply_authority, version.service_tier) != (
            authority_id, authority_version, authority_digest, organization_id,
            logical_model_id, logical_model_version, supplier_id, route_id, route_version,
            supply_authority, service_tier):
            raise PriceAuthorityError("commercial price authority does not match dispatch identity")
        if identity.project_id not in (None, project_id):
            raise PriceAuthorityError("commercial price authority project scope does not match dispatch")
        validate_price_for_dispatch(version, at=at, events=events, selected_at=selected_at,
                                    versions=versions)
        expected_amount = _decision_money(customer_effective_cost_usd,
                                           "persisted customer effective cost")
        derived_amount = version.cepc(input_token_bound, output_allowance)
        if derived_amount != expected_amount:
            raise PriceAuthorityError("persisted customer effective cost does not match exact authority")
        return ValidatedCommercialPriceEvidence(
            authority_id=authority_id, authority_version=authority_version,
            authority_digest=authority_digest, authority_kind=identity.authority_kind.value,
            customer_effective_cost_usd=derived_amount,
            organization_id=organization_id, project_id=identity.project_id,
            dispatch_project_id=project_id,
            logical_model_id=logical_model_id, logical_model_version=logical_model_version,
            supplier_id=supplier_id, route_id=route_id, route_version=route_version,
            supply_authority=supply_authority, service_tier=service_tier,
            selected_at=_utc(selected_at), validated_at=_utc(at),
        )
    except PriceAuthorityError:
        raise
    except Exception:
        # Source, parsing, or lifecycle failures all deny dispatch without
        # leaking provider/database details into the public error surface.
        raise PriceAuthorityError("commercial price authority validation failed") from None


def assert_validated_price_identity(
    evidence: ValidatedCommercialPriceEvidence, *, member: Any, task: Any,
    decision: Any, route: Any,
) -> None:
    """Final local-only check; never reads the authority source or reruns currentness."""
    from decimal import Decimal
    identity = evidence
    member_authority = getattr(getattr(member, "supply_authority", None), "value", None)
    persisted_digest = decision.get("customer_price_authority_digest")
    if isinstance(persisted_digest, (bytes, bytearray, memoryview)):
        persisted_digest = bytes(persisted_digest).hex()
    amount = decision.get("customer_effective_cost_usd")
    try:
        amount = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError):
        raise PriceAuthorityError("persisted CEPC binding changed after validation") from None
    if (identity.organization_id, identity.dispatch_project_id, identity.logical_model_id,
        identity.supplier_id, identity.route_id, identity.route_version,
        identity.supply_authority) != (
        str(task.organization_id), str(task.project_id), task.logical_model_id,
        getattr(member, "supplier_id", None), getattr(member, "route_id", None),
        getattr(member, "route_version", None), member_authority):
        raise PriceAuthorityError("validated commercial price no longer matches AUTO member")
    if identity.project_id not in (None, str(task.project_id)):
        raise PriceAuthorityError("validated commercial price project scope changed")
    expected_kind = (CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS.value
                     if member_authority == "CUSTOMER_AUTHORIZED"
                     else CommercialAuthorityKind.JOUS_CUSTOMER_OFFER.value
                     if member_authority == "JOUS_QUALIFIED" else None)
    if identity.authority_kind != expected_kind:
        raise PriceAuthorityError("validated commercial authority kind changed")
    if (identity.route_id, identity.route_version, identity.supplier_id,
        identity.logical_model_id) != (
        getattr(route, "route_id", None), getattr(route, "version", 1),
        getattr(route, "supplier_id", None), getattr(route, "logical_model_id", None)):
        raise PriceAuthorityError("validated commercial price no longer matches dispatch route")
    if (identity.service_tier != decision.get("service_tier")
            or identity.logical_model_version != decision.get("logical_model_version")):
        raise PriceAuthorityError("validated commercial price no longer matches RouteDecision scope")
    if (identity.authority_id, identity.authority_version, identity.authority_digest,
        identity.customer_effective_cost_usd) != (
        decision.get("customer_price_authority_id"),
        decision.get("customer_price_authority_version"), persisted_digest, amount):
        raise PriceAuthorityError("validated commercial price no longer matches RouteDecision")
