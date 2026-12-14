"""Pytest test configuration and fixtures."""
import asyncio
import os

# Configure test environment variables before app imports
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["ENVIRONMENT"] = "test"
os.environ["REDIS_FAIL_MODE"] = "open"
# Tests simulate distinct client IPs via X-Forwarded-For (httpx's test
# transport otherwise reports the same client host for every request), so
# trust the header in this test environment only — never in production
# unless the app is actually behind a proxy that sets it itself.
os.environ["TRUST_PROXY_HEADERS"] = "True"

from typing import AsyncGenerator
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.core.security import create_access_token, generate_api_key, get_password_hash
from app.database import Base
from app.main import app
from app.models.api_key import ApiKey, ApiKeyScope
from app.models.tenant import Tenant, User, UserRole

from sqlalchemy.pool import StaticPool
import app.database as app_db

# Use SQLite in-memory for fast, isolated testing
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

app_db.engine = test_engine
app_db.AsyncSessionLocal = TestSessionLocal


@pytest_asyncio.fixture(scope="session")
def event_loop():
    """Create session-scoped event loop for pytest-asyncio."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(autouse=True)
async def setup_test_db():
    """Create all tables before each test and drop them after."""
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide transactional test database session."""
    async with TestSessionLocal() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Provide AsyncClient wired with test database session override."""
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def tenant_a(db_session: AsyncSession) -> Tenant:
    """Create primary Tenant A."""
    tenant = Tenant(name="Acme Corp", tier="free", is_active=True)
    db_session.add(tenant)
    await db_session.commit()
    await db_session.refresh(tenant)
    return tenant


@pytest_asyncio.fixture
async def user_a(db_session: AsyncSession, tenant_a: Tenant) -> User:
    """Create Owner user for Tenant A."""
    user = User(
        tenant_id=tenant_a.id,
        email="alice@acme.com",
        hashed_password=get_password_hash("Secret123!"),
        role=UserRole.OWNER,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def token_a(user_a: User, tenant_a: Tenant) -> str:
    """Issue JWT token for Tenant A Owner."""
    return create_access_token(
        data={"sub": user_a.id, "tenant_id": tenant_a.id, "role": user_a.role.value, "email": user_a.email}
    )


@pytest_asyncio.fixture
async def api_key_a(db_session: AsyncSession, tenant_a: Tenant, user_a: User) -> tuple[ApiKey, str]:
    """Issue valid API Key for Tenant A with 'write' scope."""
    raw_key, prefix, key_hash = generate_api_key()
    key = ApiKey(
        tenant_id=tenant_a.id,
        user_id=user_a.id,
        name="Production Key A",
        prefix=prefix,
        sha256_hash=key_hash,
        scope=ApiKeyScope.WRITE,
        is_active=True,
    )
    db_session.add(key)
    await db_session.commit()
    await db_session.refresh(key)
    return key, raw_key


@pytest_asyncio.fixture
async def read_only_api_key_a(db_session: AsyncSession, tenant_a: Tenant, user_a: User) -> tuple[ApiKey, str]:
    """Issue a read-only scoped API Key for Tenant A."""
    raw_key, prefix, key_hash = generate_api_key()
    key = ApiKey(
        tenant_id=tenant_a.id,
        user_id=user_a.id,
        name="Read Only Key A",
        prefix=prefix,
        sha256_hash=key_hash,
        scope=ApiKeyScope.READ,
        is_active=True,
    )
    db_session.add(key)
    await db_session.commit()
    await db_session.refresh(key)
    return key, raw_key


@pytest_asyncio.fixture
async def keyless_admin_api_key_a(db_session: AsyncSession, tenant_a: Tenant) -> tuple[ApiKey, str]:
    """An admin-scope API key with no associated user_id.

    Models an M2M credential that was provisioned directly (e.g. by an
    infra/ops process) rather than minted by a logged-in user. Used to
    verify that actor attribution in audit logs falls back to the key's
    own id rather than a bare "api_key" string when there's no user to
    attribute the action to.
    """
    raw_key, prefix, key_hash = generate_api_key()
    key = ApiKey(
        tenant_id=tenant_a.id,
        user_id=None,
        name="Ops Key A (no user)",
        prefix=prefix,
        sha256_hash=key_hash,
        scope=ApiKeyScope.ADMIN,
        is_active=True,
    )
    db_session.add(key)
    await db_session.commit()
    await db_session.refresh(key)
    return key, raw_key


@pytest_asyncio.fixture
async def tenant_b(db_session: AsyncSession) -> Tenant:
    """Create competitor Tenant B for data isolation verification."""
    tenant = Tenant(name="Beta Industries", tier="free", is_active=True)
    db_session.add(tenant)
    await db_session.commit()
    await db_session.refresh(tenant)
    return tenant


@pytest_asyncio.fixture
async def user_b(db_session: AsyncSession, tenant_b: Tenant) -> User:
    """Create Owner user for Tenant B."""
    user = User(
        tenant_id=tenant_b.id,
        email="bob@beta.com",
        hashed_password=get_password_hash("Secret123!"),
        role=UserRole.OWNER,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def token_b(user_b: User, tenant_b: Tenant) -> str:
    """Issue JWT token for Tenant B Owner."""
    return create_access_token(
        data={"sub": user_b.id, "tenant_id": tenant_b.id, "role": user_b.role.value, "email": user_b.email}
    )


@pytest_asyncio.fixture
async def api_key_b(db_session: AsyncSession, tenant_b: Tenant, user_b: User) -> tuple[ApiKey, str]:
    """Issue valid API Key for Tenant B."""
    raw_key, prefix, key_hash = generate_api_key()
    key = ApiKey(
        tenant_id=tenant_b.id,
        user_id=user_b.id,
        name="Beta Worker Key",
        prefix=prefix,
        sha256_hash=key_hash,
        scope=ApiKeyScope.WRITE,
        is_active=True,
    )
    db_session.add(key)
    await db_session.commit()
    await db_session.refresh(key)
    return key, raw_key
