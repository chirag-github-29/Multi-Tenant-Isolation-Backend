"""API routers export."""
from fastapi import APIRouter

from app.api.routes_auth import router as auth_router
from app.api.routes_keys import router as keys_router
from app.api.routes_projects import router as projects_router
from app.api.routes_reports import router as reports_router
from app.api.routes_tasks import router as tasks_router
from app.api.routes_users import router as users_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(keys_router)
api_router.include_router(projects_router)
api_router.include_router(tasks_router)
api_router.include_router(reports_router)
api_router.include_router(users_router)

__all__ = [
    "api_router",
    "auth_router",
    "keys_router",
    "projects_router",
    "tasks_router",
    "reports_router",
    "users_router",
]

