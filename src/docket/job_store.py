"""Durable HTTP jobs: one directory per job.

    <DOCKET_JOBS_DIR>/<job_id>/
        job.json         metadata, options, per-document index, counts
        results.jsonl    finished DocumentResults (the batch checkpoint)
        uploads/         the uploaded files, deleted when the job finishes
        starts/          how often each unfinished document was started

A job is a batch of one or more uploaded documents. Results are appended as
each document finishes, so a restarted server resumes a job where it
stopped (the batch engine skips documents already in results.jsonl) and
nothing but job.json is ever rewritten.

A file is known by its SHA-256. The same files with the same options come back as
the job that has them; a file that has to be read again carries `duplicate_of`.

Several server processes on one machine can share the folder: a job is run by
whoever holds its `claim`, and jobs are created and removed one at a time.
"""
from __future__ import annotations

import hashlib
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from . import config, file_lock
from .batch import read_results
from .result import DocumentResult

_LOCK = threading.RLock()
JobStatus = Literal["queued", "running", "completed", "failed"]


class JobOptions(BaseModel):
    """What an HTTP caller may choose. Only registered schemas can be named —
    the API never imports or runs caller-supplied code."""

    document_type: str | None = None
    schema_version: str | None = None
    ocr_backend: str | None = None
    ocr_fallbacks: list[str] | None = None
    ocr_languages: str | None = None
    include_layout: bool = False


class DocumentRef(BaseModel):
    job_id: str
    index: int


class JobDocument(BaseModel):
    index: int
    filename: str
    stored_as: str
    size: int
    sha256: str | None = Field(default=None, description="Of the file's bytes; None in jobs of older versions.")
    duplicate_of: DocumentRef | None = Field(
        default=None, description="The earliest stored document with the same bytes: it may be booked already.")


class JobCounts(BaseModel):
    total: int = 0
    done: int = 0
    succeeded: int = 0
    needs_review: int = 0
    failed: int = 0


class WebhookDelivery(BaseModel):
    """Whether the end of the job was announced (see webhooks.py)."""

    status: Literal["pending", "sent", "failed"] = "pending"
    attempts: int = 0
    next_attempt_at: str


class Job(BaseModel):
    job_id: str
    status: JobStatus = "queued"
    created_at: str
    updated_at: str
    idempotency_key: str | None = None
    options: JobOptions = Field(default_factory=JobOptions)
    documents: list[JobDocument] = Field(default_factory=list)
    counts: JobCounts = Field(default_factory=JobCounts)
    error: str | None = None
    webhook: WebhookDelivery | None = Field(default=None, description="None when no webhook was set as the job ended.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def root() -> Path:
    return Path(config.JOBS_DIR)


def job_dir(job_id: str) -> Path:
    if not job_id.startswith("job_") or not job_id[4:].isalnum():
        raise KeyError(job_id)  # never let an id become a path outside the store
    return root() / job_id


def uploads_dir(job_id: str) -> Path:
    return job_dir(job_id) / "uploads"


def results_path(job_id: str) -> Path:
    return job_dir(job_id) / "results.jsonl"


def incoming_dir() -> Path:
    """Where uploads stream to before their job exists."""
    path = root() / "_incoming"
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def store_lock() -> Iterator[None]:
    """One creation or removal at a time, across threads and processes."""
    root().mkdir(parents=True, exist_ok=True)
    with _LOCK, file_lock.lock(root() / ".lock"):
        yield


@contextmanager
def claim(job_id: str) -> Iterator[bool]:
    """The right to run a job, for the block; yields False when somebody else
    holds it. A process that dies loses its claims. Read the job again after
    claiming it: its last owner may have finished it."""
    with file_lock.try_lock(job_dir(job_id) / "claim.lock") as mine:
        yield mine


def _write(job: Job) -> Job:
    path = job_dir(job.job_id) / "job.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(path)
    return job


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        digest = hashlib.sha256()
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _same_job(jobs: list[Job], hashes: list[str], options: JobOptions) -> Job | None:
    """The latest job that read these files with these options, or is about to.
    One with a failure does not count: sending the files again is how to retry."""
    same = [job for job in jobs if job.status != "failed" and not job.counts.failed
            and job.options == options and [d.sha256 for d in job.documents] == hashes]
    return max(same, key=lambda job: job.created_at, default=None)


def _read_documents(job: Job) -> list[JobDocument]:
    """Documents of a job that were read or still will be, without the failed ones."""
    if job.status != "failed" and not job.counts.failed:
        return job.documents
    succeeded = {document.index: result.status != "failed" for document, result in results(job)}
    ended = job.status in ("completed", "failed")
    return [d for d in job.documents if succeeded.get(d.index, not ended)]


def _known_documents(jobs: list[Job], hashes: list[str]) -> dict[str, DocumentRef]:
    """The earliest document that was read, for each of these contents."""
    wanted = set(hashes)
    sharing = [job for job in jobs if any(d.sha256 in wanted for d in job.documents)]
    return {d.sha256: DocumentRef(job_id=job.job_id, index=d.index)
            for job in sorted(sharing, key=lambda job: job.created_at, reverse=True)
            for d in reversed(_read_documents(job)) if d.sha256 in wanted}


def _store_documents(job_id: str, files: list[tuple[str, Path]], hashes: list[str],
                     known: dict[str, DocumentRef]) -> list[JobDocument]:
    target = uploads_dir(job_id)
    target.mkdir(parents=True)
    documents = []
    for index, ((filename, staged), digest) in enumerate(zip(files, hashes, strict=True)):
        stored = target / f"{index:05d}{staged.suffix}"
        size = staged.stat().st_size
        shutil.move(str(staged), stored)
        first = known.get(digest) or DocumentRef(job_id=job_id, index=hashes.index(digest))
        documents.append(JobDocument(
            index=index, filename=filename, stored_as=stored.name, size=size, sha256=digest,
            duplicate_of=None if first == DocumentRef(job_id=job_id, index=index) else first))
    return documents


def create(
    files: list[tuple[str, Path]], options: JobOptions, *, idempotency_key: str | None = None
) -> tuple[Job, bool]:
    """Move staged uploads into a new job. Returns (job, created). A known
    idempotency key, or without a key the same files and options, give the
    existing job, and the staged files are discarded."""
    hashes = [_sha256(staged) for _, staged in files]
    with store_lock():
        jobs = all_jobs()
        if idempotency_key:
            existing = next((job for job in jobs if job.idempotency_key == idempotency_key), None)
        else:
            existing = _same_job(jobs, hashes, options)
        if existing is not None:
            for _, staged in files:
                staged.unlink(missing_ok=True)
            return existing, False
        job_id = f"job_{uuid4().hex}"
        documents = _store_documents(job_id, files, hashes, _known_documents(jobs, hashes))
        job = Job(
            job_id=job_id,
            created_at=_now(),
            updated_at=_now(),
            idempotency_key=idempotency_key,
            options=options,
            documents=documents,
            counts=JobCounts(total=len(documents)),
        )
        return _write(job), True


def get(job_id: str) -> Job | None:
    try:
        path = job_dir(job_id) / "job.json"
    except KeyError:
        return None
    try:
        return Job.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def update(job_id: str, **changes) -> Job:
    with _LOCK:
        job = get(job_id)
        if job is None:
            raise KeyError(job_id)
        job = job.model_copy(update={**changes, "updated_at": _now()})
        return _write(job)


def all_jobs() -> list[Job]:
    if not root().exists():
        return []
    jobs = []
    for path in sorted(root().glob("job_*/job.json")):
        try:
            jobs.append(Job.model_validate_json(path.read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError):  # removed meanwhile, or not a job
            continue
    return jobs


def unfinished() -> list[Job]:
    return [job for job in all_jobs() if job.status in ("queued", "running")]


def document_paths(job: Job) -> list[Path]:
    return [uploads_dir(job.job_id) / d.stored_as for d in job.documents]


def results(job: Job) -> Iterator[tuple[JobDocument, DocumentResult]]:
    """Finished results in document order, each with its upload record.
    The result's `source` is the caller's filename, not the storage path."""
    by_stored = {Path(result.source).name: result for result in read_results(results_path(job.job_id))}
    for document in job.documents:
        stored = by_stored.get(document.stored_as)
        if stored is not None:
            yield document, stored.model_copy(update={"source": document.filename})


def remove_expired(days: int) -> list[str]:
    """Delete jobs that finished more than `days` days ago, results included.
    Returns their ids; 0 keeps every job."""
    if days <= 0:
        return []
    limit = datetime.now(timezone.utc) - timedelta(days=days)
    with store_lock():
        expired = [
            job.job_id for job in all_jobs()
            if job.status in ("completed", "failed") and datetime.fromisoformat(job.updated_at) < limit
        ]
        for job_id in expired:
            with suppress(FileNotFoundError):
                shutil.rmtree(job_dir(job_id))
    return expired


def _starts_path(job_id: str, stored_as: str) -> Path:
    return job_dir(job_id) / "starts" / stored_as


def starts(job_id: str, stored_as: str) -> int:
    """How often this document was started without coming to an end: each time,
    the server died with it."""
    try:
        return int(_starts_path(job_id, stored_as).read_text(encoding="ascii"))
    except (FileNotFoundError, ValueError):
        return 0


def record_start(job_id: str, stored_as: str) -> None:
    path = _starts_path(job_id, stored_as)
    path.parent.mkdir(exist_ok=True)
    path.write_text(str(starts(job_id, stored_as) + 1), encoding="ascii")


def withdraw_start(job_id: str, stored_as: str) -> None:
    """The document was stopped on purpose: this start says nothing about it."""
    earlier = starts(job_id, stored_as) - 1
    if earlier > 0:
        _starts_path(job_id, stored_as).write_text(str(earlier), encoding="ascii")
    else:
        record_end(job_id, stored_as)


def record_end(job_id: str, stored_as: str) -> None:
    """The document came to an end."""
    _starts_path(job_id, stored_as).unlink(missing_ok=True)


def remove_uploads(job_id: str) -> None:
    for leftover in (uploads_dir(job_id), job_dir(job_id) / "starts"):
        shutil.rmtree(leftover, ignore_errors=True)


__all__ = [
    "DocumentRef",
    "Job",
    "JobCounts",
    "JobDocument",
    "JobOptions",
    "WebhookDelivery",
    "all_jobs",
    "claim",
    "create",
    "document_paths",
    "get",
    "incoming_dir",
    "record_end",
    "record_start",
    "remove_expired",
    "remove_uploads",
    "results",
    "results_path",
    "starts",
    "store_lock",
    "unfinished",
    "update",
    "withdraw_start",
]
