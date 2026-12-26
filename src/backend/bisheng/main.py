import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from bisheng.api.router import router, router_rpc
from bisheng.app_runtime.api.endpoints.runtime_material import router as runtime_material_router
from bisheng.app_runtime.api.exception_handlers import register_app_runtime_exception_handlers
from bisheng.app_runtime.domain.services.app_access_log_service import flush_pending_access_records
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.exceptions.auth import AuthJWTException
from bisheng.common.init_data import init_default_data
from bisheng.common.services.config_service import settings
from bisheng.core.context import close_app_context, initialize_app_context
from bisheng.core.logger import set_logger_config
from bisheng.dsh.work_mcp import create_work_mcp_runtime
from bisheng.open_api.api.exception_handlers import register_open_api_exception_handlers
from bisheng.open_api.api.middleware import OpenApiAuditMiddleware
from bisheng.open_api.api.openapi_schema import install_open_api_schema
from bisheng.open_api.domain.services.call_audit_service import open_api_call_audit_service
from bisheng.open_api.domain.services.model_call_record_writer import model_call_record_writer
from bisheng.open_mcp.server import OpenMcpDispatchMiddleware, create_open_mcp_runtime
from bisheng.public_endpoints.api.exception_handlers import register_public_exception_handlers
from bisheng.public_endpoints.api.router import router_public
from bisheng.utils.async_utils import set_preferred_bridge_loop
from bisheng.utils.http_middleware import CustomMiddleware, WebSocketLoggingMiddleware
from bisheng.utils.mask_data import redact_validation_errors
from bisheng.utils.threadpool import thread_pool


def handle_http_exception(req: Request, exc: Exception) -> JSONResponse:
    path = urlsplit(str(req.url)).path
    if isinstance(exc, HTTPException):
        detail = exc.detail
        msg = {
            "status_code": exc.status_code,
            "status_message": detail["error"] if isinstance(detail, dict) else detail,
        }
        if isinstance(detail, dict) and isinstance(detail.get("code"), str):
            msg["data"] = {"code": detail["code"]}
    elif isinstance(exc, BaseErrorCode):
        data = {"exception": str(exc), **exc.kwargs} if exc.kwargs else {"exception": str(exc)}
        msg = {"status_code": exc.code, "status_message": exc.message, "data": data}
    else:
        logger.opt(exception=exc).error("Unhandled exception method={} path={}", req.method, path)
        msg = {"status_code": 500, "status_message": str(exc)}
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content=msg)

    code = msg["status_code"]
    cause = exc.exception if isinstance(exc, BaseErrorCode) else None
    level = "ERROR" if 500 <= code < 600 or cause is not None else "WARNING"
    logger.log(
        level,
        "Request failed method={} path={} code={} type={} cause={}",
        req.method,
        path,
        code,
        type(exc).__name__,
        type(cause).__name__ if cause is not None else "-",
    )
    return JSONResponse(content=msg)


def handle_request_validation_error(req: Request, exc: RequestValidationError) -> JSONResponse:
    path = urlsplit(str(req.url)).path
    if path.startswith("/api/v1/auth/"):
        from bisheng.common.errcode.platform_auth import PlatformAuthError

        error = PlatformAuthError("invalid_auth_request")
        return JSONResponse(error.payload(), status_code=error.http_status, headers={"Cache-Control": "no-store"})
    # Pydantic validator context can contain ValueError instances.
    errors = redact_validation_errors(exc.errors())
    msg = jsonable_encoder(
        {"status_code": status.HTTP_422_UNPROCESSABLE_ENTITY, "status_message": errors},
        custom_encoder={ValueError: str},
    )
    logger.warning("Request validation failed method={} path={} code=422 errors={}", req.method, path, len(errors))
    return JSONResponse(content=msg)


_EXCEPTION_HANDLERS = {
    HTTPException: handle_http_exception,
    RequestValidationError: handle_request_validation_error,
    BaseErrorCode: handle_http_exception,
    Exception: handle_http_exception,
}


def _register_permission_runtime_contexts() -> None:
    if not settings.openfga.enabled:
        return
    from bisheng.api.services.f048_permission_runtime import (
        initialize_f048_api_runtime,
    )
    from bisheng.department.domain.services.department_projection_scope import (
        get_department_projection_scope,
        register_department_projection_runtime_context,
    )
    from bisheng.llm.application.model_provider_projection import get_model_provider_projection_scope
    from bisheng.permission.application.process_runtime import (
        register_f048_permission_runtime_context,
    )

    async def initialize(client):
        return await initialize_f048_api_runtime(
            client,
            external_scopes={
                "department": get_department_projection_scope(),
                "llm_model_deletion": get_model_provider_projection_scope(),
            },
        )

    register_f048_permission_runtime_context(initialize)
    register_department_projection_runtime_context()


def _register_app_publish_composition() -> None:
    """Subscribe F055 to F054's deletion event in this process.

    Also installed in ``worker/main.py``: the API process serves the detail
    page's delete button, the Celery worker runs the approval outbox. Wiring
    only one of them looks correct in every manual test and silently fails in
    production (F055 design D16).
    """
    try:
        from bisheng.app_publish.composition import register as register_app_publish

        register_app_publish()
    except Exception:
        logger.exception("app_publish composition root failed to register; continuing startup")


def _register_resource_reference_composition() -> None:
    from bisheng.resource_reference.composition import register

    register()
    from bisheng.tenant.application.tenant_creation import (
        create_mounted_tenant_with_coverage,
        create_tenant_with_coverage,
    )
    from bisheng.tenant.domain.services.tenant_service import TenantService

    TenantService.configure_creation(create_tenant_with_coverage)
    from bisheng.tenant.domain.services.tenant_mount_service import TenantMountService

    TenantMountService.configure_creation(create_mounted_tenant_with_coverage)


async def _prepare_native_reference_permissions() -> None:
    """Await permission readiness before synchronous business readers run."""
    if not settings.openfga.enabled:
        return
    from bisheng.permission.application.process_runtime import get_f048_process_runtime

    await get_f048_process_runtime()


def _log_usage_mode_backfill(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.opt(exception=task.exception()).error("capability usage modes backfill failed; resumes on next start")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from bisheng.admin.application.request_admission import install_request_admission
    from bisheng.telemetry.composition import register as register_telemetry
    from bisheng.tenant.application.market_defaults import initialize_public_markets

    set_logger_config(settings.logger_conf)
    register_telemetry()
    install_request_admission(app)
    # The async DB / Redis / OpenFGA clients are process-wide and bound to the loop
    # that opened each connection. Make this serving loop the process's only bridge
    # loop, so sync code in plain threads (run_async_safe) and LangChain callbacks
    # (run_on_bridge_loop) never open or reuse a pooled connection on another loop.
    set_preferred_bridge_loop(asyncio.get_running_loop())
    async with AsyncExitStack() as stack:
        stack.callback(set_preferred_bridge_loop, None)
        await stack.enter_async_context(app.state.open_mcp_runtime.lifespan())
        await stack.enter_async_context(app.state.work_mcp_runtime.run())
        await initialize_app_context(config=settings)
        from bisheng.chat_session.domain.services.search_events import register_search_events

        register_search_events()
        _register_permission_runtime_contexts()
        await _prepare_native_reference_permissions()
        _register_app_publish_composition()
        _register_resource_reference_composition()
        from bisheng.app_runtime.domain.services.entry_authz_service import diagnose_obo_configuration

        diagnose_obo_configuration()
        open_api_call_audit_service.start()
        # F051: the model protocol face writes one model_call_record per call
        # write-behind. Own writer, own table — the audit page must not be drowned
        # by a face a local coding agent calls in a loop.
        model_call_record_writer.start()
        try:
            # This hook runs only if API startup inserts the root tenant itself.
            await init_default_data(reference_bootstrap=initialize_public_markets)
            # F035 task-mode compatibility data remains unrelated to F048 resource
            # authorization and is safe to maintain independently.
            try:
                from bisheng.linsight.domain.services.task_mode_menu_backfill import (
                    backfill_linsight_task_mode_web_menu,
                )

                await backfill_linsight_task_mode_web_menu()
            except Exception:
                logger.exception("linsight task-mode menu backfill failed; continuing startup")
            # F118: legacy default JSON conversion is an offline upgrade step
            # after service shutdown and formal baseline freeze. API startup
            # must never change a source payload without its reference index.
            try:
                from bisheng.dsh.domain.services.workbench_visibility_backfill import (
                    backfill_workbench_model_visibility,
                )

                await asyncio.to_thread(backfill_workbench_model_visibility)
            except Exception:
                logger.exception("workbench model visibility backfill failed; continuing startup")
            # Skill bundles moved from node-local disk to object storage. Publish what
            # this host still holds so an upgraded deployment heals itself; anything it
            # cannot resolve is logged by name for the operator to run the migration
            # script on the host that has it. Runs before seeding: built-in rows are
            # left to the seeder, which republishes them from the image.
            try:
                from bisheng.linsight.domain.services.skill_bundle_backfill import (
                    backfill_skill_bundles_from_local_disk,
                )

                await backfill_skill_bundles_from_local_disk()
            except Exception:
                logger.exception("linsight skill bundle backfill failed; continuing startup")
            # Ships the kernel's built-in skills into every tenant so a fresh deploy
            # has them without any operator step. Content-addressed and idempotent:
            # an unchanged image costs one existence probe per skill.
            try:
                from bisheng.linsight.domain.services.builtin_skill_seeder import seed_builtin_skills

                await seed_builtin_skills()
            except Exception:
                logger.exception("built-in linsight skill seeding failed; continuing startup")
            # F006: per-tenant usage-mode upgrade in the background; readers keep the old meaning until done.
            from bisheng.workstation.domain.services.capability_usage_mode_backfill import run_startup_backfill

            usage_mode_backfill = asyncio.create_task(run_startup_backfill())
            usage_mode_backfill.add_done_callback(_log_usage_mode_backfill)
            # LangfuseInstance.update()
            try:
                yield
            finally:
                usage_mode_backfill.cancel()
                await asyncio.gather(usage_mode_backfill, return_exceptions=True)
        finally:
            await open_api_call_audit_service.stop()
            await model_call_record_writer.stop()
            # Hosted-app access records are written fire-and-forget (F054 AC-38);
            # give the in-flight ones a bounded chance to land before the database
            # goes away, so a deploy restart is not a silent gap in an audit asset.
            await flush_pending_access_records(timeout=5.0)
            from bisheng.dsh.api.endpoints.mobile import close_mobile_service

            await close_mobile_service()
            try:
                dsh_runtime = getattr(app.state, "dsh_runtime", None)
                if dsh_runtime is not None:
                    await dsh_runtime.close()
            finally:
                thread_pool.tear_down()
                await close_app_context()


def create_app():
    """Create the FastAPI app and include the router."""

    app = FastAPI(
        exception_handlers=_EXCEPTION_HANDLERS,
        lifespan=lifespan,
    )
    app.state.open_mcp_runtime = create_open_mcp_runtime()
    # /api/v2 and /api/v3 answer with real HTTP status codes while keeping the
    # platform envelope in the body. Registered via add_exception_handler rather
    # than in ``_EXCEPTION_HANDLERS`` because they must sit *below*
    # ``BaseErrorCode`` in the lookup — Starlette walks ``type(exc).__mro__``
    # and picks the first registered class, so the narrower handlers win for
    # their own errors and ``handle_http_exception`` keeps every other error
    # unchanged.
    app.state.work_mcp_runtime = create_work_mcp_runtime()
    register_open_api_exception_handlers(app)
    install_open_api_schema(app)
    register_public_exception_handlers(app)
    # F054: app-proxy branches on a real 401 to tell "our shared secret is
    # wrong" from "this visitor may not enter" (which is 200 + a decision).
    register_app_runtime_exception_handlers(app)

    # Browsers reject ACAO=* when axios uses withCredentials=true.
    # Override with comma-separated BISHENG_CORS_ORIGINS when needed.
    # BISHENG_CORS_ORIGINS=http://localhost:3001,http://127.0.0.1:3001
    _cors_raw = (os.getenv("BISHENG_CORS_ORIGINS") or "").strip()
    if _cors_raw:
        origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]
    else:
        origins = [
            "http://localhost:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]

    @app.get("/health")
    def get_health():
        return {"status": "OK"}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Management-Tenant", "X-Management-Tenant-Source", "X-Trace-ID", "Content-Disposition"],
    )

    # Starlette middleware uses LIFO registration — the middleware added
    # latest is the *outermost* on inbound. We want CustomMiddleware (JWT
    # decode + visible_tenant_ids) to run *before* AdminScopeMiddleware on
    # the inbound path, which means AdminScopeMiddleware must be added
    # *first* (inner). See ``common/middleware/admin_scope.py`` docstring.
    # Scope admission is installed after routing; no competing prefix middleware.
    app.add_middleware(OpenMcpDispatchMiddleware, mcp_app=app.state.open_mcp_runtime.app)
    app.add_middleware(OpenApiAuditMiddleware)
    app.add_middleware(CustomMiddleware)
    app.add_middleware(WebSocketLoggingMiddleware)

    @app.exception_handler(AuthJWTException)
    def authjwt_exception_handler(request: Request, exc: AuthJWTException):
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    from bisheng.common.errcode.platform_auth import PlatformAuthError

    @app.exception_handler(PlatformAuthError)
    async def platform_auth_error_handler(request: Request, exc: PlatformAuthError):
        return JSONResponse(status_code=exc.http_status, content=exc.payload(), headers={"Cache-Control": "no-store"})

    app.include_router(router)
    from bisheng.dsh.api.router import compatibility_router
    from bisheng.oauth2_provider.api.router import well_known_router

    app.include_router(compatibility_router)
    app.include_router(well_known_router)
    app.include_router(router_rpc)
    app.include_router(router_public)
    app.include_router(runtime_material_router)
    from bisheng.department.api.endpoints.department_limit import (
        router as department_limit_router,
    )

    app.include_router(
        department_limit_router,
        prefix="/api/department-limit",
        tags=["Department traffic"],
    )
    from bisheng.admin.application.request_admission import install_request_admission
    from bisheng.common.request_scope import RequestScope, inherit_scope, request_scope

    # External protocols retain their own authenticators and tenant proofs.
    for own_router in (compatibility_router, router_public, runtime_material_router):
        inherit_scope(own_router, RequestScope.CREDENTIAL)
    inherit_scope(well_known_router, RequestScope.PUBLIC)
    # include_router copies route objects; metadata belongs to their endpoints.
    inherit_scope(department_limit_router, RequestScope.TENANT)
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        if getattr(endpoint, "__module__", "") == "fastapi.applications" or route.path == "/health":
            request_scope(RequestScope.PUBLIC)(endpoint)
    install_request_admission(app)
    if settings.debug:
        import tracemalloc

        tracemalloc.start()

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=7860, workers=1, log_config=None)
