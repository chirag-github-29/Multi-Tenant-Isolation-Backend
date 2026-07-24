from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import Base, engine
from app import models  # noqa: F401
from app.logging_config import setup_logging, RequestIdMiddleware
from app.health import router as health_router
from app.routes_tenants import router as tenants_router
from app.routes_tasks import router as tasks_router
from app.routes_reports import router as reports_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Nomad", lifespan=lifespan)

app.add_middleware(RequestIdMiddleware)
app.include_router(health_router)
app.include_router(tenants_router)
app.include_router(tasks_router)
app.include_router(reports_router)


@app.get("/")
def root():
    return {"service": "nomad", "status": "running"}