"""What the HTTP server does in worker processes: reading documents, and the
small calls into native code (counting and drawing pages, e-invoice rules).

`DOCKET_WORKER_PROCESSES=0` runs all of it in the server's own process, which
an application needs that registers its schemas or OCR backends in code: a
worker knows only the installed plugins.
"""
from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, pdf
from .einvoice import (
    EInvoiceValidationOptions,
    EInvoiceValidationResult,
    validate_einvoice,
)
from .isolation import (
    SUPPORTED,
    WorkerCrashed,
    WorkerPool,
    WorkersStopped,
    WorkerTimeout,
)
from .job_store import JobOptions
from .logging_setup import get_logger
from .options import OcrOptions, ProcessOptions, ResolvedOptions, resolve
from .pipeline import failed_document, process_document
from .result import DocumentResult

log = get_logger()

# Short calls have workers of their own: an upload does not wait for the
# documents being read.
_SHORT_WORKERS = 2
_SHORT_TIMEOUT_S = 120.0


def process_options(options: JobOptions) -> ProcessOptions:
    return ProcessOptions(
        ocr=OcrOptions(
            backend=options.ocr_backend,
            fallbacks=None if options.ocr_fallbacks is None else list(options.ocr_fallbacks),
            languages=options.ocr_languages,
        ),
        document_type=options.document_type,
        schema_version=options.schema_version,
        include_layout=options.include_layout,
    )


# ---- run in a worker --------------------------------------------------------------


def _process(path: str, options: str) -> str:
    """Results travel as JSON, the form they are stored and served in."""
    resolved = resolve(process_options(JobOptions.model_validate_json(options)))
    return process_document(path, resolved).model_dump_json()


def _page_png(path: str, page: int, dpi: int) -> bytes:
    output = io.BytesIO()
    pdf.render_page(path, page, dpi).save(output, format="PNG")
    return output.getvalue()


# ---- run in the server --------------------------------------------------------------


class ServerWork:
    """The server's workers, or its own process when there are none."""

    def __init__(self) -> None:
        self.stopping = False
        isolated = config.WORKER_PROCESSES > 0
        if isolated and not SUPPORTED:
            log.warning("worker processes need macOS or Linux; documents are read in the server process")
        self._documents = WorkerPool(config.WORKER_PROCESSES) if isolated and SUPPORTED else None
        self._short = WorkerPool(_SHORT_WORKERS) if isolated and SUPPORTED else None

    def close(self) -> None:
        self.stopping = True
        for pool in (self._documents, self._short):
            if pool is not None:
                pool.close()

    def process(self, path: Path, options: JobOptions, resolved: ResolvedOptions) -> DocumentResult:
        """One document. Losing the worker is that document's failure; only
        WorkersStopped is raised, when the server is stopping."""
        if self.stopping:
            raise WorkersStopped("the server is stopping")
        try:
            if self._documents is None:
                return process_document(path, resolved)
            answer = self._documents.call(
                _process, str(path), options.model_dump_json(), timeout=config.DOCUMENT_TIMEOUT_S or None
            )
        except WorkerTimeout as exc:
            code, message = "timeout", f"{exc} (DOCKET_DOCUMENT_TIMEOUT_S)"
        except WorkerCrashed as exc:
            code, message = "worker_crashed", str(exc)
        except WorkersStopped:
            raise
        except Exception as exc:
            log.exception("document crashed", extra={"document": path.name})
            code, message = "internal_error", f"{type(exc).__name__}: {exc}"
        else:
            return DocumentResult.model_validate_json(answer)
        log.error("document not processed", extra={"document": path.name, "code": code, "reason": message})
        return failed_document(path, resolved, code=code, message=message)

    def _call(self, function: Callable[..., Any], *args: Any) -> Any:
        if self._short is None:
            return function(*args)
        return self._short.call(function, *args, timeout=_SHORT_TIMEOUT_S)

    def page_count(self, path: Path) -> int:
        return self._call(pdf.page_count, str(path))

    def page_png(self, path: Path, page: int, dpi: int) -> bytes:
        """A page, counted from 0, as a PNG."""
        return self._call(_page_png, str(path), page, dpi)

    def validate_einvoice(self, data: bytes, options: EInvoiceValidationOptions) -> EInvoiceValidationResult:
        return self._call(validate_einvoice, data, options)


__all__ = ["ServerWork", "process_options"]
