"""HTTP API: the same contract as the Python API and the CLI.

    POST /process                     one document, synchronous → DocumentResult
    POST /jobs                        one or more documents, asynchronous → 202 Job
    POST /validate/einvoice           official EN 16931 / Peppol / XRechnung / Factur-X validation
    GET  /jobs/{id}                   status, counts, per-document progress
    GET  /jobs/{id}/results/{index}   one DocumentResult
    GET  /jobs/{id}/results.jsonl     every finished result, JSON Lines
    GET  /jobs/{id}/results.csv       summary CSV (see docket.export.tabular)
    GET  /jobs/{id}/line-items.csv    line-item CSV, linked by document_id
    GET  /schemas, /schemas/{id}, /schemas/{id}/json-schema
    GET  /ocr-backends, /export-formats
    GET  /review-queue ...            human review workflow

Uploads stream to disk under random names (only the suffix of the original
name is kept), are checked against the size, file-count and page limits,
and are deleted when their job finishes. Callers can only name registered
schemas — the API never imports caller-supplied code. Every error is
`{"error": {"code": ..., "message": ...}}` with a matching status code.

Run with `docket-api` (`pip install "docket-idp[api]"`) or
`uvicorn docket.api:app`.
"""
from __future__ import annotations

import asyncio
import io
import secrets
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, catalog, config, job_store, review_queue
from .batch import BatchOptions, process_batch
from .catalog import SchemaError, SchemaInfo
from .einvoice import (
    EInvoiceUnavailable,
    EInvoiceValidationOptions,
    EInvoiceValidationResult,
    Profile,
)
from .einvoice import validate_einvoice as run_einvoice_validation
from .errors import ConfigurationError
from .export import list_exporters, tabular
from .job_store import Job, JobOptions
from .logging_setup import configure, get_logger
from .ocr import SUPPORTED_SUFFIXES, list_ocr_backends
from .options import OcrOptions, ProcessOptions, resolve
from .pdf import page_count, render_page
from .pipeline import process_document
from .result import DocumentResult, DocumentStatus

configure()
log = get_logger()

_REVIEW_PAGE_DPI = 130  # readable on screen without shipping a print-size PNG


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


_ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "Bad request"},
    401: {"model": ErrorResponse, "description": "Missing or invalid API key"},
    404: {"model": ErrorResponse, "description": "Not found"},
    409: {"model": ErrorResponse, "description": "Not ready"},
    413: {"model": ErrorResponse, "description": "Too large"},
    415: {"model": ErrorResponse, "description": "Unsupported file type"},
    422: {"model": ErrorResponse, "description": "Invalid options"},
    503: {"model": ErrorResponse, "description": "Feature not installed on this server"},
}
_REVIEW_ERRORS: dict[int | str, dict[str, Any]] = {
    **_ERRORS,
    403: {"model": ErrorResponse, "description": "A reviewer's own key is required"},
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _job_slots
    # Invalid settings stop the server before it accepts a request.
    config.check()
    _job_slots = asyncio.Semaphore(config.MAX_CONCURRENT_JOBS)
    _remove_expired_jobs()
    for job in job_store.unfinished():
        _schedule(job.job_id)
    yield


app = FastAPI(
    title="docket",
    description="Extract, classify, validate and export structured data from business documents.",
    version=__version__,
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.API_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


@app.get("/review", include_in_schema=False)
def review_workbench() -> FileResponse:
    return FileResponse(Path(__file__).with_name("static") / "review.html", media_type="text/html")

_job_slots = asyncio.Semaphore(config.MAX_CONCURRENT_JOBS)
_active: dict[str, asyncio.Task] = {}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@app.exception_handler(ApiError)
async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message)


@app.exception_handler(EInvoiceUnavailable)
async def _einvoice_unavailable(_request: Request, exc: EInvoiceUnavailable) -> JSONResponse:
    return _error(503, "einvoice_unavailable", str(exc))


@app.exception_handler(ConfigurationError)
async def _configuration_error(_request: Request, exc: ConfigurationError) -> JSONResponse:
    return _error(422, "invalid_options", str(exc))


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    return _error(422, "invalid_request", details)


@app.exception_handler(StarletteHTTPException)
async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    return _error(exc.status_code, code, str(exc.detail))


def _is_key(offered: list[str], expected: str) -> bool:
    # Constant time, so a wrong key does not reveal how much of it was right.
    return any(secrets.compare_digest(key.encode(), expected.encode()) for key in offered)


def require_api_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str | None:
    """The reviewer the key belongs to; None for the shared key and on an open server."""
    reviewers = config.reviewer_keys()
    if config.API_KEY is None and not reviewers:
        return None
    offered = [key for key in (x_api_key, authorization and authorization.removeprefix("Bearer ")) if key]
    for key, name in reviewers.items():
        if _is_key(offered, key):
            return name
    if config.API_KEY is not None and _is_key(offered, config.API_KEY):
        return None
    raise ApiError(401, "unauthorized", "missing or invalid API key")


def require_reviewer(reviewer: str | None = Depends(require_api_key)) -> str | None:
    """Who is reviewing, by their key; None when no reviewer has a key and
    the caller's own `actor` is all there is."""
    if reviewer is None and config.reviewer_keys():
        raise ApiError(403, "reviewer_key_required", "reviewing needs a reviewer's own key, not the shared one")
    return reviewer


def _signed(body: BaseModel, reviewer: str | None) -> dict[str, Any]:
    """The request as arguments, under the name of the key's owner if it has one."""
    return body.model_dump() if reviewer is None else {**body.model_dump(), "actor": reviewer}


# ---- uploads ------------------------------------------------------------------


async def _stage(file: UploadFile, budget: list[int]) -> Path:
    """Stream one upload to a random name, enforcing the per-file and the
    remaining per-request byte limits. Deleted on any failure."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ApiError(415, "unsupported_file_type", f"{file.filename!r}: unsupported file type {suffix or '(none)'}")
    path = job_store.incoming_dir() / f"{uuid4().hex}{suffix}"
    size = 0
    try:
        with path.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > config.MAX_FILE_BYTES:
                    raise ApiError(413, "file_too_large", f"{file.filename!r} exceeds {config.MAX_FILE_BYTES} bytes")
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    raise ApiError(413, "batch_too_large", f"uploads exceed {config.MAX_BATCH_BYTES} bytes in total")
                handle.write(chunk)
        if size == 0:
            raise ApiError(400, "empty_file", f"{file.filename!r} is empty")
        if suffix == ".pdf":
            try:
                pages = await run_in_threadpool(page_count, path)
            except Exception as exc:
                raise ApiError(400, "unreadable_pdf", f"{file.filename!r} is not a readable PDF") from exc
            if pages > config.MAX_PDF_PAGES:
                raise ApiError(413, "too_many_pages", f"{file.filename!r} has {pages} pages; limit is {config.MAX_PDF_PAGES}")
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


async def _stage_all(files: list[UploadFile]) -> list[tuple[str, Path]]:
    if not files:
        raise ApiError(400, "no_files", "upload at least one file")
    if len(files) > config.MAX_BATCH_FILES:
        raise ApiError(413, "too_many_files", f"{len(files)} files; limit is {config.MAX_BATCH_FILES}")
    budget = [config.MAX_BATCH_BYTES]
    staged: list[tuple[str, Path]] = []
    try:
        for file in files:
            staged.append((Path(file.filename or "upload").name, await _stage(file, budget)))
        return staged
    except BaseException:
        for _, path in staged:
            path.unlink(missing_ok=True)
        raise


def _job_options(
    document_type: str | None,
    schema_version: str | None,
    ocr_backend: str | None,
    ocr_fallbacks: str | None,
    ocr_languages: str | None,
    include_layout: bool | None,
) -> JobOptions:
    fallbacks = None if ocr_fallbacks is None else [f.strip() for f in ocr_fallbacks.split(",") if f.strip()]
    return JobOptions(
        document_type=document_type or None,
        schema_version=schema_version or None,
        ocr_backend=ocr_backend or None,
        ocr_fallbacks=fallbacks,
        ocr_languages=ocr_languages or None,
        include_layout=config.INCLUDE_LAYOUT if include_layout is None else include_layout,
    )


def _process_options(options: JobOptions) -> ProcessOptions:
    return ProcessOptions(
        ocr=OcrOptions(backend=options.ocr_backend, fallbacks=list(options.ocr_fallbacks) if options.ocr_fallbacks is not None else None,
                       languages=options.ocr_languages),
        document_type=options.document_type,
        schema_version=options.schema_version,
        include_layout=options.include_layout,
    )


# Form fields shared by /process and /jobs.
DocumentTypeForm = Form(default=None, description="Registered schema id; skips classification.")
SchemaVersionForm = Form(default=None, description="Registered version of document_type.")
OcrBackendForm = Form(default=None, description="Primary OCR backend name.")
OcrFallbacksForm = Form(default=None, description="Comma-separated fallback backends; empty string for none.")
OcrLanguagesForm = Form(default=None, description="ISO 639-1 codes, comma-separated.")
IncludeLayoutForm = Form(default=None, description="Keep page layouts in results; default DOCKET_INCLUDE_LAYOUT.")


# ---- jobs ------------------------------------------------------------------------


def _remove_expired_jobs() -> None:
    try:
        removed = job_store.remove_expired(config.JOB_RETENTION_DAYS)
    except (OSError, ValueError):
        # Old files that cannot be deleted must not stop new work.
        log.exception("removing expired jobs failed")
        return
    if removed:
        log.info("expired jobs removed", extra={"jobs": len(removed)})


def _run_batch(job: Job) -> None:
    resolved = resolve(_process_options(job.options))
    counts = job.counts.model_copy(update={"done": 0, "succeeded": 0, "needs_review": 0, "failed": 0})

    def progress(_index: int, result: DocumentResult) -> None:
        counts.done += 1
        if result.status == DocumentStatus.FAILED:
            counts.failed += 1
        elif result.status == DocumentStatus.NEEDS_REVIEW:
            counts.needs_review += 1
        else:
            counts.succeeded += 1
        job_store.update(job.job_id, counts=counts)

    process_batch(
        job_store.document_paths(job),
        resolved,
        BatchOptions(
            workers=config.BATCH_WORKERS,
            checkpoint=job_store.results_path(job.job_id),
            keep_results=False,
        ),
        on_result=progress,
    )


async def _run_job(job_id: str) -> Job:
    job = job_store.get(job_id)
    if job is None:
        raise KeyError(job_id)
    if job.status in ("completed", "failed"):
        return job
    async with _job_slots:
        job = job_store.update(job_id, status="running", error=None)
        try:
            await run_in_threadpool(_run_batch, job)
        except Exception as exc:
            log.exception("job failed", extra={"job_id": job_id})
            job = job_store.update(job_id, status="failed", error=f"{type(exc).__name__}: {exc}")
        else:
            job = job_store.update(job_id, status="completed")
        # Not in a `finally`: a shutdown cancels this task with the job still
        # unfinished, and the restart resumes it from these files.
        job_store.remove_uploads(job_id)
        await run_in_threadpool(_remove_expired_jobs)
        return job


def _schedule(job_id: str) -> asyncio.Task:
    existing = _active.get(job_id)
    if existing is not None and not existing.done():
        return existing
    task = asyncio.create_task(_run_job(job_id))
    _active[job_id] = task
    task.add_done_callback(lambda _t: _active.pop(job_id, None))
    return task


def _job(job_id: str) -> Job:
    job = job_store.get(job_id)
    if job is None:
        raise ApiError(404, "job_not_found", f"no job {job_id!r}")
    return job


# ---- endpoints ---------------------------------------------------------------------


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.post("/process", response_model=DocumentResult, responses=_ERRORS, dependencies=[Depends(require_api_key)])
async def process_upload(
    file: UploadFile = File(...),
    document_type: str | None = DocumentTypeForm,
    schema_version: str | None = SchemaVersionForm,
    ocr_backend: str | None = OcrBackendForm,
    ocr_fallbacks: str | None = OcrFallbacksForm,
    ocr_languages: str | None = OcrLanguagesForm,
    include_layout: bool | None = IncludeLayoutForm,
) -> DocumentResult:
    """Process one document and wait for the result."""
    options = _job_options(document_type, schema_version, ocr_backend, ocr_fallbacks, ocr_languages, include_layout)
    resolved = resolve(_process_options(options))  # 422 before the upload is stored
    [(filename, path)] = await _stage_all([file])
    try:
        async with _job_slots:
            result = await run_in_threadpool(process_document, path, resolved)
    finally:
        path.unlink(missing_ok=True)
    return result.model_copy(update={"source": filename})


@app.post("/jobs", status_code=202, response_model=Job, responses=_ERRORS, dependencies=[Depends(require_api_key)])
async def create_job(
    files: list[UploadFile] = File(..., description="One or more documents."),
    document_type: str | None = DocumentTypeForm,
    schema_version: str | None = SchemaVersionForm,
    ocr_backend: str | None = OcrBackendForm,
    ocr_fallbacks: str | None = OcrFallbacksForm,
    ocr_languages: str | None = OcrLanguagesForm,
    include_layout: bool | None = IncludeLayoutForm,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Job:
    """Queue documents for processing; poll `GET /jobs/{job_id}`. The same
    Idempotency-Key returns the existing job instead of a new one."""
    options = _job_options(document_type, schema_version, ocr_backend, ocr_fallbacks, ocr_languages, include_layout)
    resolve(_process_options(options))
    staged = await _stage_all(files)
    job, created = job_store.create(staged, options, idempotency_key=idempotency_key)
    if created or job.status in ("queued", "running"):
        _schedule(job.job_id)
    return job


@app.get("/jobs/{job_id}", response_model=Job, responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_job(job_id: str) -> Job:
    return _job(job_id)


@app.get(
    "/jobs/{job_id}/results/{index}",
    response_model=DocumentResult,
    responses=_ERRORS,
    dependencies=[Depends(require_api_key)],
)
def get_job_result(job_id: str, index: int) -> DocumentResult:
    job = _job(job_id)
    if not 0 <= index < len(job.documents):
        raise ApiError(404, "document_not_found", f"job has documents 0..{len(job.documents) - 1}")
    for document, result in job_store.results(job):
        if document.index == index:
            return result
    raise ApiError(409, "not_ready", f"document {index} is not processed yet (job {job.status})")


def _download(job: Job, lines: Iterator[str], media_type: str, filename: str) -> StreamingResponse:
    return StreamingResponse(
        lines,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Docket-Job-Status": job.status,
            "X-Docket-Documents-Done": str(job.counts.done),
        },
    )


@app.get("/jobs/{job_id}/results.jsonl", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def download_jsonl(job_id: str) -> StreamingResponse:
    """Finished results so far, in document order. Check X-Docket-Job-Status
    for whether the job is complete."""
    job = _job(job_id)
    layout = job.options.include_layout
    lines = (tabular.jsonl_line(result, include_layout=layout) for _, result in job_store.results(job))
    return _download(job, lines, "application/x-ndjson", f"{job_id}.jsonl")


def _csv_lines(rows: Iterator[dict], columns: tuple[str, ...]) -> Iterator[str]:
    buffer = io.StringIO()
    writer = tabular.CsvWriter(buffer, columns)
    for row in rows:
        writer.write(row)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
    yield buffer.getvalue()  # the header, when there were no rows


@app.get("/jobs/{job_id}/results.csv", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def download_csv(job_id: str) -> StreamingResponse:
    job = _job(job_id)
    rows = (tabular.result_row(result) for _, result in job_store.results(job))
    return _download(job, _csv_lines(rows, tabular.RESULT_COLUMNS), "text/csv", f"{job_id}.csv")


@app.get("/jobs/{job_id}/line-items.csv", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def download_line_items(job_id: str) -> StreamingResponse:
    job = _job(job_id)
    rows = (row for _, result in job_store.results(job) for row in tabular.line_item_rows(result))
    return _download(job, _csv_lines(rows, tabular.ITEM_COLUMNS), "text/csv", f"{job_id}.line_items.csv")


@app.post(
    "/validate/einvoice",
    response_model=EInvoiceValidationResult,
    responses=_ERRORS,
    dependencies=[Depends(require_api_key)],
)
async def validate_einvoice_upload(
    file: UploadFile = File(..., description="UBL or CII XML, or a Factur-X / ZUGFeRD PDF."),
    profile: Profile | None = Form(default=None, description="Validate as this profile; default: the declared one."),
) -> EInvoiceValidationResult:
    """Validate an e-invoice with the official XSD and Schematron rules."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".xml", ".pdf"}:
        raise ApiError(415, "unsupported_file_type", f"{file.filename!r}: send .xml or .pdf")
    data = await file.read(config.MAX_FILE_BYTES + 1)
    if len(data) > config.MAX_FILE_BYTES:
        raise ApiError(413, "file_too_large", f"{file.filename!r} exceeds {config.MAX_FILE_BYTES} bytes")
    if not data:
        raise ApiError(400, "empty_file", f"{file.filename!r} is empty")
    return await run_in_threadpool(run_einvoice_validation, data, EInvoiceValidationOptions(profile=profile))


@app.get("/schemas", response_model=list[SchemaInfo], dependencies=[Depends(require_api_key)])
def list_schemas(all_versions: bool = False) -> list[SchemaInfo]:
    """Registered schemas (latest version of each unless all_versions)."""
    return [s.info() for s in catalog.list_schemas(all_versions=all_versions)]


def _schema(schema_id: str, version: str | None):
    try:
        return catalog.require_schema(schema_id, version)
    except SchemaError as exc:
        raise ApiError(404, "schema_not_found", str(exc)) from exc


@app.get("/schemas/{schema_id}", response_model=SchemaInfo, responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_schema(schema_id: str, version: str | None = None) -> SchemaInfo:
    return _schema(schema_id, version).info()


@app.get("/schemas/{schema_id}/json-schema", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_json_schema(schema_id: str, version: str | None = None) -> dict:
    """The JSON Schema extraction fills for this schema."""
    return _schema(schema_id, version).json_schema()


@app.get("/export-formats", dependencies=[Depends(require_api_key)])
def export_formats() -> list[dict]:
    return [
        {
            "name": e.name,
            "description": e.description,
            "media_type": e.media_type,
            "accepts": [t.__name__ for t in e.accepts],
            "schemas": [s.schema_id for s in catalog.list_schemas() if issubclass(s.model, e.accepts)],
        }
        for e in list_exporters()
    ]


@app.get("/ocr-backends", dependencies=[Depends(require_api_key)])
def ocr_backends() -> list[dict]:
    """OCR backends this deployment knows, with capabilities and availability."""
    return [info.model_dump(mode="json") for info in list_ocr_backends()]


@app.get("/vendor-templates", dependencies=[Depends(require_api_key)])
def vendor_templates() -> list[dict]:
    """Deterministic vendor layouts registered in this deployment."""
    from .templates import list_vendor_templates

    return [template.model_dump(mode="json") for template in list_vendor_templates()]


@app.get("/vendor-templates/{template_id}", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def vendor_template(template_id: str) -> dict:
    from .templates import get_vendor_template

    template = get_vendor_template(template_id)
    if template is None:
        raise ApiError(404, "template_not_found", f"unknown vendor template {template_id!r}")
    return template.model_dump(mode="json")


# ---- review queue ----------------------------------------------------------------


class ReviewUpdate(BaseModel):
    status: str
    corrections: dict | None = None
    actor: str = "reviewer"
    note: str | None = None
    lock_token: str
    expected_version: int | None = None


class ReviewClaim(BaseModel):
    actor: str
    lease_seconds: int | None = None


class ReviewRelease(BaseModel):
    actor: str
    lock_token: str


@app.get("/review-queue", dependencies=[Depends(require_api_key)])
def get_review_queue(
    response: Response,
    limit: int | None = Query(default=None, ge=1, le=500, description="Most tasks to return; default all."),
    offset: int = Query(default=0, ge=0, description="Tasks to skip, oldest first."),
) -> list[dict]:
    """Tasks still to be decided. X-Total-Count is their number over all pages."""
    response.headers["X-Total-Count"] = str(review_queue.count_pending())
    return review_queue.list_pending(limit=limit, offset=offset)


@app.get("/review-queue/{document_id}", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_review(document_id: str) -> dict:
    record = review_queue.get(document_id)
    if record is None:
        raise ApiError(404, "review_not_found", "review record not found")
    return record


@app.get("/review-queue/{document_id}/original", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_review_original(document_id: str) -> FileResponse:
    record = review_queue.get(document_id)
    if record is None or not record.get("original_path"):
        raise ApiError(404, "original_not_found", "preserved original not found")
    path = Path(record["original_path"])
    if not path.is_file():
        raise ApiError(404, "original_not_found", "preserved original not found")
    return FileResponse(path, filename=path.name)


@app.get("/review-queue/{document_id}/pages/{page}", responses=_ERRORS, dependencies=[Depends(require_api_key)])
def get_review_page(document_id: str, page: int) -> Response:
    record = review_queue.get(document_id)
    if record is None or not record.get("original_path"):
        raise ApiError(404, "original_not_found", "preserved original not found")
    path = Path(record["original_path"])
    if not path.is_file():
        raise ApiError(404, "original_not_found", "preserved original not found")
    if path.suffix.lower() != ".pdf":
        if page != 1:
            raise ApiError(404, "page_not_found", "page not found")
        return FileResponse(path)
    if not 1 <= page <= page_count(path):
        raise ApiError(404, "page_not_found", "page not found")
    output = io.BytesIO()
    render_page(path, page - 1, _REVIEW_PAGE_DPI).save(output, format="PNG")
    return Response(output.getvalue(), media_type="image/png")


@app.post("/review-queue/{document_id}/claim", responses=_REVIEW_ERRORS)
def claim_review(document_id: str, claim: ReviewClaim,
                 reviewer: str | None = Depends(require_reviewer)) -> dict:
    try:
        return review_queue.claim(document_id, **_signed(claim, reviewer))
    except KeyError as exc:
        raise ApiError(404, "review_not_found", "review record not found") from exc
    except review_queue.ReviewConflict as exc:
        raise ApiError(409, "review_locked", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "invalid_review_claim", str(exc)) from exc


@app.post("/review-queue/{document_id}/release", responses=_REVIEW_ERRORS)
def release_review(document_id: str, release: ReviewRelease,
                   reviewer: str | None = Depends(require_reviewer)) -> dict:
    try:
        return review_queue.release(document_id, **_signed(release, reviewer))
    except KeyError as exc:
        raise ApiError(404, "review_not_found", "review record not found") from exc
    except review_queue.ReviewConflict as exc:
        raise ApiError(409, "review_lock_lost", str(exc)) from exc


@app.post("/review-queue/{document_id}/revalidate", responses=_REVIEW_ERRORS)
def revalidate_review(document_id: str, release: ReviewRelease,
                      reviewer: str | None = Depends(require_reviewer)) -> dict:
    try:
        return review_queue.revalidate(document_id, **_signed(release, reviewer))
    except KeyError as exc:
        raise ApiError(404, "review_not_found", "review record not found") from exc
    except review_queue.ReviewConflict as exc:
        raise ApiError(409, "review_lock_lost", str(exc)) from exc
    except review_queue.ReviewValidationError as exc:
        raise ApiError(422, "review_validation_failed", str(exc)) from exc


@app.patch("/review-queue/{document_id}", responses=_REVIEW_ERRORS)
def update_review(document_id: str, update: ReviewUpdate,
                  reviewer: str | None = Depends(require_reviewer)) -> dict:
    try:
        return review_queue.update(document_id, **_signed(update, reviewer))
    except KeyError as exc:
        raise ApiError(404, "review_not_found", "review record not found") from exc
    except review_queue.ReviewConflict as exc:
        raise ApiError(409, "review_conflict", str(exc)) from exc
    except review_queue.ReviewValidationError as exc:
        # FastAPI derives the response model from `-> dict`; this error body carries the issues too.
        return JSONResponse(status_code=422, content={"error": {"code": "review_validation_failed", "message": str(exc)}, "issues": exc.issues})  # type: ignore[return-value]
    except ValueError as exc:
        raise ApiError(422, "invalid_review_update", str(exc)) from exc


def unauthenticated_exposure(host: str, *, no_auth: bool) -> str | None:
    """Why the API must not start as configured, or None.

    Without DOCKET_API_KEY every endpoint is open, and job results with
    invoice and contract data sit on disk behind it. That is fine on the
    loopback interface; on any other address it has to be a deliberate
    choice (`--no-auth`, e.g. behind an authenticating proxy), not a default.
    """
    import ipaddress

    if config.API_KEY is not None or config.REVIEWER_KEYS or no_auth or host == "localhost":
        return None
    try:
        if ipaddress.ip_address(host).is_loopback:
            return None
    except ValueError:
        pass
    return (
        f"refusing to serve on {host} without DOCKET_API_KEY: every endpoint would be open. "
        "Set DOCKET_API_KEY or DOCKET_REVIEWER_KEYS, bind to 127.0.0.1, or pass --no-auth if something in front "
        "of docket authenticates requests."
    )


def run() -> None:
    """Console entry point: `docket-api [--host H] [--port P] [--config PATH] [--no-auth]`."""
    import argparse
    import sys

    import uvicorn

    parser = argparse.ArgumentParser(description="Run the docket HTTP API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--config", metavar="PATH",
                        help="TOML settings file (default: DOCKET_CONFIG, else ./docket.toml if present)")
    parser.add_argument("--no-auth", action="store_true",
                        help="serve without DOCKET_API_KEY on a non-loopback address (an authenticating proxy is in front)")
    args = parser.parse_args()
    config.configure_app(args.config)
    try:
        config.check()
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(3) from None
    refusal = unauthenticated_exposure(args.host, no_auth=args.no_auth)
    if refusal:
        print(f"Configuration error: {refusal}", file=sys.stderr)
        raise SystemExit(3)
    uvicorn.run(app, host=args.host, port=args.port)
