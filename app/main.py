"""FastAPI Application entry point: routers, middleware, lifecycle, and health checks."""
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import api_router
from app.config import settings
from app.core.errors import AppError, RateLimitExceeded
from app.core.redis import check_redis_health, close_redis
from app.core.purge import run_purge_loop
from app.database import engine, init_db
from app.logging_config import RequestIdMiddleware, setup_logging
from app.ui import templates
from app.ui.routes_dashboard import router as ui_dashboard_router
from app.ui.routes_projects_ui import router as ui_projects_router
from app.ui.routes_tasks_ui import router as ui_tasks_router
from app.ui.routes_users_ui import router as ui_users_router


# Setup structured logging
setup_logging(level="DEBUG" if settings.DEBUG else "INFO")
logger = logging.getLogger("nomad.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and graceful shutdown lifecycle."""
    logger.info("Starting up Nomad_new multi-tenant platform...")
    # Initialize database tables
    try:
        await init_db()
        logger.info("Database schemas verified/initialized.")
    except Exception as exc:
        logger.critical("Database initialization failed: %s", exc)

    # Check Redis connectivity
    redis_ok = await check_redis_health()
    logger.info("Redis health check on startup: %s", "CONNECTED" if redis_ok else "UNREACHABLE")

    # Start background purge loop (permanently deletes items soft-deleted
    # more than PURGE_AFTER_DAYS days ago, runs every PURGE_INTERVAL_HOURS hours)
    import asyncio
    purge_task = asyncio.create_task(run_purge_loop(), name="purge-loop")
    logger.info(
        "Purge loop scheduled: every %dh, retention %d days.",
        settings.PURGE_INTERVAL_HOURS,
        settings.PURGE_AFTER_DAYS,
    )

    yield

    logger.info("Shutting down Nomad_new...")
    purge_task.cancel()
    try:
        await purge_task
    except asyncio.CancelledError:
        pass  # expected on clean shutdown
    await close_redis()
    await engine.dispose()
    logger.info("Resources released successfully.")


# App Initialization
app = FastAPI(
    title=settings.APP_NAME,
    description="Production-grade multi-tenant B2B SaaS platform with dual-auth, Redis Lua rate-limiting, and HTMX UI.",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
)

# Middleware: CORS
# Always use an explicit origin allow-list — never combine a wildcard origin
# with allow_credentials=True, since that lets Starlette reflect any
# requesting origin and effectively allow credentialed requests from anywhere.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Middleware: Request Tracing & Correlation ID
app.add_middleware(RequestIdMiddleware)


# Exception Handlers
def _render_429(request: Request, retry_after: int | str):
    headers = {"Retry-After": str(retry_after)}
    if request.headers.get("HX-Request"):
        return HTMLResponse(
            f'<div class="p-4 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-sm">Too many requests, retry in {retry_after} seconds.</div>',
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers=headers,
        )
    return templates.TemplateResponse(
        request,
        "429.html",
        {"retry_after": retry_after},
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        headers=headers,
    )


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    if request.url.path.startswith("/ui"):
        return _render_429(request, exc.retry_after)
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={"detail": exc.message, "retry_after": exc.retry_after},
        headers={"Retry-After": str(exc.retry_after)},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS and request.url.path.startswith("/ui"):
        retry_after = exc.headers.get("Retry-After", "60") if exc.headers else "60"
        return _render_429(request, retry_after)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    # Match the shape FastAPI's own HTTPException handler produces
    # ({"detail": ...} with no extra keys) so the response body is
    # identical regardless of whether an endpoint raises AppError directly
    # or explicitly catches it and re-raises HTTPException.
    content = {"detail": exc.message}
    if exc.details is not None:
        content["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content=content)


# Health Check
@app.get("/health", tags=["Observability"])
async def health_check():
    """Verify live connectivity of MySQL and Redis services."""
    mysql_status = "ok"
    redis_status = "ok"

    # MySQL Ping
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Healthcheck: MySQL failed: %s", exc)
        mysql_status = "error"

    # Redis Ping
    if not await check_redis_health():
        redis_status = "error"

    overall_healthy = (mysql_status == "ok" and redis_status == "ok")
    status_code = status.HTTP_200_OK if overall_healthy else status.HTTP_503_SERVICE_UNAVAILABLE

    return JSONResponse(
        status_code=status_code,
        content={
            "status": "healthy" if overall_healthy else "degraded",
            "mysql": mysql_status,
            "redis": redis_status,
            "environment": settings.ENVIRONMENT,
        },
    )


# Static Files Mount
static_dir = Path(__file__).resolve().parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

# Mount REST API Router
app.include_router(api_router)

# Mount Server-Driven UI Routers
app.include_router(ui_dashboard_router)
app.include_router(ui_projects_router)
app.include_router(ui_tasks_router)
app.include_router(ui_users_router)



# Root Redirect
@app.get("/", include_in_schema=False)
async def root():
    """Redirect home route to the UI dashboard portal."""
    return RedirectResponse(url="/ui/dashboard", status_code=status.HTTP_307_TEMPORARY_REDIRECT)
