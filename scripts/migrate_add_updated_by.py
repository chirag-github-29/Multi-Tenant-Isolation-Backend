"""
Idempotent migration: add updated_by_user_id, updated_by_actor_type, and
updated_by_actor_id to the projects table.

Works on both SQLite and MySQL. Safe to run multiple times -- skips columns
that already exist, and exits cleanly (0) if the projects table doesn't exist yet.

Usage:
    python scripts/migrate_add_updated_by.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import text
from app.database import engine


# Columns to add: (column_name, column_definition_sqlite, column_definition_mysql)
COLUMNS = [
    ("updated_by_user_id",    "VARCHAR(36)",  "VARCHAR(36)"),
    ("updated_by_actor_type", "VARCHAR(20)",  "VARCHAR(20)"),
    ("updated_by_actor_id",   "VARCHAR(64)",  "VARCHAR(64)"),
]


async def check_table_exists(conn, is_sqlite: bool) -> bool:
    """Return True if the projects table exists in the target database."""
    if is_sqlite:
        result = await conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='projects'")
        )
        return result.scalar_one_or_none() is not None
    else:
        result = await conn.execute(
            text(
                "SELECT TABLE_NAME FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'projects'"
            )
        )
        return result.scalar_one_or_none() is not None


async def get_existing_columns(conn, is_sqlite: bool) -> set:
    """Return the set of column names already present in the projects table."""
    if is_sqlite:
        result = await conn.execute(text("PRAGMA table_info(projects)"))
        rows = result.fetchall()
        return {row[1] for row in rows}   # row[1] is the column name
    else:
        # MySQL / MariaDB
        result = await conn.execute(
            text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'projects'"
            )
        )
        rows = result.fetchall()
        return {row[0] for row in rows}


async def migrate(target_engine=None):
    eng = target_engine or engine
    is_sqlite = "sqlite" in str(eng.url)
    print(f"Database dialect: {'SQLite' if is_sqlite else 'MySQL/MariaDB'}")

    async with eng.begin() as conn:
        table_exists = await check_table_exists(conn, is_sqlite)
        if not table_exists:
            print("Table 'projects' does not exist. Skipping migration (tables created on app startup).")
            return

        existing = await get_existing_columns(conn, is_sqlite)
        print(f"Existing columns in 'projects': {sorted(existing)}")

        for col_name, sqlite_def, mysql_def in COLUMNS:
            if col_name in existing:
                print(f"  SKIP  {col_name} (already present)")
                continue

            col_def = sqlite_def if is_sqlite else mysql_def
            sql = f"ALTER TABLE projects ADD COLUMN {col_name} {col_def}"
            await conn.execute(text(sql))
            print(f"  ADDED {col_name} {col_def}")

    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(migrate())
