"""
Idempotent migration: add priority, assignee_user_id, due_date,
created_by_user_id, updated_by_user_id, updated_by_actor_type, and
updated_by_actor_id to the tasks table.

Works on both SQLite and MySQL. Safe to run multiple times.

Usage:
    python scripts/migrate_add_task_fields.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import engine
from scripts._migrate_utils import run_add_columns

COLUMNS = [
    ("priority", "VARCHAR(20) DEFAULT 'medium'", "VARCHAR(20) DEFAULT 'medium'"),
    ("assignee_user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("due_date", "DATETIME", "DATETIME"),
    ("created_by_user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("updated_by_user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("updated_by_actor_type", "VARCHAR(20)", "VARCHAR(20)"),
    ("updated_by_actor_id", "VARCHAR(64)", "VARCHAR(64)"),
]


async def migrate(target_engine=None):
    await run_add_columns(target_engine or engine, "tasks", COLUMNS)


if __name__ == "__main__":
    asyncio.run(migrate())
