"""Additive product composition. Start with uvicorn ... --factory."""
import os
from .main import create_app
from .product_api import router
from .task_api import router as task_router
from .database import Database
from .provider_connection_validation import validate_current_provider_connection_runtime
from .task_service import SQLTaskStore
from .execution_service import ExecutionService
from .economic_dispatch_authorization import EconomicDispatchAuthorizer
from .economic_post_execution import EconomicPostExecutionProcessor
from .hf_credential_resolver import HuggingFaceCredentialResolver
from .openrouter_credential_resolver import OpenRouterCredentialResolver
from .vercel_gateway_credential_resolver import VercelGatewayCredentialResolver
from .deepinfra_credential_resolver import DeepInfraCredentialResolver
from .credential_authority import GoogleSecretManagerAuthority, UnconfiguredCredentialAuthority
from .openai_input_count import OpenAIInputCountPreflightAuthorizer, OpenAIResponsesInputCountHTTPClient
from .openai_admission_runtime import OpenAIAdmissionRuntime
from .openai_responses_credentials import OpenAIResponsesCredentialResolver
from jous_supply.openai_responses import OpenAIResponsesAdapter
from jous_supply.registry import OPENAI_CUSTOMER_DIRECT_ROUTE
from .provider_connections_api import router as provider_connections_router
from jous_supply.hugging_face import HuggingFaceAdapter
from jous_supply.openrouter import OpenRouterAdapter, OPENROUTER_OFFLINE_ROUTE
from jous_supply.vercel_gateway import VercelGatewayAdapter, VERCEL_GATEWAY_OFFLINE_ROUTE
from jous_supply.deepinfra import DeepInfraAdapter, DEEPINFRA_DIRECT_OFFLINE_ROUTE
from jous_supply.registry import HF_ROUTE
from .supplier_dispatch import (AdapterRegistration, SupplierAdapterRegistry,
                                CredentialResolverRegistration, SupplierCredentialResolverRegistry)


def create_product_app(settings=None):
    app = create_app(settings, database_factory=lambda settings: Database(settings, validator=validate_current_provider_connection_runtime))
    app.include_router(router)
    app.include_router(task_router)
    app.include_router(provider_connections_router)
    app.state.provider_credential_authority = (
        GoogleSecretManagerAuthority(app.state.settings.google_cloud_project_id)
        if app.state.settings.google_cloud_project_id else UnconfiguredCredentialAuthority()
    )
    authorizer = EconomicDispatchAuthorizer(app.state.settings)
    economic_processor = EconomicPostExecutionProcessor(app.state.settings)
    hf_credential_resolver = HuggingFaceCredentialResolver(
        app.state.settings.hf_inference_token,
        app.state.settings.hf_credential_authority_ref,
    )
    openrouter_credential_resolver = OpenRouterCredentialResolver(
        app.state.settings.openrouter_api_key,
        app.state.settings.openrouter_credential_authority_ref,
    )
    vercel_gateway_credential_resolver = VercelGatewayCredentialResolver(
        app.state.settings.vercel_ai_gateway_api_key,
        app.state.settings.vercel_gateway_credential_authority_ref,
    )
    deepinfra_credential_resolver = DeepInfraCredentialResolver(
        app.state.settings.deepinfra_api_key,
        app.state.settings.deepinfra_credential_authority_ref,
    )
    credential_resolvers = SupplierCredentialResolverRegistry((
        CredentialResolverRegistration(HF_ROUTE.supplier_id, HF_ROUTE.underlying_provider, hf_credential_resolver),
        CredentialResolverRegistration(OPENROUTER_OFFLINE_ROUTE.supplier_id,
                                       OPENROUTER_OFFLINE_ROUTE.underlying_provider,
                                       openrouter_credential_resolver),
        CredentialResolverRegistration(VERCEL_GATEWAY_OFFLINE_ROUTE.supplier_id,
                                       VERCEL_GATEWAY_OFFLINE_ROUTE.underlying_provider,
                                       vercel_gateway_credential_resolver),
        CredentialResolverRegistration(DEEPINFRA_DIRECT_OFFLINE_ROUTE.supplier_id,
                                       DEEPINFRA_DIRECT_OFFLINE_ROUTE.underlying_provider,
                                       deepinfra_credential_resolver),
    ))
    app.state.economic_dispatch_authorizer = authorizer
    app.state.economic_post_execution_processor = economic_processor
    app.state.supplier_credential_resolver = credential_resolvers
    adapters = SupplierAdapterRegistry((AdapterRegistration(
        HF_ROUTE.route_id, HF_ROUTE.supplier_id, HF_ROUTE.underlying_provider,
        HuggingFaceAdapter()), AdapterRegistration(
        OPENROUTER_OFFLINE_ROUTE.route_id, OPENROUTER_OFFLINE_ROUTE.supplier_id,
        OPENROUTER_OFFLINE_ROUTE.underlying_provider, OpenRouterAdapter()), AdapterRegistration(
        VERCEL_GATEWAY_OFFLINE_ROUTE.route_id, VERCEL_GATEWAY_OFFLINE_ROUTE.supplier_id,
        VERCEL_GATEWAY_OFFLINE_ROUTE.underlying_provider, VercelGatewayAdapter()), AdapterRegistration(
        DEEPINFRA_DIRECT_OFFLINE_ROUTE.route_id, DEEPINFRA_DIRECT_OFFLINE_ROUTE.supplier_id,
        DEEPINFRA_DIRECT_OFFLINE_ROUTE.underlying_provider, DeepInfraAdapter()), AdapterRegistration(
        OPENAI_CUSTOMER_DIRECT_ROUTE.route_id, OPENAI_CUSTOMER_DIRECT_ROUTE.supplier_id,
        OPENAI_CUSTOMER_DIRECT_ROUTE.underlying_provider, OpenAIResponsesAdapter())))
    openai_admission = OpenAIAdmissionRuntime(
        secret_authority=app.state.provider_credential_authority,
        count_client=OpenAIResponsesInputCountHTTPClient(),
        preflight_authorizer=OpenAIInputCountPreflightAuthorizer(os.urandom(32)))
    app.state.task_execution = ExecutionService(SQLTaskStore(app.state.database),
                                                adapter_registry=adapters,
                                                credential_resolver=credential_resolvers,
                                                economic_authorizer=authorizer,
                                                economic_processor=economic_processor,
                                                openai_admission_runtime=openai_admission,
                                                openai_responses_credential_resolver=OpenAIResponsesCredentialResolver(
                                                    app.state.provider_credential_authority),
                                                logger=app.state.logger)

    @app.middleware("http")
    async def private_product_responses(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    return app
