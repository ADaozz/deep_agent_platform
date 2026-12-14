"""FastAPI application entrypoint for Deep Agent Platform Control Plane."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from apps.api.composition import PlatformContainer, build_container
from apps.api.routers.capabilities import router as capabilities_router
from apps.api.routers.groups import router as groups_router
from apps.api.routers.knowledge import router as knowledge_router
from apps.api.routers.memory import router as memory_router
from apps.api.routers.v1 import router as v1_router
from apps.api.routers.v1_agent import dev_router
from apps.api.routers.v1_agent import router as v1_agent_router
from apps.api.routers.workflows import router as workflows_router
from packages.platform_core.application.quota_service import QuotaExceededError
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
)

logger = structlog.get_logger(__name__)


def create_app(container: PlatformContainer | None = None) -> FastAPI:
    owned_container = container is None
    resolved_container = container or build_container()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.container = resolved_container
        logger.info("api.startup", version="0.1.0")
        try:
            yield
        finally:
            if owned_container:
                resolved_container.close()
            logger.info("api.shutdown")

    app = FastAPI(title="Deep Agent Platform API", version="0.1.0", lifespan=lifespan)
    app.state.container = resolved_container
    origins = [o.strip() for o in resolved_container.settings.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(AuthenticationError)
    async def _auth_error(_req: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @app.exception_handler(AuthorizationError)
    async def _authz_error(_req: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(ResourceNotFoundError)
    async def _not_found(_req: Request, exc: ResourceNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(RunConflictError)
    async def _conflict(_req: Request, exc: RunConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(QuotaExceededError)
    async def _quota_exceeded(_req: Request, exc: QuotaExceededError) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    async def _value_error(_req: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    app.include_router(v1_router)
    app.include_router(capabilities_router)
    app.include_router(knowledge_router)
    app.include_router(memory_router)
    app.include_router(v1_agent_router)
    app.include_router(workflows_router)
    app.include_router(groups_router)
    if resolved_container.settings.dev_token_enabled:
        app.include_router(dev_router)
    return app


app = create_app()
