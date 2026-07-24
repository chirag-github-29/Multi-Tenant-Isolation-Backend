from fastapi import APIRouter
from sqlalchemy import text
import redis

from app.db import SessionLocal
from app.config import REDIS_URL

router = APIRouter()


@router.get("/health")
def health_check():
    status = {"status": "ok", "mysql": "ok", "redis": "ok"}
    http_status = 200

    # Check MySQL
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
    except Exception as e:
        status["mysql"] = f"error: {str(e)}"
        status["status"] = "unhealthy"
        http_status = 503

    # Check Redis
    try:
        r = redis.Redis.from_url(REDIS_URL)
        r.ping()
    except Exception as e:
        status["redis"] = f"error: {str(e)}"
        status["status"] = "unhealthy"
        http_status = 503

    from fastapi.responses import JSONResponse
    return JSONResponse(content=status, status_code=http_status)