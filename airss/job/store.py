"""异步任务的持久化。

任务状态存库而不是存内存：容器重启后前端仍能查到"这个任务已经没了"，
而不是对着一个永远不动的进度条。进程内只保留正在跑的协程句柄。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from airss.store.clock import from_iso, to_iso
from airss.store.db import Database

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

TERMINAL = frozenset({STATUS_DONE, STATUS_FAILED, STATUS_CANCELLED})


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    user_id: int
    status: str
    progress: int
    total: int
    payload: dict[str, object]
    result: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime

    @property
    def finished(self) -> bool:
        return self.status in TERMINAL


def _row_to_job(row) -> Job:  # noqa: ANN001
    def _load(raw: object) -> dict[str, object]:
        if not raw:
            return {}
        try:
            loaded = json.loads(str(raw))
        except (TypeError, ValueError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    return Job(
        id=int(row["id"]),
        kind=str(row["kind"]),
        user_id=int(row["user_id"]),
        status=str(row["status"]),
        progress=int(row["progress"]),
        total=int(row["total"]),
        payload=_load(row["payload"]),
        result=str(row["result"]) if row["result"] is not None else None,
        error=str(row["error"]) if row["error"] is not None else None,
        created_at=from_iso(str(row["created_at"])),
        updated_at=from_iso(str(row["updated_at"])),
    )


async def create(
    db: Database,
    *,
    kind: str,
    user_id: int,
    now: datetime,
    total: int = 0,
    payload: dict[str, object] | None = None,
) -> Job:
    stamp = to_iso(now)
    row = await db.fetch_one(
        """
        INSERT INTO ai_jobs (kind, user_id, status, progress, total, payload, created_at, updated_at)
        VALUES (?, ?, 'pending', 0, ?, ?, ?, ?)
        RETURNING id
        """,
        (kind, user_id, total, json.dumps(payload or {}, ensure_ascii=False), stamp, stamp),
    )
    assert row is not None
    job = await get(db, int(row["id"]), user_id=user_id)
    assert job is not None
    return job


async def get(db: Database, job_id: int, *, user_id: int) -> Job | None:
    """按用户查：别人的任务连存在性都不该暴露。"""
    row = await db.fetch_one(
        "SELECT * FROM ai_jobs WHERE id = ? AND user_id = ?", (job_id, user_id)
    )
    return _row_to_job(row) if row is not None else None


async def update(
    db: Database,
    job_id: int,
    *,
    now: datetime,
    status: str | None = None,
    progress: int | None = None,
    total: int | None = None,
    result: str | None = None,
    error: str | None = None,
) -> None:
    assignments: list[str] = ["updated_at = ?"]
    params: list[object] = [to_iso(now)]
    if status is not None:
        assignments.append("status = ?")
        params.append(status)
    if progress is not None:
        assignments.append("progress = ?")
        params.append(progress)
    if total is not None:
        assignments.append("total = ?")
        params.append(total)
    if result is not None:
        assignments.append("result = ?")
        params.append(result)
    if error is not None:
        assignments.append("error = ?")
        params.append(error)
    params.append(job_id)
    await db.execute(
        f"UPDATE ai_jobs SET {', '.join(assignments)} WHERE id = ?", tuple(params)
    )


async def list_recent(db: Database, *, user_id: int, limit: int = 20) -> list[Job]:
    rows = await db.fetch_all(
        "SELECT * FROM ai_jobs WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    )
    return [_row_to_job(row) for row in rows]


async def mark_interrupted(db: Database, *, now: datetime) -> int:
    """启动时把上一个进程留下的 running 任务标记为失败。

    单进程部署下不可能有别的进程在跑，残留的 running 只会让前端
    永远等一个不存在的进度。
    """
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM ai_jobs WHERE status IN ('pending','running')"
    )
    count = int(row["n"]) if row else 0
    if count:
        await db.execute(
            "UPDATE ai_jobs SET status = 'failed', error = ?, updated_at = ?"
            " WHERE status IN ('pending','running')",
            ("服务重启，任务已中断", to_iso(now)),
        )
    return count


__all__ = [
    "STATUS_CANCELLED",
    "STATUS_DONE",
    "STATUS_FAILED",
    "STATUS_PENDING",
    "STATUS_RUNNING",
    "Job",
    "create",
    "get",
    "list_recent",
    "mark_interrupted",
    "update",
]
