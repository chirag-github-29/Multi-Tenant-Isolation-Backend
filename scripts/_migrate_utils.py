"""
Shared helpers for idempotent, additive column migrations.

Each migration script defines TABLE and COLUMNS, then calls run_add_columns().
Safe to run multiple times: skips columns that already exist, and exits
cleanly if the target table doesn't exist yet (created on app startup).
Works on both SQLite and MySQL.
"""
from sqlalchemy import text
from sqlalchemy.sql.elements import quoted_name


async def check_table_exists(conn, table: str, is_sqlite: bool) -> bool:
    if is_sqlite:
        result = await conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
            {"t": table},
        )
        return result.scalar_one_or_none() is not None
    else:
        result = await conn.execute(
            text(
                "SELECT TABLE_NAME FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
            ),
            {"t": table},
        )
        return result.scalar_one_or_none() is not None


async def get_existing_columns(conn, table: str, is_sqlite: bool) -> set:
    if is_sqlite:
        result = await conn.execute(text(f"PRAGMA table_info({quoted_name(table, quote=True)})"))
        rows = result.fetchall()
        return {row[1] for row in rows}  # row[1] is the column name
    else:
        result = await conn.execute(
            text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
            ),
            {"t": table},
        )
        rows = result.fetchall()
        return {row[0] for row in rows}


async def run_add_columns(engine, table: str, columns: list) -> None:
    """columns: list of (name, sqlite_type, mysql_type) tuples."""
    is_sqlite = "sqlite" in str(engine.url)
    print(f"Database dialect: {'SQLite' if is_sqlite else 'MySQL/MariaDB'}")

    async with engine.begin() as conn:
        if not await check_table_exists(conn, table, is_sqlite):
            print(f"Table '{table}' does not exist. Skipping migration (tables created on app startup).")
            return

        existing = await get_existing_columns(conn, table, is_sqlite)
        print(f"Existing columns in '{table}': {sorted(existing)}")

        for col_name, sqlite_def, mysql_def in columns:
            if col_name in existing:
                print(f"  SKIP  {col_name} (already present)")
                continue
            col_def = sqlite_def if is_sqlite else mysql_def
            sql = f"ALTER TABLE {quoted_name(table, quote=True)} ADD COLUMN {quoted_name(col_name, quote=True)} {col_def}"
            await conn.execute(text(sql))
            print(f"  ADDED {col_name} {col_def}")

    print("Migration complete.")
