"""
Idempotent migration: add a UNIQUE constraint on
project_members(project_id, user_id) to prevent duplicate membership rows.

Works on both SQLite and MySQL. Safe to run multiple times -- skips if the
constraint/index already exists, and exits cleanly (0) if the table doesn't
exist yet.

Before applying the constraint, de-duplicates any existing duplicate
(project_id, user_id) rows (keeping the lowest id) so the ALTER doesn't fail
against data that predates this constraint.

Usage:
    python scripts/migrate_add_project_member_unique.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import text
from app.database import engine

CONSTRAINT_NAME = "uq_project_member"


async def check_table_exists(conn, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='project_members'")
        )
        return result.scalar_one_or_none() is not None
    result = await conn.execute(
        text(
            "SELECT TABLE_NAME FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'project_members'"
        )
    )
    return result.scalar_one_or_none() is not None


async def constraint_exists(conn, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(text("PRAGMA index_list(project_members)"))
        return any(row[1] == CONSTRAINT_NAME for row in result.fetchall())
    result = await conn.execute(
        text(
            "SELECT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'project_members' "
            "AND INDEX_NAME = :name"
        ),
        {"name": CONSTRAINT_NAME},
    )
    return result.scalar_one_or_none() is not None


async def dedupe_existing_rows(conn, is_sqlite: bool) -> None:
    """Keep only the lowest-id row for each (project_id, user_id) pair."""
    if is_sqlite:
        await conn.execute(
            text(
                "DELETE FROM project_members WHERE id NOT IN ("
                "  SELECT MIN(id) FROM project_members GROUP BY project_id, user_id"
                ")"
            )
        )
    else:
        await conn.execute(
            text(
                "DELETE pm1 FROM project_members pm1 "
                "INNER JOIN project_members pm2 "
                "ON pm1.project_id = pm2.project_id "
                "AND pm1.user_id = pm2.user_id "
                "AND pm1.id > pm2.id"
            )
        )


async def migrate(target_engine=None):
    eng = target_engine or engine
    is_sqlite = "sqlite" in str(eng.url)
    print(f"Database dialect: {'SQLite' if is_sqlite else 'MySQL/MariaDB'}")

    async with eng.begin() as conn:
        if not await check_table_exists(conn, is_sqlite):
            print("Table 'project_members' does not exist. Skipping (created on app startup).")
            return

        if await constraint_exists(conn, is_sqlite):
            print(f"  SKIP  {CONSTRAINT_NAME} (already present)")
            return

        print("De-duplicating existing (project_id, user_id) rows, if any...")
        await dedupe_existing_rows(conn, is_sqlite)

        if is_sqlite:
            # SQLite has no ALTER TABLE ADD CONSTRAINT; a unique index is equivalent.
            await conn.execute(
                text(
                    f"CREATE UNIQUE INDEX {CONSTRAINT_NAME} "
                    "ON project_members (project_id, user_id)"
                )
            )
        else:
            await conn.execute(
                text(
                    f"ALTER TABLE project_members "
                    f"ADD CONSTRAINT {CONSTRAINT_NAME} UNIQUE (project_id, user_id)"
                )
            )
        print(f"  ADDED {CONSTRAINT_NAME}")

    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(migrate())
