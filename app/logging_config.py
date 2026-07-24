import logging
import uuid
import contextvars

from starlette.middleware.base import BaseHTTPMiddleware

# Context variables so tenant_id/request_id can be injected into log lines
# from anywhere in the code (e.g. deps.py), not just this middleware.
request_id_ctx = contextvars.ContextVar("request_id", default="-")
tenant_id_ctx = contextvars.ContextVar("tenant_id", default="-")


class ContextFilter(logging.Filter):
    def filter(self, record):
        if not hasattr(record, "request_id"):
            record.request_id = request_id_ctx.get()
        if not hasattr(record, "tenant_id"):
            record.tenant_id = tenant_id_ctx.get()
        return True


def setup_logging():
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | req=%(request_id)s | tenant=%(tenant_id)s | %(message)s"
    )
    handler.setFormatter(formatter)
    handler.addFilter(ContextFilter())

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(logging.INFO)


logger = logging.getLogger("nomad")


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        request_id = str(uuid.uuid4())[:8]
        token = request_id_ctx.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = request_id

        # Pass request_id explicitly via `extra` instead of relying on
        # the contextvar being visible at log time (BaseHTTPMiddleware
        # can run call_next in a way that breaks contextvar propagation).
        logger.info(
            f"{request.method} {request.url.path} -> {response.status_code}",
            extra={"request_id": request_id, "tenant_id": tenant_id_ctx.get()},
        )
        return response