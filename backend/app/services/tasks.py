"""Task lifecycle: QUEUED -> RUNNING -> SUCCEEDED | WAITING | FAILED.

Local dev runs tasks inline (asyncio) — no Redis/Celery required at 0 so'm.
Production can swap ``run_task`` for a Celery dispatch without API changes.
Retry: up to max_retries with backoff; quota exhaustion -> WAITING.
"""
import asyncio
import logging
from datetime import datetime, UTC
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_maker
from app.models.service import Task, TaskStatus, UserServiceUsage
from app.models.user import User
from app.services.ai.base import QuotaExceeded
from app.services import referral as referral_service

logger = logging.getLogger("ziyo.tasks")


async def create_task(db: AsyncSession, user_id: UUID, service_id: UUID, input_data: dict) -> Task:
    task = Task(user_id=user_id, service_id=service_id, status=TaskStatus.QUEUED, input_data=input_data)
    db.add(task)
    await db.flush()
    return task


async def run_task(task_id: UUID, runner) -> None:
    """Execute ``runner(db, task) -> output_data`` with status transitions.

    ``runner`` must be idempotent-ish: on retry it may run again.
    Credits are deducted by the caller inside runner only on success path
    preparation; here we finalize usage + referral first-use reward.
    """
    async with async_session_maker() as db:
        task = (await db.execute(select(Task).where(Task.id == task_id))).scalar_one_or_none()
        if task is None:
            return
        # Already finished (e.g. duplicate retry scheduled) — do not re-run.
        if task.status == TaskStatus.SUCCEEDED:
            return
        task.status = TaskStatus.RUNNING
        task.started_at = datetime.now(UTC)
        await db.commit()

        try:
            output = await runner(db, task)
            task.output_data = output
            task.status = TaskStatus.SUCCEEDED
            task.completed_at = datetime.now(UTC)
            task.error_message = None

            usage = (await db.execute(
                select(UserServiceUsage).where(UserServiceUsage.task_id == task.id)
            )).scalar_one_or_none()
            if usage is not None:
                usage.status = TaskStatus.SUCCEEDED
                usage.output_data = output
                usage.completed_at = datetime.now(UTC)

            # Referral: reward only after first successful service use.
            user = (await db.execute(
                select(User).where(User.id == task.user_id)
            )).scalar_one_or_none()
            if user is not None:
                await referral_service.grant_first_use_rewards(
                    db, user, service_usage_id=usage.id if usage else None
                )
            await db.commit()
        except QuotaExceeded as e:
            task.status = TaskStatus.WAITING
            task.error_message = str(e)
            task.retry_count += 1
            await db.commit()
            logger.warning("Task %s WAITING (quota): %s", task_id, e)
            # Schedule a retry after backoff (local inline scheduler).
            asyncio.create_task(_retry_later(task_id, runner, delay=60))
        except Exception as e:  # noqa: BLE001 - recorded, not swallowed silently
            logger.exception("Task %s failed", task_id)
            task.error_message = str(e)[:2000]
            if task.retry_count < task.max_retries:
                task.retry_count += 1
                task.status = TaskStatus.QUEUED
                await db.commit()
                asyncio.create_task(_retry_later(task_id, runner, delay=5 * task.retry_count))
            else:
                task.status = TaskStatus.FAILED
                task.completed_at = datetime.now(UTC)
                usage = (await db.execute(
                    select(UserServiceUsage).where(UserServiceUsage.task_id == task.id)
                )).scalar_one_or_none()
                if usage is not None:
                    usage.status = TaskStatus.FAILED
                    usage.error_message = str(e)[:2000]
                    # Permanently failed task: refund charged credits.
                    if usage.credits_used:
                        failed_user = (await db.execute(
                            select(User).where(User.id == task.user_id)
                        )).scalar_one_or_none()
                        if failed_user is not None:
                            failed_user.credits += usage.credits_used
                await db.commit()


async def _retry_later(task_id: UUID, runner, delay: int) -> None:
    await asyncio.sleep(delay)
    await run_task(task_id, runner)
