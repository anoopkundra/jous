"""Additive product composition. Start with uvicorn ... --factory."""
from .main import create_app
from .product_api import router
from .task_api import router as task_router
from .database import Database
from .usage_event_validation import validate_current_economic_runtime
from .task_service import SQLTaskStore
from .execution_service import ExecutionService
from .economic_dispatch_authorization import EconomicDispatchAuthorizer
from .economic_post_execution import EconomicPostExecutionProcessor
from jous_supply.hugging_face import HuggingFaceAdapter
from jous_supply.registry import HF_ROUTE
from .supplier_dispatch import AdapterRegistration, SupplierAdapterRegistry


def create_product_app(settings=None):
    app = create_app(settings, database_factory=lambda settings: Database(settings, validator=validate_current_economic_runtime))
    app.include_router(router)
    app.include_router(task_router)
    authorizer = EconomicDispatchAuthorizer(app.state.settings)
    economic_processor = EconomicPostExecutionProcessor(app.state.settings)
    app.state.economic_dispatch_authorizer = authorizer
    app.state.economic_post_execution_processor = economic_processor
    adapters = SupplierAdapterRegistry((AdapterRegistration(
        HF_ROUTE.route_id, HF_ROUTE.supplier_id, HF_ROUTE.underlying_provider,
        HuggingFaceAdapter()),))
    app.state.task_execution = ExecutionService(SQLTaskStore(app.state.database),
                                                adapter_registry=adapters,
                                                economic_authorizer=authorizer,
                                                economic_processor=economic_processor,
                                                logger=app.state.logger)

    @app.middleware("http")
    async def private_product_responses(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    return app
