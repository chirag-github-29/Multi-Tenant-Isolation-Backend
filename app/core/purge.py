"""Background purge job: permanently hard-delete soft-deleted items after a retention window.

Design notes
------------
* Tasks are purged *before* projects so the per-task row count is accurate.
  Deleting a project would cascade-delete its child tasks in the DB, which
  would make the task counter undercount.
* The loop sleeps for the full interval *before* its first run so the app has
  time to fully initialise (DB pool warm-up, Redis handshake, etc.) before
  hitting the database.
* Any unexpected exception is logged and swallowed so a transient DB hiccup
  does not kill the loop permanently.
* CancelledError is re-raised so asyncio.Task cancellation during shutdown
  propagates correctly.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.resource import Project, Task

logger = logging.getLogger("nomad.purge")


async def purge_expired_soft_deletes() -> tuple[int, int]:
    """Hard-delete Projects and Tasks whose ``deleted_at`` is older than
    ``settings.PURGE_AFTER_DAYS`` days.

    Returns
    -------
    (tasks_deleted, projects_deleted)
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.PURGE_AFTER_DAYS)

    async with AsyncSessionLocal() as db:
        # 1. Individually soft-deleted tasks (project may still be active).
        task_result = await db.execute(
            delete(Task)
            .where(Task.is_deleted.is_(True))
            .where(Task.deleted_at.isnot(None))
            .where(Task.deleted_at < cutoff)
        )

        # 2. Soft-deleted projects; the DB CASCADE drops their remaining tasks.
        project_result = await db.execute(
            delete(Project)
            .where(Project.is_deleted.is_(True))
            .where(Project.deleted_at.isnot(None))
            .where(Project.deleted_at < cutoff)
        )

        await db.commit()

    tasks_deleted = task_result.rowcount
    projects_deleted = project_result.rowcount

    if tasks_deleted or projects_deleted:
        logger.info(
            "Purge completed — tasks: %d, projects: %d (cutoff: %s)",
            tasks_deleted,
            projects_deleted,
            cutoff.strftime("%Y-%m-%d %H:%M UTC"),
        )
    else:
        logger.debug("Purge ran — nothing to delete.")

    return tasks_deleted, projects_deleted


async def run_purge_loop() -> None:
    """Infinite background loop: sleep, then purge, repeat.

    The initial sleep means the first purge runs one full interval after
    startup, not immediately.
    """
    logger.info(
        "Purge loop started — interval: %dh, retention: %d days.",
        settings.PURGE_INTERVAL_HOURS,
        settings.PURGE_AFTER_DAYS,
    )
    while True:
        await asyncio.sleep(settings.PURGE_INTERVAL_HOURS * 3600)
        try:
            await purge_expired_soft_deletes()
        except asyncio.CancelledError:
            logger.info("Purge loop cancelled — shutting down cleanly.")
            raise
        except Exception:
            logger.exception("Purge job raised an unexpected error — will retry next interval.")
