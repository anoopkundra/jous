"""Server-owned route candidate evaluation for task dispatch.

The client request contains no route authority. Candidates are supplied by the
server catalog and evaluated by the frozen V1.3 economics contracts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from jous_supply.registry import (HF_ROUTE, OPENAI_CUSTOMER_DIRECT_ROUTE,
                                  admission_compatibility_id)

from .route_economics import (
    LogicalModelVersion,
    PricingVersion,
    RouteDecision,
    RouteVersion,
    _LEGACY_CONTEXT_ADMISSION,
    _LEGACY_ECONOMIC_QUANTITY,
    decide_routes,
)


@dataclass(frozen=True)
class RouteCandidate:
    dispatch_route: Any
    route: RouteVersion
    pricing: PricingVersion | None
    funding_binding: Mapping[str, Any] | None
    provider_binding: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class RouteSelection:
    candidate: RouteCandidate
    decision: RouteDecision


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

    def __init__(self, candidate_source=None):
        self._candidate_source = candidate_source or self._database_candidates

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
                ),)
        pricing_row, funding_rows = await unit.route_economic_inputs(
            HF_ROUTE.route_id, 1, organization_id, at
        )
        # Ambiguous funding authority is fail-closed. Never pick a latest row
        # or let the request choose one; the processor revalidates the binding.
        funding = funding_rows[0] if len(funding_rows) == 1 else None
        if funding is None:
            return ()
        return (RouteCandidate(
            dispatch_route=HF_ROUTE,
            route=_route_version(HF_ROUTE),
            pricing=_pricing(pricing_row),
            funding_binding=funding,
        ),)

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
        candidates: Sequence[RouteCandidate] = await self._candidate_source(
            unit, logical_model_id, organization_id, decision_time
        )
        model = _logical_model(logical_model_id)
        decision = decide_routes(
            model,
            [candidate.route for candidate in candidates],
            {candidate.route.route_id: candidate.pricing
             for candidate in candidates if candidate.pricing is not None},
            decision_time=decision_time,
            input_token_bound=input_token_bound,
            output_allowance=output_allowance,
            context_admission=context_admission,
            economic_quantity=economic_quantity,
            admission_evidence_sha256=admission_evidence_sha256,
        )
        if decision.selected_route_id is None:
            return None
        selected = next(
            candidate for candidate in candidates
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
        return RouteSelection(selected, decision)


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
    }
