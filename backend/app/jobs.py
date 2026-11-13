"""
BookReview API — app/jobs.py
───────────────────────────────
Lightweight in-memory job store for long-running work (embedding, RAG
queries) that can't fit inside a single request/response cycle.

This is intentionally simple — a dict guarded by a lock, not Celery/Redis.
That's a fine trade-off for a single-process deployment; if you need
multi-worker or multi-process scaling, swap this module for a real queue
(Celery + Redis, arq, etc.) without touching the routers that use it, since
they only depend on create_job/get_job/update_job's shape.

The frontend polls GET /jobs/{job_id} to render progress — see the React
`useJobPolling` hook.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Job:
    id: str
    status: str = "pending"       # pending | running | done | error
    progress: dict = field(default_factory=dict)  # e.g. {"done": 3, "total": 10, "label": "..."}
    result: Any = None
    error: str | None = None
    created_at: float = field(default_factory=time.monotonic)


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def create_job() -> Job:
    job = Job(id=str(uuid.uuid4()))
    with _lock:
        _jobs[job.id] = job
    return job


def get_job(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def update_progress(job_id: str, **progress) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job:
            job.status = "running"
            # Merges into the existing dict rather than replacing it
            # outright — lets a key set once early (e.g. Add Book's
            # docx_paragraph_stats, attached right after upload before
            # the embed job even starts) survive later calls that update
            # a different set of keys (e.g. the embed loop's
            # current_file/chunk_done/chunk_total), instead of getting
            # silently wiped by the next update. Safe for every existing
            # caller too — each one already passes its own complete,
            # consistent key set on every call, so merging changes
            # nothing about their own behavior.
            job.progress = {**job.progress, **progress}


def finish_job(job_id: str, result: Any) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job:
            job.status = "done"
            job.result = result


def fail_job(job_id: str, error: str) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job:
            job.status = "error"
            job.error = error


def run_in_background(job_id: str, fn: Callable[..., Any], *args, **kwargs) -> None:
    """Run *fn* on a plain thread, updating the job on completion/failure."""
    def _runner():
        try:
            result = fn(*args, **kwargs)
            finish_job(job_id, result)
        except Exception as ex:  # noqa: BLE001 — surface any failure to the client
            fail_job(job_id, str(ex))

    threading.Thread(target=_runner, daemon=True).start()


def cleanup_old_jobs(max_age_seconds: float = 3600) -> None:
    """Optional periodic sweep — call from a startup scheduler if desired."""
    now = time.monotonic()
    with _lock:
        stale = [jid for jid, j in _jobs.items() if now - j.created_at > max_age_seconds]
        for jid in stale:
            del _jobs[jid]
