"""Seed database with initial tenants, admin users, API keys, and demo projects."""
import asyncio
import os
import sys

# Ensure repository root is on Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select
from app.database import AsyncSessionLocal, engine, init_db
from app.core.security import generate_api_key, get_password_hash
from app.models.tenant import Tenant, User, UserRole
from app.models.api_key import ApiKey, ApiKeyScope
from app.models.resource import Project


async def seed():
    print("Initializing database schema...")
    await init_db()

    async with AsyncSessionLocal() as session:
        # Check if already seeded
        res = await session.execute(select(Tenant).limit(1))
        if res.scalar_one_or_none():
            print("[WARNING] Database already contains tenants. Skipping seed.")
            return

        print("Seeding Tenant 1: Acme Corp (Free Tier)...")
        tenant_1 = Tenant(name="Acme Corp", tier="free", is_active=True)
        session.add(tenant_1)
        await session.flush()

        user_1 = User(
            tenant_id=tenant_1.id,
            email="admin@acme.com",
            hashed_password=get_password_hash("Admin123!"),
            role=UserRole.OWNER,
            is_active=True,
        )
        session.add(user_1)
        await session.flush()

        raw_key_1, prefix_1, hash_1 = generate_api_key()
        api_key_1 = ApiKey(
            tenant_id=tenant_1.id,
            user_id=user_1.id,
            name="Acme CI Pipeline",
            prefix=prefix_1,
            sha256_hash=hash_1,
            scope=ApiKeyScope.WRITE,
            is_active=True,
        )
        session.add(api_key_1)

        # Seed sample projects for Tenant 1
        proj_1 = Project(tenant_id=tenant_1.id, name="Campus Recruitment Portal", description="Automated placement pipeline")
        proj_2 = Project(tenant_id=tenant_1.id, name="Interview Scheduling Service", description="Calendar sync engine")
        session.add_all([proj_1, proj_2])

        print("Seeding Tenant 2: Stark Industries (Pro Tier)...")
        tenant_2 = Tenant(name="Stark Industries", tier="pro", is_active=True)
        session.add(tenant_2)
        await session.flush()

        user_2 = User(
            tenant_id=tenant_2.id,
            email="tony@stark.com",
            hashed_password=get_password_hash("Jarvis2026!"),
            role=UserRole.OWNER,
            is_active=True,
        )
        session.add(user_2)
        await session.flush()

        raw_key_2, prefix_2, hash_2 = generate_api_key()
        api_key_2 = ApiKey(
            tenant_id=tenant_2.id,
            user_id=user_2.id,
            name="JARVIS Defense Grid",
            prefix=prefix_2,
            sha256_hash=hash_2,
            scope=ApiKeyScope.ADMIN,
            is_active=True,
        )
        session.add(api_key_2)

        proj_3 = Project(tenant_id=tenant_2.id, name="Arc Reactor Monitoring", description="High-frequency telemetry pipeline")
        session.add(proj_3)

        await session.commit()

        print("\n✨ Database seeded successfully!")
        print("=" * 60)
        print("Tenant 1: Acme Corp (Tier: FREE)")
        print("  - Email:    admin@acme.com")
        print("  - Password: Admin123!")
        print(f"  - API Key:  {raw_key_1}")
        print("-" * 60)
        print("Tenant 2: Stark Industries (Tier: PRO)")
        print("  - Email:    tony@stark.com")
        print("  - Password: Jarvis2026!")
        print(f"  - API Key:  {raw_key_2}")
        print("=" * 60)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
