# app.py
import sys
import asyncio
import os
from pathlib import Path

agent_dir = Path(__file__).resolve().parent
project_root = agent_dir.parent
for folder in [project_root, project_root / "data-pipeline", project_root / "data-persistence", project_root / "toolset"]:
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from agent.api.chat_routes import router as chat_router
from agent.api.config_routes import router as config_router
from agent.api.internal_memory_routes import router as internal_memory_router
from agent.api.research_routes import router as research_router
from agent.api.access_routes import router as access_router
from agent.service.permission_service import PermissionResolutionError
from agent.config.settings import settings
from agent.logger.logger import get_logger, setup_logger
from agent.runtime.lifecycle import get_application_container
from deep_research.execution import ResearchRuntimeService
from deep_research.access import ResearchAccessPolicy


# 初始化日志
setup_logger(level=settings.LOG_LEVEL, log_file=settings.LOG_FILE)
logger = get_logger(__name__)


async def _run_research_dispatcher(
    runtime: ResearchRuntimeService,
    stop_event: asyncio.Event,
) -> None:
    """Run bounded durable scans away from the latency-sensitive Chat path."""

    while not stop_event.is_set():
        try:
            await asyncio.to_thread(runtime.scan_once)
        except Exception:
            logger.exception("Deep Research dispatcher scan failed")
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=settings.RESEARCH_DISPATCH_INTERVAL_SECONDS,
            )
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    logger.info(f"Starting {settings.APP_NAME}")

    container = get_application_container()
    app.state.application_container = container
    app.state.agent = container.startup()
    logger.info("Application-scoped Agent, LLM client, registry and tools initialized")
    warmup_task = asyncio.create_task(asyncio.to_thread(container.warmup_retrieval))
    app.state.retrieval_warmup_task = warmup_task

    app.state.research_access_policy = ResearchAccessPolicy(app.state.agent.permission_service)
    research_runtime = ResearchRuntimeService.from_enterprise_catalog(
        database_path=settings.RESEARCH_DATABASE_PATH,
        checkpoint_path=settings.RESEARCH_CHECKPOINT_PATH,
        search_tool=app.state.agent.registry.get_tool("search_documents"),
        read_tool=app.state.agent.registry.get_tool("get_document"),
        access_policy=app.state.research_access_policy,
        report_api_base=settings.LLM_API_BASE,
        report_api_key=settings.LLM_API_KEY,
        report_model=settings.LLM_MODEL,
    )
    app.state.research_runtime_service = research_runtime
    research_stop_event = asyncio.Event()
    from data_persistence.runtime import enabled as multi_instance_enabled
    if multi_instance_enabled():
        from data_persistence.runtime import RuntimeRepository, redis_client
        if settings.RESEARCH_DEVELOPMENT_MODE:
            raise RuntimeError('multi_instance_disallows_research_development_mode')
        with RuntimeRepository().transaction() as connection:
            if not connection.execute('SELECT version FROM runtime_schema_versions WHERE version=1').fetchone():
                raise RuntimeError('shared_runtime_migration_required')
        for kind in ('session','quota','events'):
            redis_client(kind).ping()
        research_dispatcher_task = None
    else:
        research_dispatcher_task = asyncio.create_task(
            _run_research_dispatcher(research_runtime, research_stop_event)
        )
    app.state.research_dispatcher_task = research_dispatcher_task
    logger.info("Deep Research scheduling mode=%s", 'shared_workers' if multi_instance_enabled() else 'local_dispatcher')

    if private_files_app is not None:
        async with private_files_app.router.lifespan_context(private_files_app):
            yield
    else:
        yield

    research_stop_event.set()
    if research_dispatcher_task is not None:
        await research_dispatcher_task
    research_runtime.close()
    if not warmup_task.done():
        warmup_task.cancel()
    container.shutdown()
    logger.info("Shutting down")


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    lifespan=lifespan
)

# Upload/storage APIs share the Agent process; parsing and ingestion belong to Pipeline.
private_files_app = None
if any(os.getenv(name, "false").lower() in {"true", "1", "yes"}
       for name in ("ATTACHMENTS_ENABLED", "PERSONAL_LIBRARY_ENABLED")):
    from agent.api.private_files import app as private_files_app
    app.mount("/private-files", private_files_app)


@app.exception_handler(RequestValidationError)
async def private_validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/internal/"):
        return JSONResponse(status_code=422, content={"detail": "invalid_memory_context"})
    return await request_validation_exception_handler(request, exc)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def readiness() -> dict[str, str | bool | int]:
    snapshot = get_application_container().snapshot()
    return {
        "status": "ready" if snapshot.retrieval_ready else "degraded",
        "initialized": snapshot.initialized,
        "initialization_count": snapshot.initialization_count,
        "initialization_ms": snapshot.initialization_ms,
        "retrieval_ready": snapshot.retrieval_ready,
        "detail": snapshot.retrieval_error,
    }


app.include_router(chat_router, prefix="/api")
app.include_router(config_router)
app.include_router(internal_memory_router, prefix="/api/internal")
app.include_router(research_router, prefix="/api")
app.include_router(access_router, prefix="/api")


@app.exception_handler(PermissionResolutionError)
async def access_error(request: Request, exc: PermissionResolutionError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.code}, headers={"Cache-Control": "no-store"})


# 添加直接运行的入口
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG
    )
