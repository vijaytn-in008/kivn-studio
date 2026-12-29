"""Sequential task coordinator with idempotency, retry, pause/resume & APScheduler."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from app import db as app_db
from app.models import AgentLog, AgentTask

logger = logging.getLogger("creatoros.coordinator")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Coordinator:
    """Strictly sequential (concurrency=1) job coordinator backed by SQLite."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scheduler = BackgroundScheduler(timezone="UTC")
        self._started = False
        self._handlers: dict[str, Callable[[AgentTask], dict[str, Any]]] = {}

    def register_handler(self, task_type: str, handler: Callable[[AgentTask], dict[str, Any]]) -> None:
        self._handlers[task_type] = handler

    def start(self) -> None:
        if self._started:
            return
        self.recover_interrupted_tasks()
        if not self._scheduler.running:
            self._scheduler.start()
        self._started = True
        logger.info("Coordinator started (sequential mode, max_workers=1).")

    def stop(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._started = False

    def recover_interrupted_tasks(self) -> int:
        """Mark any tasks left RUNNING during a crash/restart as INTERRUPTED."""
        db: Session = app_db.SessionLocal()
        try:
            stuck = db.query(AgentTask).filter(AgentTask.status == "RUNNING").all()
            for task in stuck:
                task.status = "INTERRUPTED"
                task.error_message = "Interrupted by CreatorOS restart. Ready to resume or retry."
                db.add(
                    AgentLog(
                        task_id=task.id,
                        project_id=task.project_id,
                        level="WARNING",
                        adapter=task.adapter,
                        message=f"Task #{task.id} ({task.task_type}) marked INTERRUPTED after restart.",
                    )
                )
            if stuck:
                db.commit()
            return len(stuck)
        finally:
            db.close()

    def enqueue_task(
        self,
        db: Session,
        *,
        project_id: int | None,
        agent_role: str,
        adapter: str,
        task_type: str,
        idempotency_key: str,
        payload: dict[str, Any] | None = None,
        max_retries: int = 2,
    ) -> tuple[AgentTask, bool]:
        """Create a task if no duplicate with the same idempotency_key exists.

        Returns (task, created).
        """
        existing = (
            db.query(AgentTask)
            .filter(AgentTask.idempotency_key == idempotency_key)
            .first()
        )
        if existing:
            return existing, False

        task = AgentTask(
            project_id=project_id,
            agent_role=agent_role,
            adapter=adapter,
            task_type=task_type,
            idempotency_key=idempotency_key,
            status="QUEUED",
            max_retries=max_retries,
            payload=payload or {},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        db.add(
            AgentLog(
                task_id=task.id,
                project_id=project_id,
                level="INFO",
                adapter=adapter,
                message=f"Queued task #{task.id}: {task_type} ({agent_role}).",
            )
        )
        db.commit()
        return task, True

    def retry_task(self, db: Session, task_id: int) -> AgentTask:
        task = db.query(AgentTask).filter(AgentTask.id == task_id).first()
        if not task:
            raise ValueError(f"Task #{task_id} not found.")
        if task.status not in {"FAILED", "INTERRUPTED", "PAUSED_FOR_HUMAN", "CANCELLED"}:
            raise ValueError(f"Task #{task_id} in status {task.status} cannot be retried.")
        if task.status == "FAILED" and task.retry_count >= task.max_retries:
            raise ValueError(
                f"Task #{task_id} reached max retries ({task.max_retries}). "
                "Inspect logs or increase max_retries before retrying."
            )
        if task.status == "FAILED":
            task.retry_count += 1
        task.status = "QUEUED"
        task.pause_reason = None
        task.error_message = None
        db.add(
            AgentLog(
                task_id=task.id,
                project_id=task.project_id,
                level="INFO",
                adapter=task.adapter,
                message=f"Task #{task.id} queued for retry/resume (attempt {task.retry_count + 1}).",
            )
        )
        db.commit()
        db.refresh(task)
        return task

    def pause_task(
        self,
        db: Session,
        task_id: int,
        reason: str,
        message: str,
        screenshot_path: str | None = None,
    ) -> AgentTask:
        task = db.query(AgentTask).filter(AgentTask.id == task_id).first()
        if not task:
            raise ValueError(f"Task #{task_id} not found.")
        task.status = "PAUSED_FOR_HUMAN"
        task.pause_reason = reason
        task.error_message = message
        if screenshot_path:
            task.screenshot_path = screenshot_path
        db.add(
            AgentLog(
                task_id=task.id,
                project_id=task.project_id,
                level="WARNING",
                adapter=task.adapter,
                message=f"Task #{task.id} paused for human ({reason}): {message}",
                screenshot_path=screenshot_path,
            )
        )
        db.commit()
        db.refresh(task)
        return task

    def execute_next_queued(self, preferred_account_key: str | None = None) -> AgentTask | None:
        """Run at most one queued task holding the sequential lock.

        RAM-aware guardrail: if host RAM is at/above critical threshold, holds tasks
        in QUEUED state instead of launching heavy browser/FFmpeg work.
        Account batching: prefers tasks matching `preferred_account_key` first to
        minimize Chromium profile switching on 8 GB RAM laptops.
        """
        from app.resources import can_start_heavy_job

        if not self._lock.acquire(blocking=False):
            return None
        try:
            ok, ram_msg = can_start_heavy_job()
            if not ok:
                logger.warning("RAM-aware scheduler deferred queued task: %s", ram_msg)
                return None

            db = app_db.SessionLocal()
            try:
                queued = (
                    db.query(AgentTask)
                    .filter(AgentTask.status == "QUEUED")
                    .order_by(AgentTask.created_at.asc())
                    .all()
                )
                if not queued:
                    return None
                task = None
                if preferred_account_key:
                    for q in queued:
                        if (q.payload or {}).get("account_key") == preferred_account_key:
                            task = q
                            break
                if task is None:
                    task = queued[0]
                handler = self._handlers.get(task.task_type)
                if not handler:
                    task.status = "PAUSED_FOR_HUMAN"
                    task.pause_reason = "ADAPTER_NOT_IMPLEMENTED"
                    task.error_message = (
                        f"Task type '{task.task_type}' is registered for a later milestone. "
                        "Use manual handoff or wait for adapter rollout."
                    )
                    db.commit()
                    return task
                task.status = "RUNNING"
                task.started_at = _utcnow()
                db.commit()
                db.refresh(task)
            finally:
                db.close()

            try:
                result = handler(task)
                db = app_db.SessionLocal()
                try:
                    t = db.query(AgentTask).filter(AgentTask.id == task.id).first()
                    if t:
                        t.status = result.get("status", "SUCCEEDED")
                        t.result = result
                        t.pause_reason = result.get("pause_reason")
                        t.screenshot_path = result.get("screenshot_path") or t.screenshot_path
                        t.external_url = result.get("external_url") or t.external_url
                        t.finished_at = _utcnow() if t.status == "SUCCEEDED" else None
                        db.add(
                            AgentLog(
                                task_id=t.id,
                                project_id=t.project_id,
                                level="INFO" if t.status == "SUCCEEDED" else "WARNING",
                                adapter=t.adapter,
                                message=result.get("message", f"Task #{t.id} ended with {t.status}."),
                                screenshot_path=t.screenshot_path,
                            )
                        )
                        db.commit()
                        db.refresh(t)
                        return t
                finally:
                    db.close()
            except Exception as exc:  # noqa: BLE001
                db = app_db.SessionLocal()
                try:
                    t = db.query(AgentTask).filter(AgentTask.id == task.id).first()
                    if t:
                        t.status = "FAILED"
                        t.error_message = str(exc)
                        t.finished_at = _utcnow()
                        db.add(
                            AgentLog(
                                task_id=t.id,
                                project_id=t.project_id,
                                level="ERROR",
                                adapter=t.adapter,
                                message=f"Task #{t.id} failed: {exc}",
                            )
                        )
                        db.commit()
                        db.refresh(t)
                        return t
                finally:
                    db.close()
        finally:
            self._lock.release()
        return None


coordinator = Coordinator()
