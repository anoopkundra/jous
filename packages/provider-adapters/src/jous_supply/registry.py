"""Source-owned admission. Environment, credentials and requests cannot activate it."""
import hashlib
import json
from dataclasses import asdict, dataclass
from .contracts import RouteUnavailable

REASON = 'HOSTED_TOKEN_TEMPLATE_AUTHORITY_UNRESOLVED'


@dataclass(frozen=True)
class Route:
    route_id: str = 'hf-qwen3-32b-deepinfra-v1'
    logical_model_id: str = 'jous.text.general.v1'
    supplier_id: str = 'hugging_face'
    supplier_native_model_id: str = 'Qwen/Qwen3-32B:deepinfra'
    underlying_provider: str = 'DeepInfra'
    admission_version: str = 'v1.2.offline.1'
    implemented: bool = True
    offline_testable: bool = True
    real_execution_eligible: bool = False
    ineligibility_reason: str = REASON


HF_ROUTE = Route()


@dataclass(frozen=True)
class OpenAICustomerDirectRoute:
    route_id: str = 'openai.gpt-6-2-sol.customer-direct.v1'
    logical_model_id: str = 'jous.text.general.v1'
    supplier_id: str = 'openai'
    supplier_native_model_id: str = 'gpt-6.2-sol'
    underlying_provider: str = 'openai'
    admission_version: str = 'openai.responses.count.v1'
    implemented: bool = True
    offline_testable: bool = True
    real_execution_eligible: bool = True
    request_format_id: str = 'responses-system-user-text-v1'
    context_capacity: int = 32768
    output_allowance: int = 1024
    ineligibility_reason: str | None = None


OPENAI_CUSTOMER_DIRECT_ROUTE = OpenAICustomerDirectRoute()

# Server-owned declaration of which admission implementation can prove this
# route's request envelope. This is deliberately not customer configurable.
ADMISSION_CONTRACTS = {
    HF_ROUTE.route_id: {
        'authority_type': 'LOCAL_TOKENIZER',
        'authority_id': 'hf_qwen3_tokenizer',
        'authority_version': 1,
        'logical_capability': 'jous.text.general.v1',
        'request_format_id': 'system-user-no-tools-nonthinking-v1',
    },
}


def admission_contract(route):
    contract = ADMISSION_CONTRACTS.get(getattr(route, 'route_id', None))
    if contract is None or route != HF_ROUTE:
        raise RouteUnavailable('Route admission authority unavailable')
    return dict(contract)


def admission_compatibility_id(route):
    contract = admission_contract(route)
    payload = {
        **contract,
        'logical_model_id': route.logical_model_id,
        'logical_model_version': 1,
        'route_id': route.route_id,
        'route_version': 1,
        'route_admission_version': route.admission_version,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def snapshot(route_id=None):
    if route_id is None or route_id == HF_ROUTE.route_id:
        return asdict(HF_ROUTE)
    if route_id == OPENAI_CUSTOMER_DIRECT_ROUTE.route_id:
        return asdict(OPENAI_CUSTOMER_DIRECT_ROUTE)
    raise RouteUnavailable('Route unavailable')


def catalog_digest(route_id=None):
    return hashlib.sha256(json.dumps(snapshot(route_id), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def resolve(logical_model_id, route_id):
    if (logical_model_id, route_id) == (HF_ROUTE.logical_model_id, HF_ROUTE.route_id):
        return HF_ROUTE
    if (logical_model_id, route_id) == (OPENAI_CUSTOMER_DIRECT_ROUTE.logical_model_id,
                                       OPENAI_CUSTOMER_DIRECT_ROUTE.route_id):
        return OPENAI_CUSTOMER_DIRECT_ROUTE
    raise RouteUnavailable('Route unavailable')


def require_real_eligibility(route):
    # HF remains frozen as non-executable. OpenAI is an exact route identity;
    # task-specific E1C, connection, admission and pricing checks still gate it.
    if route == OPENAI_CUSTOMER_DIRECT_ROUTE:
        return
    raise RouteUnavailable(REASON)
