"""FastAPI application entrypoint for Deep Agent Platform Control Plane."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from apps.api.composition import PlatformContainer, build_container
from apps.api.routers import (
    accounts,
    attention,
    auth,
    connectors,
    conversations,
    credentials,
    development,
    files,
    governance,
    groups,
    knowledge,
    memory,
    model_configs,
    projects,
    resource_links,
    run_events,
    runs,
    skills,
    tenants,
    workflow_invoke,
    workflows,
)
from packages.platform_core.application.quota_service import QuotaExceededError
from packages.platform_core.application.resource_link_service import UnsupportedLinkType
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.workflow_wire import WireFormatError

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
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Tenant-Id",
                "X-Workflow-Api-Key",
                "Last-Event-ID",
                "X-Requested-With",
            ],
        )

    def error_response(status: int):
        async def respond(_req: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": str(exc)})
        return respond

    @app.exception_handler(WireFormatError)
    async def _wire_format_error(_req: Request, exc: WireFormatError) -> JSONResponse:
        content: dict[str, Any] = {"detail": str(exc)}
        if exc.field_errors:
            content["field_errors"] = exc.field_errors
        return JSONResponse(status_code=422, content=content)

    for error, code in (
        (UnsupportedLinkType, 400), (AuthenticationError, 401), (AuthorizationError, 403),
        (ResourceNotFoundError, 404), (ResourceConflictError, 409), (ValueError, 422), (QuotaExceededError, 429),
    ):
        app.add_exception_handler(error, error_response(code))

    for tag, modules in (
        ("v1", (accounts, auth, tenants, governance, projects, credentials, resource_links)),
        ("capabilities", (model_configs, skills, connectors)),
    ):
        for module in modules:
            app.include_router(module.router, prefix="/api/v1", tags=[tag])
    app.include_router(knowledge.router)
    app.include_router(memory.router)
    for module in (run_events, attention, files, conversations, runs):
        app.include_router(module.router, prefix="/api/v1", tags=["v1-agent"])
    app.include_router(workflows.router)
    app.include_router(workflow_invoke.router)
    app.include_router(groups.router)
    if resolved_container.settings.dev_token_enabled:
        app.include_router(development.router, prefix="/api/v1", tags=["development"])
    return app


app = create_app()
