"""Server-owned route candidate evaluation for task dispatch.

The client request contains no route authority. Candidates are supplied by the
server catalog and evaluated by the frozen V1.3 economics contracts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import inspect
from typing import Any, Mapping, Sequence

from jous_supply.registry import (HF_ROUTE, OPENAI_CUSTOMER_DIRECT_ROUTE,
                                  admission_compatibility_id)

from .route_economics import (
    EconomicObjective,
    LogicalModelVersion,
    PricingVersion,
    RouteDecision,
    RouteVersion,
    _LEGACY_CONTEXT_ADMISSION,
    _LEGACY_ECONOMIC_QUANTITY,
    decide_routes,
    evaluate_route,
)
from .authorized_supply_universe import (
    AuthorizedSupplyMember,
    AuthorizedSupplyUniverse,
    SupplyAuthoritySource,
    SupplyCandidate,
    SupplyRouteBinding,
    SupplyUniverseError,
)
from .customer_supply_policy import SupplyAuthority
from .customer_commercial_price_authority import (
    AuthorizedCEPCCandidate,
    select_price_version,
)


class RouteSelectionMode(StrEnum):
    """Server-owned selection mode; never accepted as task/request input."""

    NON_AUTO = "NON_AUTO"
    AUTO = "AUTO"


@dataclass(frozen=True)
class RouteCandidate:
    dispatch_route: Any
    route: RouteVersion
    pricing: PricingVersion | None
    funding_binding: Mapping[str, Any] | None
    provider_binding: Mapping[str, Any] | None = None
    # These are server-owned route-contract fields. Legacy NON_AUTO callers
    # may omit them; AUTO rejects incomplete metadata.
    supply_authority: SupplyAuthority | None = None
    capability_id: str | None = None


@dataclass(frozen=True)
class RouteSelection:
    candidate: RouteCandidate
    decision: RouteDecision
    mode: RouteSelectionMode = RouteSelectionMode.NON_AUTO
    authorized_universe_sha256: str | None = None
    authorized_member: AuthorizedSupplyMember | None = None
    cepc_candidate: AuthorizedCEPCCandidate | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, RouteSelectionMode):
            raise ValueError("Unknown server route-selection mode")
        if self.mode is RouteSelectionMode.AUTO:
            if (not isinstance(self.authorized_member, AuthorizedSupplyMember)
                    or not isinstance(self.authorized_universe_sha256, str)):
                raise ValueError("AUTO selection requires its exact authorized member")
            if (self.decision.objective is not EconomicObjective.CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1
                    or not isinstance(self.cepc_candidate, AuthorizedCEPCCandidate)
                    or self.cepc_candidate.authorized_member != self.authorized_member
                    or self.cepc_candidate.route_candidate is not self.candidate):
                raise ValueError("AUTO selection requires the exact CEPC-resolved member")
        elif (self.authorized_member is not None or self.authorized_universe_sha256 is not None
              or self.cepc_candidate is not None):
            raise ValueError("NON_AUTO selection cannot carry AUTO authority")


def _single_route_capability(route: RouteVersion) -> str | None:
    """Carry an exact existing capability only when the route names one."""
    return route.capabilities[0] if len(route.capabilities) == 1 else None


async def _maybe_await(value):
    return await value if inspect.isawaitable(value) else value


def _authorized_candidates(
    candidates: Sequence[RouteCandidate],
    universe: AuthorizedSupplyUniverse,
    authority_source: SupplyAuthoritySource,
    *,
    organization_id: str,
    project_id: str,
    capability_id: str,
    logical_model_id: str,
    required_capabilities: Sequence[str],
) -> tuple[tuple[RouteCandidate, AuthorizedSupplyMember], ...]:
    """Narrow server candidates to exact, current universe members pre-ranking."""
    if (universe.organization_id, universe.project_id, universe.capability_id,
            universe.logical_model_id) != (
            organization_id, project_id, capability_id, logical_model_id):
        raise SupplyUniverseError("AUTO universe scope does not match selection scope")

    matched: list[tuple[RouteCandidate, AuthorizedSupplyMember]] = []
    for candidate in candidates:
        if not isinstance(candidate, RouteCandidate):
            continue
        route = candidate.route
        dispatch_route = candidate.dispatch_route
        if (not isinstance(candidate.supply_authority, SupplyAuthority)
                or candidate.capability_id != capability_id
                or candidate.capability_id not in required_capabilities
                or candidate.capability_id not in route.capabilities
                or (route.logical_model_id, route.supplier_id) !=
                   (logical_model_id, getattr(dispatch_route, "supplier_id", None))
                or route.route_id != getattr(dispatch_route, "route_id", None)
                or getattr(dispatch_route, "logical_model_id", None) != logical_model_id):
            continue
        binding = SupplyRouteBinding(
            SupplyCandidate(organization_id, project_id, candidate.capability_id,
                           route.logical_model_id, route.supplier_id,
                           candidate.supply_authority),
            route.route_id, route.version,
        )
        exact = [member for member in universe.members if member.route_binding == binding]
        if len(exact) == 1:
            matched.append((candidate, exact[0]))

    subset = universe.narrow(tuple(member for _, member in matched))
    universe.validate_subset(subset)
    # The digest is only a binding. Recheck against the trusted server source
    # immediately before passing even one route to the ranking function.
    universe.validate_current(authority_source)
    return tuple((candidate, member) for candidate, member in matched if member in subset.members)


def _logical_model(logical_model_id: str) -> LogicalModelVersion:
    if logical_model_id != HF_ROUTE.logical_model_id:
        raise ValueError("Unsupported logical model")
    return LogicalModelVersion(
        logical_model_id=logical_model_id,
        version=1,
        display_name="Jous general text",
        model_authority_id="jous.text.general.v1",
        required_capabilities=("text_generation",),
        context_capacity=32768,
        max_output_allowance=1024,
        status="approved",
    )


def _route_version(route: Any) -> RouteVersion:
    # The current catalog contains one explicitly pinned HF gateway route.
    # Its admission state is copied verbatim; this code cannot open the gate.
    return RouteVersion(
        route_id=route.route_id,
        version=1,
        logical_model_id=route.logical_model_id,
        logical_model_version=1,
        supplier_id=route.supplier_id,
        supplier_native_model_id=route.supplier_native_model_id,
        underlying_provider=route.underlying_provider,
        route_kind="gateway",
        gateway_id="hugging_face_inference_providers",
        provider_selection="pinned",
        service_tier="standard",
        capabilities=("text_generation",),
        context_capacity=32768,
        operational_enabled=route.implemented,
        admission_authorized=route.real_execution_eligible,
        token_authority_status="unresolved",
        route_authority_id=route.admission_version,
        admission_compatibility_id=admission_compatibility_id(route),
    )


def _pricing(row: Mapping[str, Any] | None) -> PricingVersion | None:
    if row is None:
        return None
    return PricingVersion(
        pricing_version_id=str(row["pricing_version_id"]),
        route_id=str(row["route_id"]),
        route_version=int(row["route_version"]),
        service_tier=str(row["service_tier"]),
        currency=str(row["currency"]),
        input_price_per_1m=row["input_price_per_1m"],
        output_price_per_1m=row["output_price_per_1m"],
        provider_request_fee=row["provider_request_fee_usd"],
        gateway_request_fee=row["gateway_request_fee_usd"],
        fee_basis_verified=bool(row["fee_basis_verified"]),
        source_type=str(row["source_type"]),
        source_evidence_id=str(row["source_evidence_id"]),
        reviewed_at=row["reviewed_at"],
        effective_from=row["effective_from"],
        valid_until=row["valid_until"],
        status=str(row["pricing_status"]),
        billing_basis=str(row["billing_basis"]),
        provider_fee_applicable=bool(row["provider_fee_applicable"]),
        gateway_fee_applicable=bool(row["gateway_fee_applicable"]),
        revoked=bool(row["revoked"]),
        cached_input_price_per_1m=row.get("cached_input_price_per_1m"),
    )


class ServerRouteSelector:
    """Evaluates only server-catalog candidates and persisted authority inputs."""

    def __init__(self, candidate_source=None, *, mode: RouteSelectionMode = RouteSelectionMode.NON_AUTO,
                 authorized_universe_source=None,
                 supply_authority_source: SupplyAuthoritySource | None = None,
                 commercial_price_source=None):
        if not isinstance(mode, RouteSelectionMode):
            raise ValueError("Route selection mode must be server-configured")
        self._candidate_source = candidate_source or self._database_candidates
        self._mode = mode
        self._authorized_universe_source = authorized_universe_source
        self._supply_authority_source = supply_authority_source
        self._commercial_price_source = commercial_price_source or self._database_commercial_prices

    @property
    def mode(self) -> RouteSelectionMode:
        return self._mode

    def validate_dispatch_member(
        self, member: AuthorizedSupplyMember, logical_model_version: int | None = None,
    ) -> None:
        """Revalidate one persisted AUTO member against trusted server authority."""
        if self._mode is not RouteSelectionMode.AUTO or self._supply_authority_source is None:
            raise SupplyUniverseError("AUTO current authority is unavailable")
        if not isinstance(member, AuthorizedSupplyMember):
            raise SupplyUniverseError("AUTO dispatch member is invalid")
        model = _logical_model(member.logical_model_id)
        if (member.capability_id not in model.required_capabilities
                or (logical_model_version is not None
                    and logical_model_version != model.version)):
            raise SupplyUniverseError("AUTO dispatch capability is unsupported")
        # Build through the frozen AUTO.1A/B-1 evaluator so current evidence is
        # re-derived by the trusted source and compared as the exact member.
        try:
            current = AuthorizedSupplyUniverse.build((member.route_binding,), self._supply_authority_source)
        except Exception:
            raise SupplyUniverseError("AUTO dispatch authority is unavailable") from None
        if current.members != (member,):
            raise SupplyUniverseError("AUTO dispatch authority is stale or changed")

    async def _database_candidates(self, unit, logical_model_id, organization_id, at):
        if logical_model_id != HF_ROUTE.logical_model_id:
            return ()
        openai_source = getattr(unit, "openai_route_candidate", None)
        if openai_source is not None:
            openai = await openai_source(organization_id, at)
            if openai is not None:
                connection, grant, price_row, funding = openai
                from .openai_route_qualification import OPENAI_ROUTE_QUALIFICATION
                route = OPENAI_ROUTE_QUALIFICATION.route_version_contract()
                return (RouteCandidate(
                    dispatch_route=OPENAI_CUSTOMER_DIRECT_ROUTE,
                    route=route,
                    pricing=_pricing(price_row),
                    funding_binding=funding,
                    provider_binding={
                        "organization_id": str(connection.organization_id),
                        "connection_id": str(connection.id),
                        "credential_version": connection.credential_version,
                        "transmission_authorization_id": str(grant.id),
                        "transmission_authorization_version": grant.authorization_version,
                    },
                    supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED,
                    capability_id=_single_route_capability(route),
                ),)
        pricing_row, funding_rows = await unit.route_economic_inputs(
            HF_ROUTE.route_id, 1, organization_id, at
        )
        # Ambiguous funding authority is fail-closed. Never pick a latest row
        # or let the request choose one; the processor revalidates the binding.
        funding = funding_rows[0] if len(funding_rows) == 1 else None
        if funding is None:
            return ()
        route = _route_version(HF_ROUTE)
        return (RouteCandidate(
            dispatch_route=HF_ROUTE,
            route=route,
            pricing=_pricing(pricing_row),
            funding_binding=funding,
            supply_authority=SupplyAuthority.JOUS_QUALIFIED,
            capability_id=_single_route_capability(route),
        ),)

    async def _database_commercial_prices(self, unit, candidate, member, at):
        source = getattr(unit, "customer_commercial_price_inputs", None)
        if source is None:
            return (), ()
        return await _maybe_await(source(
            member.organization_id, member.project_id, member.logical_model_id,
            candidate.route.logical_model_version, member.supplier_id,
            member.route_id, member.route_version, at))

    @staticmethod
    def _cepc_reason(error: Exception) -> str:
        message = str(error).lower()
        if "ambiguous" in message:
            return "CUSTOMER_CEPC_AMBIGUOUS"
        if "unsupported" in message or "currency" in message or "billing" in message:
            return "CUSTOMER_CEPC_UNSUPPORTED"
        if "no current" in message or "not found" in message:
            return "CUSTOMER_CEPC_UNAVAILABLE"
        return "CUSTOMER_CEPC_INVALID"

    async def select(
        self,
        unit,
        logical_model_id: str,
        organization_id,
        *,
        decision_time: datetime,
        input_token_bound: int,
        output_allowance: int = 1024,
        context_admission=_LEGACY_CONTEXT_ADMISSION,
        economic_quantity=_LEGACY_ECONOMIC_QUANTITY,
        admission_evidence_sha256: bytes | None = None,
        openai_admission_binding: Mapping[str, Any] | None = None,
    ) -> RouteSelection | None:
        model = _logical_model(logical_model_id)
        universe = None
        if self._mode is RouteSelectionMode.AUTO:
            # The AUTO path is server-selected only. An absent trusted source,
            # universe, or canonical capability binding blocks before candidate
            # ranking; request/task fields cannot choose NON_AUTO mode.
            if (self._authorized_universe_source is None
                    or self._supply_authority_source is None
                    or len(model.required_capabilities) != 1):
                return None
            project = getattr(unit, "project", None)
            project_id = getattr(project, "id", None)
            if project_id is None:
                return None
            capability_id = model.required_capabilities[0]
            try:
                universe = await _maybe_await(self._authorized_universe_source(
                    unit, str(organization_id), str(project_id), capability_id,
                    logical_model_id, decision_time))
            except Exception:
                return None
            if not isinstance(universe, AuthorizedSupplyUniverse):
                return None

        candidates: Sequence[RouteCandidate] = await self._candidate_source(
            unit, logical_model_id, organization_id, decision_time
        )
        ranking_candidates = candidates
        authorized_matches: tuple[tuple[RouteCandidate, AuthorizedSupplyMember], ...] = ()
        cepc_candidates: dict[str, AuthorizedCEPCCandidate] = {}
        cepc_inputs: dict[str, tuple] = {}
        cepc_reasons: dict[str, str] = {}
        member_digests: dict[str, str] = {}
        if self._mode is RouteSelectionMode.AUTO:
            try:
                authorized_matches = _authorized_candidates(
                    candidates, universe, self._supply_authority_source,
                    organization_id=str(organization_id),
                    project_id=str(project_id), capability_id=capability_id,
                    logical_model_id=logical_model_id,
                    required_capabilities=model.required_capabilities,
                )
                ranking_candidates = tuple(candidate for candidate, _ in authorized_matches)
            except Exception:
                return None
            if not ranking_candidates:
                return None
            member_by_candidate = {id(candidate): member for candidate, member in authorized_matches}
            # AUTO admits only operational survivors to the economic ranking
            # seam. evaluate_route is the existing pure gate; route_economics
            # itself remains unchanged and performs the final deterministic rank.
            try:
                technical_candidates = tuple(
                    candidate for candidate in ranking_candidates
                    if evaluate_route(
                        candidate.route, model, decision_time=decision_time,
                        input_token_bound=input_token_bound,
                        output_allowance=output_allowance,
                        context_admission=context_admission,
                        economic_quantity=economic_quantity,
                        pricing=candidate.pricing,
                    ).operational_eligible
                )
            except Exception:
                return None
            if not technical_candidates:
                return None
            # Supplier/reference pricing remains a required existing route
            # prerequisite, but its amount is never passed as AUTO's rank.
            for candidate in ranking_candidates:
                member = member_by_candidate[id(candidate)]
                member_digests[candidate.route.route_id] = member.binding_sha256
            for candidate in technical_candidates:
                member = member_by_candidate[id(candidate)]
                try:
                    evaluation = evaluate_route(
                        candidate.route, model, decision_time=decision_time,
                        input_token_bound=input_token_bound, output_allowance=output_allowance,
                        context_admission=context_admission, economic_quantity=economic_quantity,
                        pricing=candidate.pricing)
                    if not evaluation.eligible or evaluation.estimated_cost is None or candidate.pricing is None:
                        continue
                    versions, events = await _maybe_await(self._commercial_price_source(
                        unit, candidate, member, decision_time))
                    authority = select_price_version(
                        versions, organization_id=member.organization_id, project_id=member.project_id,
                        logical_model_id=member.logical_model_id,
                        logical_model_version=candidate.route.logical_model_version,
                        supplier_id=member.supplier_id, route_id=member.route_id,
                        route_version=member.route_version,
                        supply_authority=member.supply_authority.value,
                        service_tier=candidate.route.service_tier, at=decision_time, events=events)
                    amount = authority.cepc(input_token_bound, output_allowance)
                    cepc_candidate = AuthorizedCEPCCandidate(
                        member, candidate, candidate.pricing.pricing_version_id,
                        evaluation.estimated_cost, authority, amount)
                    cepc_candidates[candidate.route.route_id] = cepc_candidate
                    cepc_inputs[candidate.route.route_id] = (
                        amount, authority.identity.authority_id, authority.identity.version,
                        authority.authority_digest, authority.identity.authority_kind.value,
                        member.binding_sha256)
                except Exception as exc:
                    cepc_reasons[candidate.route.route_id] = self._cepc_reason(exc)
        objective = (EconomicObjective.CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1
                     if self._mode is RouteSelectionMode.AUTO
                     else EconomicObjective.SUPPLIER_ESTIMATED_COST_V1)
        decision = decide_routes(
            model,
            [candidate.route for candidate in ranking_candidates],
            {candidate.route.route_id: candidate.pricing
             for candidate in ranking_candidates if candidate.pricing is not None},
            decision_time=decision_time,
            input_token_bound=input_token_bound,
            output_allowance=output_allowance,
            context_admission=context_admission,
            economic_quantity=economic_quantity,
            admission_evidence_sha256=admission_evidence_sha256,
            objective=objective,
            cepc_by_route=cepc_inputs if self._mode is RouteSelectionMode.AUTO else None,
            cepc_reasons_by_route=cepc_reasons if self._mode is RouteSelectionMode.AUTO else None,
            authorized_member_digest_by_route=member_digests if self._mode is RouteSelectionMode.AUTO else None,
            supplier_by_route={candidate.route.route_id: candidate.route.supplier_id
                               for candidate in ranking_candidates},
        )
        if decision.selected_route_id is None:
            return None
        selected = next(
            candidate for candidate in ranking_candidates
            if candidate.route.route_id == decision.selected_route_id
            and candidate.route.version == decision.selected_route_version
        )
        # V1.3's route economics are necessary but not sufficient: a selected
        # route also needs exactly one server-known Jous funding binding.
        if selected.funding_binding is None:
            return None
        if selected.dispatch_route.route_id == OPENAI_CUSTOMER_DIRECT_ROUTE.route_id:
            provenance = openai_admission_binding or {}
            bound = selected.provider_binding or {}
            if any(provenance.get(key) != bound.get(key) for key in (
                    "organization_id", "connection_id", "credential_version",
                    "transmission_authorization_id", "transmission_authorization_version")):
                return None
        selected_member = None
        selected_cepc_candidate = None
        if self._mode is RouteSelectionMode.AUTO:
            selected_members = [member for candidate, member in authorized_matches
                                if candidate is selected]
            if len(selected_members) != 1 or universe is None:
                return None
            selected_member = selected_members[0]
            selected_cepc_candidate = cepc_candidates.get(selected.route.route_id)
            if selected_cepc_candidate is None:
                return None
        return RouteSelection(
            selected, decision, self._mode,
            None if universe is None else universe.binding_sha256,
            selected_member,
            selected_cepc_candidate,
        )


def decision_insert_values(task: Any, selection: RouteSelection) -> dict[str, Any]:
    """Build the existing V1.3 immutable RouteDecision row without client input."""
    decision = selection.decision
    candidate = selection.candidate
    pricing = candidate.pricing
    funding = candidate.funding_binding
    if pricing is None or funding is None or decision.selected_route_id is None:
        raise ValueError("Selected route lacks immutable pricing or funding authority")
    task_parameters = getattr(task, "request_parameters", None)
    task_admission = (task_parameters.get("admission_authority")
                      if isinstance(task_parameters, dict) else None)
    task_admission_digest = (None if task_admission is None else
                             task_admission.get("evidence_sha256"))
    decision_admission_digest = (None if decision.admission_evidence_sha256 is None else
                                 decision.admission_evidence_sha256.hex())
    if task_admission_digest != decision_admission_digest:
        raise ValueError("Route decision admission evidence mismatch")
    snapshot, digest = decision.snapshot_evidence()
    cepc_candidate = selection.cepc_candidate
    if selection.mode is RouteSelectionMode.AUTO:
        if (decision.objective is not EconomicObjective.CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1
                or cepc_candidate is None
                or cepc_candidate.route_candidate is not candidate
                or cepc_candidate.authorized_member != selection.authorized_member
                or decision.customer_effective_cost_usd != cepc_candidate.customer_effective_cost_usd):
            raise ValueError("AUTO CEPC decision evidence does not match selected exact candidate")
    if selection.mode is RouteSelectionMode.AUTO:
        from .auto_dispatch_continuity import build_auto_envelope, canonical_snapshot_with_auto
        params = task_parameters if isinstance(task_parameters, dict) else {}
        if params.get("selection_mode") != RouteSelectionMode.AUTO.value:
            raise ValueError("AUTO task provenance is missing")
        member = selection.authorized_member
        if (member is None
                or (member.organization_id, member.project_id, member.logical_model_id,
                    member.supplier_id, member.supply_authority, member.capability_id,
                    member.route_id, member.route_version) != (
                    str(task.organization_id), str(task.project_id),
                    candidate.route.logical_model_id, candidate.route.supplier_id,
                    candidate.supply_authority, candidate.capability_id,
                    decision.selected_route_id, decision.selected_route_version)):
            raise ValueError("AUTO selected member does not match server candidate")
        envelope = build_auto_envelope(
            selection.authorized_universe_sha256, member,
            decision.logical_model_version,
        )
        snapshot, digest = canonical_snapshot_with_auto(snapshot, envelope)
    elif isinstance(task_parameters, dict) and task_parameters.get("selection_mode") is not None:
        raise ValueError("NON_AUTO task cannot carry AUTO provenance")
    return {
        "task_id": task.id,
        "organization_id": task.organization_id,
        "project_id": task.project_id,
        "actor_user_id": task.actor_user_id,
        "dispatch_claim_id": task.dispatch_claim_id,
        "decision_version": decision.decision_version,
        "selector_version": decision.selector_version,
        "logical_model_id": decision.logical_model_id,
        "logical_model_version": decision.logical_model_version,
        "decided_at": decision.decision_time,
        "pricing_version_id": pricing.pricing_version_id,
        "selected_route_id": decision.selected_route_id,
        "selected_route_version": decision.selected_route_version,
        "service_tier": pricing.service_tier,
        "currency": decision.currency,
        "billing_basis": pricing.billing_basis,
        "input_token_bound": decision.input_token_bound,
        "output_allowance": decision.output_allowance,
        "estimated_cost_usd": decision.estimated_cost,
        "decision_snapshot": snapshot,
        "snapshot_sha256": digest,
        "funding_authority_id": funding["funding_authority_id"],
        "funding_authority_version": funding["authority_version"],
        "funding_authority_digest": bytes(funding["authority_digest"]),
        "customer_price_authority_id": (None if cepc_candidate is None else
                                        cepc_candidate.price_authority.identity.authority_id),
        "customer_price_authority_version": (None if cepc_candidate is None else
                                             cepc_candidate.price_authority.identity.version),
        "customer_price_authority_digest": (None if cepc_candidate is None else
                                             bytes.fromhex(cepc_candidate.price_authority.authority_digest)),
        "customer_effective_cost_usd": (None if cepc_candidate is None else
                                        cepc_candidate.customer_effective_cost_usd),
    }
