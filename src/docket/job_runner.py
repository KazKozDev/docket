"""Runs the HTTP server's jobs: a bounded number at once, each by one process.

`running()` spans the server's life. It takes up the jobs an earlier run left
unfinished, and keeps looking for more: a job whose server process died is
picked up by another one that shares the jobs folder. When the server stops,
documents being read are dropped and their jobs stay unfinished.
"""
from __future__ import annotations

import asyncio
import contextvars
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from . import config, job_store, same_document, webhooks
from .batch import Checkpoint
from .isolation import WorkersStopped
from .job_store import Job, JobCounts
from .logging_setup import get_logger
from .options import ResolvedOptions, resolve
from .pipeline import failed_document, send_to_review
from .result import DocumentResult, DocumentStatus
from .schemas import ValidationIssue
from .server_work import ServerWork, process_options

log = get_logger()

_RESCAN_S = 30.0
_MAX_STARTS = 3
_suspects = threading.Lock()
_work = ServerWork()
_slots = asyncio.Semaphore(config.MAX_CONCURRENT_JOBS)
_active: dict[str, asyncio.Task] = {}


def slots() -> asyncio.Semaphore:
    """Held while a job, or a document sent to /process, is being processed."""
    return _slots


def work() -> ServerWork:
    return _work


def _remove_expired_jobs() -> None:
    try:
        removed = job_store.remove_expired(config.JOB_RETENTION_DAYS)
        same_document.forget(removed)
    except (OSError, ValueError):
        # Old files that cannot be deleted must not stop new work.
        log.exception("removing expired jobs failed")
        return
    if removed:
        log.info("expired jobs removed", extra={"jobs": len(removed)})


def _process(job: Job, path: Path, resolved: ResolvedOptions) -> DocumentResult:
    """One document of a job, unless the server keeps dying with it. One that
    was cut short before is suspect and runs apart from other suspects, so
    that only the one to blame uses up its starts."""
    if not job_store.starts(job.job_id, path.name):
        return _process_counted(job, path, resolved)
    with _suspects:
        if job_store.starts(job.job_id, path.name) >= _MAX_STARTS:
            return failed_document(
                path, resolved, code="server_crashed",
                message=f"given up: the server stopped {_MAX_STARTS} times while reading this document",
            )
        return _process_counted(job, path, resolved)


def _process_counted(job: Job, path: Path, resolved: ResolvedOptions) -> DocumentResult:
    job_store.record_start(job.job_id, path.name)
    try:
        result = _work.process(path, job.options, resolved)
    except WorkersStopped:
        job_store.withdraw_start(job.job_id, path.name)
        raise
    job_store.record_end(job.job_id, path.name)  # not reached when the server dies
    return result


def _checked_for_repeats(job: Job, result: DocumentResult, resolved: ResolvedOptions) -> DocumentResult:
    """The result, sent to review if another file held the same document: it
    may be booked or paid already."""
    stored_as = Path(result.source).name
    document = next(d for d in job.documents if d.stored_as == stored_as)
    seen = None if result.error else same_document.note(job, document, result)
    if seen is None:
        return result
    where = "this job" if seen.job_id == job.job_id else seen.job_id
    return send_to_review(result, ValidationIssue(
        field="document", message=f"same issuer and number as {seen.filename} (document {seen.index} of {where}): "
        "it may be booked already"), resolved)


def _run_batch(job: Job) -> None:
    """Every document of the job that has no result yet. A result is stored as
    soon as it is there, whatever its place in the job: one slow document does
    not hold back the others."""
    resolved = resolve(process_options(job.options))
    checkpoint = Checkpoint(job_store.results_path(job.job_id))
    counts = JobCounts(total=job.counts.total)
    pending: list[Path] = []
    for path in job_store.document_paths(job):
        done = checkpoint.reusable(path)
        if done is None:
            pending.append(path)
        else:
            counts = _counted(counts, done)
    stopped: WorkersStopped | None = None
    with ThreadPoolExecutor(config.BATCH_WORKERS, thread_name_prefix="docket-job") as threads:
        # A context of its own for each document: usage counters live there.
        futures = [threads.submit(contextvars.copy_context().run, _process, job, path, resolved) for path in pending]
        for future in as_completed(futures):
            try:
                result = _checked_for_repeats(job, future.result(), resolved)
            except WorkersStopped as exc:
                stopped = exc
                continue
            checkpoint.record(result)
            counts = _counted(counts, result)
            job_store.update(job.job_id, counts=counts)
    if stopped is not None:
        raise stopped


def _counted(counts: JobCounts, result: DocumentResult) -> JobCounts:
    outcome = {DocumentStatus.FAILED: "failed", DocumentStatus.NEEDS_REVIEW: "needs_review"}.get(
        result.status, "succeeded")
    return counts.model_copy(update={"done": counts.done + 1, outcome: getattr(counts, outcome) + 1})


def _run_claimed(job_id: str) -> Job | None:
    """Run a job to its end, unless another process has it or had it. The
    claim is held by this thread, so it lasts as long as the work does."""
    if job_store.get(job_id) is None:
        return None
    with job_store.claim(job_id) as mine:
        job = job_store.get(job_id)
        if not mine or _work.stopping or job is None or job.status in ("completed", "failed"):
            return job
        job = job_store.update(job_id, status="running", error=None)
        try:
            _run_batch(job)
        except WorkersStopped:
            return job  # still unfinished, with its files: the next server resumes it
        except Exception as exc:
            log.exception("job failed", extra={"job_id": job_id})
            job = job_store.update(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", webhook=webhooks.due())
        else:
            job = job_store.update(job_id, status="completed", webhook=webhooks.due())
        job_store.remove_uploads(job_id)
    _remove_expired_jobs()
    return job


async def _run_job(job_id: str) -> Job | None:
    async with _slots:
        job = await run_in_threadpool(_run_claimed, job_id)
    await run_in_threadpool(webhooks.deliver, job_id)  # a slow receiver holds up no job
    return job


def schedule(job_id: str) -> asyncio.Task:
    existing = _active.get(job_id)
    if existing is not None and not existing.done():
        return existing
    task = asyncio.create_task(_run_job(job_id))
    _active[job_id] = task
    task.add_done_callback(lambda _t: _active.pop(job_id, None))
    return task


async def _pick_up_jobs() -> None:
    """Schedule every unfinished job, and every one whose webhook is still to
    be sent, now and from time to time. One that
    another process is running is found claimed and left alone."""
    while True:
        try:
            jobs = await run_in_threadpool(job_store.all_jobs)
            for job_id in [*(j.job_id for j in jobs if j.status in ("queued", "running")), *webhooks.waiting(jobs)]:
                schedule(job_id)
        except OSError:
            log.exception("looking for unfinished jobs failed")
        await asyncio.sleep(_RESCAN_S)


async def send_reviews() -> None:
    """Announce every decision that is due."""
    try:
        while await run_in_threadpool(webhooks.deliver_review):
            pass
    except Exception:  # a database that is down: the decision stays in it for later
        log.exception("announcing review decisions failed")


async def _keep_sending_reviews() -> None:
    while True:
        await send_reviews()
        await asyncio.sleep(_RESCAN_S)


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    global _slots, _work
    _work = ServerWork()
    _slots = asyncio.Semaphore(config.MAX_CONCURRENT_JOBS)
    try:
        await run_in_threadpool(_work.prepare)
    except BaseException:
        await run_in_threadpool(_work.close)
        raise
    await run_in_threadpool(_remove_expired_jobs)
    background = [asyncio.create_task(loop()) for loop in (_pick_up_jobs, _keep_sending_reviews)]
    try:
        yield
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await run_in_threadpool(_work.close)
        await asyncio.gather(*_active.values(), return_exceptions=True)


__all__ = ["running", "schedule", "send_reviews", "slots", "work"]
