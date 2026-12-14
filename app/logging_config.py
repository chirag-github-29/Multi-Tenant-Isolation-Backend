"""Structured logging configuration and X-Request-ID correlation middleware."""
import contextvars
import json
import logging
import time
import uuid
from typing import Callable
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

# Context variables for request tracing & tenant isolation
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
tenant_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("tenant_id", default="-")


class JSONFormatter(logging.Formatter):
    """Formats log records as structured single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", request_id_ctx.get()),
            "tenant_id": getattr(record, "tenant_id", tenant_id_ctx.get()),
        }
        if record.exc_info:
            log_obj["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_obj)


def setup_logging(level: str = "INFO") -> None:
    """Initialize structured logging across the application."""
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))


logger = logging.getLogger("nomad.access")


async def _write_usage_event(ctx: dict, status_code: int, duration_ms: float) -> None:
    """
    Persist a UsageEvent in its own short-lived session so the write survives
    even when the request session was rolled back (e.g. on 4xx / 5xx).
    Errors are silently swallowed — a telemetry failure must never break the response.
    """
    try:
        from app.database import AsyncSessionLocal
        from app.models.audit import UsageEvent

        async with AsyncSessionLocal() as session:
            event = UsageEvent(
                tenant_id=ctx["tenant_id"],
                endpoint=ctx["endpoint"],
                method=ctx["method"],
                status_code=status_code,
                response_time_ms=round(duration_ms, 2),
            )
            session.add(event)
            await session.commit()
    except Exception as exc:  # pragma: no cover
        logging.getLogger("nomad.telemetry").warning(
            "Failed to write UsageEvent: %s", exc
        )


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Middleware attaching X-Request-ID, forwarding rate-limit headers, and
    recording UsageEvents after every authenticated response."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Resolve or generate X-Request-ID
        req_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
        req_token = request_id_ctx.set(req_id)
        start_time = time.perf_counter()

        try:
            try:
                response = await call_next(request)
            except Exception:
                duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                logger.error(
                    f"{request.method} {request.url.path} 500 in {duration_ms}ms",
                    extra={"request_id": req_id, "tenant_id": tenant_id_ctx.get()},
                    exc_info=True,
                )
                usage_ctx = getattr(request.state, "usage_event_ctx", None)
                if usage_ctx:
                    try:
                        await _write_usage_event(usage_ctx, 500, duration_ms)
                    except Exception:
                        pass
                raise

            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            response.headers["X-Request-ID"] = req_id

            # Forward rate-limit headers set by the auth dependency
            rl_headers: dict = getattr(request.state, "rate_limit_headers", {})
            for header_name, header_value in rl_headers.items():
                response.headers[header_name] = header_value

            # Add Retry-After on 429 responses (already set by deps, but ensure it's present)
            if response.status_code == 429 and "Retry-After" not in response.headers:
                response.headers["Retry-After"] = "60"

            # Log completion
            logger.info(
                f"{request.method} {request.url.path} {response.status_code} in {duration_ms}ms",
                extra={"request_id": req_id, "tenant_id": tenant_id_ctx.get()},
            )

            # Write UsageEvent AFTER response with the real status code and duration.
            # Short-lived session ensures it persists even for 4xx/5xx responses.
            # Errors are caught so they never break the response.
            usage_ctx = getattr(request.state, "usage_event_ctx", None)
            if usage_ctx:
                try:
                    await _write_usage_event(usage_ctx, response.status_code, duration_ms)
                except Exception:
                    pass

            return response
        finally:
            # Reset only after all logging/telemetry for this request is done,
            # so nothing in that tail ever falls back to the parent's request_id.
            request_id_ctx.reset(req_token)
