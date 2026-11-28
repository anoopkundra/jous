"""Non-dispatchable qualification contract for the first OpenAI route."""
from dataclasses import dataclass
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
                or self.cost_bearer != "CUSTOMER_DIRECT" or self.account_owner != "CUSTOMER"
                or self.supplier_payable is not None or self.jous_supplier_accrual is not None
                or self.dispatchable):
            raise ValueError("Invalid non-dispatchable customer-direct qualification binding")
