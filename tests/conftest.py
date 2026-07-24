import pytest

from app.db import Base, engine
from app import models  # noqa: F401 — ensures models are registered with Base before create_all


@pytest.fixture(scope="session", autouse=True)
def create_tables():
    """Explicitly create all tables before any test runs.

    Without this, tests rely on FastAPI's `lifespan` startup event to
    create tables — but TestClient(app) only triggers lifespan events
    when used as a context manager (`with TestClient(app) as client`),
    which our test files don't do. Locally this bug was silently masked
    because tables already existed from earlier manual Docker runs; in a
    fresh CI database it fails outright. This fixture makes table
    creation explicit and correct regardless of prior state.
    """
    Base.metadata.create_all(bind=engine)
    yield