"""
Idempotent migration: replace the old per-tenant uq_tenant_email constraint
on users(tenant_id, email) with a single GLOBAL unique index on users(email).

Why: /auth/login looks a user up by email alone with no tenant filter, so it
is only correct if no two users (in any tenant) can share an email address.
The original per-tenant constraint didn't actually enforce that.

Works on both SQLite and MySQL. Safe to run multiple times. Exits cleanly if
the users table doesn't exist yet. If duplicate emails already exist across
tenants (which the old constraint allowed), this migration stops and prints
the offending emails rather than silently deleting/renaming accounts --
resolve those manually first.

Usage:
    python scripts/migrate_fix_user_email_uniqueness.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import text
from sqlalchemy.sql.elements import quoted_name
from app.database import engine

OLD_CONSTRAINT_NAME = "uq_tenant_email"
NEW_INDEX_NAME = "uq_users_email"


async def check_table_exists(conn, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
        )
        return result.scalar_one_or_none() is not None
    result = await conn.execute(
        text(
            "SELECT TABLE_NAME FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'"
        )
    )
    return result.scalar_one_or_none() is not None


async def find_duplicate_emails(conn) -> list:
    result = await conn.execute(
        text("SELECT email, COUNT(*) c FROM users GROUP BY email HAVING c > 1")
    )
    return [row[0] for row in result.fetchall()]


async def new_index_exists(conn, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(text("PRAGMA index_list(users)"))
        return any(row[1] == NEW_INDEX_NAME for row in result.fetchall())
    result = await conn.execute(
        text(
            "SELECT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' "
            "AND INDEX_NAME = :name"
        ),
        {"name": NEW_INDEX_NAME},
    )
    return result.scalar_one_or_none() is not None


async def old_constraint_exists(conn, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(text("PRAGMA index_list(users)"))
        return any(row[1] == OLD_CONSTRAINT_NAME for row in result.fetchall())
    result = await conn.execute(
        text(
            "SELECT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' "
            "AND INDEX_NAME = :name"
        ),
        {"name": OLD_CONSTRAINT_NAME},
    )
    return result.scalar_one_or_none() is not None


async def migrate(target_engine=None):
    eng = target_engine or engine
    is_sqlite = "sqlite" in str(eng.url)
    print(f"Database dialect: {'SQLite' if is_sqlite else 'MySQL/MariaDB'}")

    async with eng.begin() as conn:
        if not await check_table_exists(conn, is_sqlite):
            print("Table 'users' does not exist. Skipping (created on app startup).")
            return

        if await new_index_exists(conn, is_sqlite):
            print(f"  SKIP  {NEW_INDEX_NAME} (already present)")
            return

        dupes = await find_duplicate_emails(conn)
        if dupes:
            print("REFUSING TO MIGRATE: duplicate emails exist across tenants:")
            for email in dupes:
                print(f"    {email}")
            print("Resolve these manually (merge or rename accounts), then re-run.")
            return

        if await old_constraint_exists(conn, is_sqlite):
            if is_sqlite:
                await conn.execute(text(f"DROP INDEX {quoted_name(OLD_CONSTRAINT_NAME, quote=True)}"))
            else:
                await conn.execute(text(f"ALTER TABLE {quoted_name("users", quote=True)} DROP INDEX {quoted_name(OLD_CONSTRAINT_NAME, quote=True)}"))
            print(f"  DROPPED old {OLD_CONSTRAINT_NAME}")

        if is_sqlite:
            await conn.execute(
                text(f"CREATE UNIQUE INDEX {NEW_INDEX_NAME} ON users (email)")
            )
        else:
            await conn.execute(
                text(f"ALTER TABLE users ADD CONSTRAINT {NEW_INDEX_NAME} UNIQUE (email)")
            )
        print(f"  ADDED {NEW_INDEX_NAME}")

    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(migrate())
