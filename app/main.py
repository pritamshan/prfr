"""Builds the FastAPI app: shared resources created at startup, tracing set
up, and the static UI mounted."""

import asyncpg
import redis.asyncio as aioredis
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app.config import config_values
from app.api.routes import api_routes
from app.agent.model_manager import EngineGateway
from app.agent.tool_registry import ToolCatalog
from app.agent.agent import PrfrAssistant
from app.memory.redis_store import SessionCache
from app.observability.logging import init_tracing

init_tracing(config_values.otel_exporter_otlp_endpoint, config_values.otel_service_name)


@asynccontextmanager
async def app_lifecycle(app: FastAPI):
    """Open shared connections on startup and close them on shutdown.

    Puts `db_pool`, `redis`, `agent` and `redis_store` on `app.state` so every
    request handler reuses the same objects.

    Args:
        app: The FastAPI application being started.
    """
    pool_ref = await asyncpg.create_pool(config_values.database_url)
    cache_client = aioredis.from_url(config_values.redis_url, decode_responses=True)

    engine_gateway = EngineGateway()
    operation_registry = ToolCatalog(db_pool=pool_ref, model_manager=engine_gateway)
    assistant = PrfrAssistant(model_manager=engine_gateway, tool_registry=operation_registry)
    session_cache = SessionCache(redis=cache_client)

    app.state.db_pool = pool_ref
    app.state.redis = cache_client
    app.state.agent = assistant
    app.state.redis_store = session_cache

    yield

    await pool_ref.close()
    await cache_client.aclose()


app = FastAPI(title="prfr Operations Assistant", lifespan=app_lifecycle)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(api_routes)
FastAPIInstrumentor.instrument_app(app)
