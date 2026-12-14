"""Server-driven UI configuration, Jinja2 template loader, and HTMX auth helpers."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates

from app.api.deps import AuthContext, Permission, get_optional_auth

# Templates directory path
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


# ---------------------------------------------------------------------------
# Jinja2 custom filters
# ---------------------------------------------------------------------------

def _relative_time(dt: Optional[datetime]) -> str:
    """Return a human-readable relative time string, e.g. '2 hours ago'."""
    if dt is None:
        return ""
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = now - dt
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return "just now"
    if seconds < 60:
        return f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    if days < 30:
        return f"{days}d ago"
    months = days // 30
    if months < 12:
        return f"{months}mo ago"
    years = days // 365
    return f"{years}y ago"


templates.env.filters["relative_time"] = _relative_time


# ---------------------------------------------------------------------------
# Auth/HTMX dependencies
# ---------------------------------------------------------------------------

def require_htmx(request: Request) -> None:
    """Dependency that ensures requests are initiated by HTMX."""
    if not request.headers.get("HX-Request"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expected HTMX request header (HX-Request)",
        )


async def ui_context(
    request: Request,
    auth: Optional[AuthContext] = Depends(get_optional_auth),
) -> AuthContext:
    """
    Dependency for web UI routes.
    If authenticated, returns AuthContext.
    If unauthenticated, redirects browser to /ui/login.
    If rate-limited (429), renders a brief retry page instead of redirecting.
    """
    if not auth:
        raise HTTPException(
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Location": "/ui/login"},
        )
    return auth


def ui_require(perm: Permission) -> Callable:
    """Check permission for UI / HTMX operations, returning 403 on breach."""
    async def _check(ctx: AuthContext = Depends(ui_context)) -> AuthContext:
        if not ctx.has(perm):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You lack permission to perform '{perm.value}'",
            )
        return ctx
    return _check


__all__ = [
    "templates",
    "require_htmx",
    "ui_context",
    "ui_require",
]
