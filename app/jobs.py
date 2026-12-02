"""任务队列与历史存储。

小团队场景不需要 Redis/Celery：进程内线程池 + SQLite 足够，重启后历史仍在。
所有结果文本直接落库，下载接口按需产出 .md / .json。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .engine import OcrEngine, OcrResult


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class Job:
    id: str
    created_at: str
    filename: str
    task: str
    status: str = "queued"          # queued | running | done | error
    progress: str = ""
    kind: str = "markdown"
    content: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    pages: int = 1
    chars: int = 0
    elapsed_ms: int = 0
    usage: dict = field(default_factory=dict)


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    filename TEXT NOT NULL,
    task TEXT NOT NULL,
    status TEXT NOT NULL,
    progress TEXT DEFAULT '',
    kind TEXT DEFAULT 'markdown',
    content TEXT DEFAULT '',
    error TEXT DEFAULT '',
    warnings TEXT DEFAULT '[]',
    pages INTEGER DEFAULT 1,
    chars INTEGER DEFAULT 0,
    elapsed_ms INTEGER DEFAULT 0,
    usage TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
"""


class JobStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # ---- 基础写操作 ----
    def create(self, job: Job) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs (id, created_at, filename, task, status, progress, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job.id, job.created_at, job.filename, job.task, job.status, job.progress, job.kind),
            )
            self._conn.commit()

    def update(self, job_id: str, **fields) -> None:
        if not fields:
            return
        payload = dict(fields)
        for key in ("warnings", "usage"):
            if key in payload and not isinstance(payload[key], str):
                payload[key] = json.dumps(payload[key], ensure_ascii=False)
        columns = ", ".join(f"{name} = ?" for name in payload)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {columns} WHERE id = ?",
                               (*payload.values(), job_id))
            self._conn.commit()

    def delete(self, job_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs")
            self._conn.commit()
            return cur.rowcount

    def trim(self, keep: int) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM jobs WHERE id NOT IN "
                "(SELECT id FROM jobs ORDER BY created_at DESC LIMIT ?)", (keep,)
            )
            self._conn.commit()

    def reset_running(self) -> None:
        """容器重启时，把上次未完成的任务标记为中断，避免历史里一直转圈。"""
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status = 'error', error = '服务重启，任务中断' "
                "WHERE status IN ('queued', 'running')"
            )
            self._conn.commit()

    # ---- 读操作 ----
    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list(self, limit: int = 30) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row_to_job(row) for row in rows]


def _row_to_job(row: sqlite3.Row) -> Job:
    data = dict(row)
    data["warnings"] = json.loads(data.get("warnings") or "[]")
    data["usage"] = json.loads(data.get("usage") or "{}")
    return Job(**data)


class JobRunner:
    def __init__(self, engine: OcrEngine, store: JobStore) -> None:
        self.engine = engine
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=config.JOB_WORKERS,
                                        thread_name_prefix="ocr-job")
        self._pending = 0
        self._lock = threading.Lock()

    @property
    def pending(self) -> int:
        with self._lock:
            return self._pending

    def submit(self, *, filename: str, raw: bytes, task: str = "document",
               fields: list[str] | None = None, question: str = "",
               max_tokens: int | None = None, dpi: int | None = None,
               max_pages: int | None = None) -> str:
        job = Job(id=uuid.uuid4().hex[:12], created_at=_now(), filename=filename, task=task)
        self.store.create(job)
        with self._lock:
            self._pending += 1
        self._pool.submit(self._run, job.id, raw, task, fields, question, max_tokens, dpi, max_pages)
        return job.id

    def _run(self, job_id: str, raw: bytes, task: str, fields: list[str] | None,
             question: str, max_tokens: int | None, dpi: int | None, max_pages: int | None) -> None:
        started = time.monotonic()
        try:
            self.store.update(job_id, status="running", progress="准备中")
            result: OcrResult = self.engine.run(
                raw,
                task=task,
                fields=fields,
                question=question,
                max_tokens=max_tokens,
                dpi=dpi,
                max_pages=max_pages,
                on_progress=lambda done, total: self.store.update(
                    job_id, progress=f"{done}/{total} 页"
                ),
            )
            self.store.update(
                job_id,
                status="done",
                progress=f"{result.pages}/{result.pages} 页" if result.pages else "",
                kind=result.kind,
                content=result.content,
                warnings=result.warnings,
                pages=result.pages,
                chars=len(result.content),
                elapsed_ms=result.elapsed_ms,
                usage=result.usage,
            )
        except Exception as exc:  # noqa: BLE001
            self.store.update(
                job_id,
                status="error",
                error=str(exc),
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        finally:
            with self._lock:
                self._pending -= 1
            self.store.trim(config.KEEP_JOBS)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=False)


def job_to_dict(job: Job, *, include_content: bool = True) -> dict:
    payload = asdict(job)
    if not include_content:
        payload.pop("content", None)
    return payload
