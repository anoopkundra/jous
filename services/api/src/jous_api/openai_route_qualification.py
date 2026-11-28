"""Non-dispatchable qualification contract for the first OpenAI route."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from .openai_input_count import OpenAIInputCountRoute

@dataclass(frozen=True)
class OpenAIRouteQualification:
    logical_capability: str = "jous.text.general.v1"
    provider_id: str = "openai"
    provider_model_id: str = "gpt-6.2-sol"
    route_id: str = "openai.gpt-6-2-sol.customer-direct.v1"
    route_version: int = 1
    economic_mode: str = "CUSTOMER_DIRECT"
    context_capacity: int = 32768
    output_allowance: int = 1024
    request_format_id: str = "responses-system-user-text-v1"
    admission_version: str = "openai.responses.count.v1"
    qualified_candidate: bool = True
    production_executable: bool = False
    real_execution_eligible: bool = False
    dispatchable: bool = False
    pricing_version_id: str | None = None

    @property
    def maximum_input_count(self) -> int:
        return self.context_capacity - self.output_allowance

    @property
    def logical_model_id(self) -> str:
        # Existing task contract's logical model identifier is the Jous capability.
        return self.logical_capability

    def input_count_route(self) -> OpenAIInputCountRoute:
        return OpenAIInputCountRoute(
            route_id=self.route_id, route_version=self.route_version,
            logical_capability=self.logical_capability, logical_model_id=self.logical_model_id,
            provider_model_id=self.provider_model_id, logical_model_version=1,
            provider_id=self.provider_id, request_format_id=self.request_format_id,
            admission_version=self.admission_version, context_capacity=self.context_capacity)

    def route_version_contract(self):
        """Return a pure economics descriptor; dispatch registration stays separate."""
        from .openai_input_count import _compatibility_id
        from .route_economics import RouteVersion
        route = self.input_count_route()
        return RouteVersion(
            route_id=self.route_id, version=self.route_version,
            logical_model_id=self.logical_capability, logical_model_version=1,
            supplier_id="openai", supplier_native_model_id=self.provider_model_id,
            underlying_provider="openai", route_kind="direct", gateway_id=None,
            provider_selection="direct", service_tier="standard",
            capabilities=("text_generation",), context_capacity=self.context_capacity,
            operational_enabled=True, admission_authorized=True,
            token_authority_status="verified", route_authority_id=self.admission_version,
            admission_compatibility_id=_compatibility_id(route),
        )

    def assert_non_dispatchable(self) -> None:
        if self.production_executable or self.real_execution_eligible or self.dispatchable:
            raise ValueError("OpenAI qualification is not an executable route")


OPENAI_ROUTE_QUALIFICATION = OpenAIRouteQualification()


@dataclass(frozen=True)
class CustomerDirectQualificationBinding:
    """Immutable future RouteDecision binding; intentionally not dispatch authority."""
    organization_id: UUID
    route_id: str
    route_version: int
    logical_capability: str
    provider_connection_id: UUID
    provider_id: str
    provider_model_id: str
    authorization_type: str
    credential_version: int
    transmission_authorization_id: UUID
    transmission_authorization_version: int
    pricing_version_id: str | None
    admission_evidence_sha256: bytes
    request_sha256: bytes
    context_sha256: bytes
    cost_bearer: str = "CUSTOMER_DIRECT"
    account_owner: str = "CUSTOMER"
    supplier_payable: None = None
    jous_supplier_accrual: None = None
    dispatchable: bool = False

    @property
    def economically_eligible(self) -> bool:
        return self.pricing_version_id is not None

    def __post_init__(self):
        route = OPENAI_ROUTE_QUALIFICATION
        if (type(self.organization_id) is not UUID or self.route_id != route.route_id
                or self.route_version != route.route_version
                or self.logical_capability != route.logical_capability
                or type(self.provider_connection_id) is not UUID
                or type(self.transmission_authorization_id) is not UUID
                or self.provider_id != "openai" or self.provider_model_id != route.provider_model_id
                or self.authorization_type != "API_KEY"
                or type(self.credential_version) is not int or self.credential_version < 1
                or type(self.transmission_authorization_version) is not int
                or self.transmission_authorization_version < 1
                or not isinstance(self.admission_evidence_sha256, bytes)
                or len(self.admission_evidence_sha256) != 32
                or not isinstance(self.request_sha256, bytes) or len(self.request_sha256) != 32
                or not isinstance(self.context_sha256, bytes) or len(self.context_sha256) != 32
                or self.cost_bearer != "CUSTOMER_DIRECT" or self.account_owner != "CUSTOMER"
                or self.supplier_payable is not None or self.jous_supplier_accrual is not None
                or self.dispatchable):
            raise ValueError("Invalid non-dispatchable customer-direct qualification binding")


def openai_reference_pricing_is_qualified(pricing, *, at: datetime) -> bool:
    """Accept only the reviewed, effective, exact route-specific published rates."""
    route = OPENAI_ROUTE_QUALIFICATION
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        return False
    return bool(
        pricing is not None
        and pricing.pricing_version_id
        and pricing.route_id == route.route_id and pricing.route_version == route.route_version
        and pricing.service_tier == "standard" and pricing.currency == "USD"
        and pricing.billing_basis == "openai_input_cached_output_reference_v1"
        and pricing.input_price_per_1m == 2
        and pricing.cached_input_price_per_1m == Decimal("0.10")
        and pricing.output_price_per_1m == 10
        and pricing.source_type == "provider_published" and pricing.status == "approved"
        and pricing.fee_basis_verified and not pricing.provider_fee_applicable
        and not pricing.gateway_fee_applicable and not pricing.revoked
        and pricing.effective_from <= at.astimezone(timezone.utc) < pricing.valid_until
    )


def qualify_customer_direct_candidate(*, organization_id: UUID, connections, grant, pricing,
                                      admission_evidence, at: datetime) -> CustomerDirectQualificationBinding:
    """Build the exact server-side candidate binding; ambiguity or missing proof denies."""
    from .provider_data_transmission import OPENAI_INPUT_COUNT, require_transmission_authorization

    route = OPENAI_ROUTE_QUALIFICATION
    if type(organization_id) is not UUID or not isinstance(admission_evidence, dict):
        raise ValueError("OpenAI customer-direct candidate unavailable")
    if not isinstance(connections, (tuple, list)) or len(connections) != 1:
        raise ValueError("OpenAI connection selection is ambiguous")
    connection = connections[0]
    if (connection.organization_id != organization_id or connection.provider_id != "openai"
            or connection.authorization_type != "API_KEY" or connection.status != "ACTIVE"
            or type(connection.credential_version) is not int or connection.credential_version < 1):
        raise ValueError("OpenAI provider connection unavailable")
    require_transmission_authorization(grant, organization_id=organization_id,
                                       connection=connection, purpose=OPENAI_INPUT_COUNT)
    if not openai_reference_pricing_is_qualified(pricing, at=at):
        raise ValueError("OpenAI reference pricing unavailable")
    provenance = admission_evidence.get("evidence_provenance")
    count = admission_evidence.get("context_bound", {}).get("value") if isinstance(
        admission_evidence.get("context_bound"), dict) else None
    digest = admission_evidence.get("evidence_sha256")
    compatibility = admission_evidence.get("compatibility")
    request_hex = provenance.get("request_sha256") if isinstance(provenance, dict) else None
    context_hex = admission_evidence.get("context_sha256")
    if (type(count) is not int or not 0 <= count <= route.maximum_input_count
            or not isinstance(digest, str) or len(digest) != 64
            or admission_evidence.get("authority_id") != "openai_responses_input_count"
            or admission_evidence.get("authority_type") != "PROVIDER_COUNT"
            or admission_evidence.get("authority_version") != 1
            or admission_evidence.get("context_bound", {}).get("unit") != "input_tokens"
            or not isinstance(compatibility, dict)
            or compatibility.get("provider_id") != "openai"
            or compatibility.get("provider_model_id") != route.provider_model_id
            or compatibility.get("logical_capability") != route.logical_capability
            or compatibility.get("route_id") != route.route_id
            or compatibility.get("route_version") != route.route_version
            or not isinstance(provenance, dict)
            or provenance.get("connection_id") != str(connection.id)
            or provenance.get("credential_version") != connection.credential_version
            or provenance.get("transmission_authorization_id") != str(grant.id)
            or provenance.get("transmission_authorization_version") != grant.authorization_version
            or provenance.get("operation") != OPENAI_INPUT_COUNT
            or provenance.get("provider_count") != count
            or provenance.get("verification_status") != "VERIFIED"):
        raise ValueError("OpenAI admission evidence unavailable")
    try:
        evidence_digest = bytes.fromhex(digest)
        request_digest = bytes.fromhex(request_hex)
        context_digest = bytes.fromhex(context_hex)
    except ValueError:
        raise ValueError("OpenAI admission evidence unavailable") from None
    if any(len(value) != 32 for value in (evidence_digest, request_digest, context_digest)):
        raise ValueError("OpenAI admission evidence unavailable")
    from .task_context import canonical
    import hashlib
    unsigned = dict(admission_evidence)
    unsigned.pop("evidence_sha256", None)
    if hashlib.sha256(canonical(unsigned)).digest() != evidence_digest:
        raise ValueError("OpenAI admission evidence unavailable")
    return CustomerDirectQualificationBinding(
        organization_id=organization_id, route_id=route.route_id,
        route_version=route.route_version, logical_capability=route.logical_capability,
        provider_connection_id=connection.id, provider_id="openai",
        provider_model_id=route.provider_model_id, authorization_type="API_KEY",
        credential_version=connection.credential_version,
        transmission_authorization_id=grant.id,
        transmission_authorization_version=grant.authorization_version,
        pricing_version_id=pricing.pricing_version_id,
        admission_evidence_sha256=evidence_digest,
        request_sha256=request_digest, context_sha256=context_digest,
    )
