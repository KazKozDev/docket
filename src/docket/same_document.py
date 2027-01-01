"""Finds an invoice the server has read before in another file.

A second scan, a photo or a resent PDF has other bytes, but the same issuer and
number. Each document read by a job is noted in `_documents/` of the jobs folder,
one small file for each way to know it: issuer's tax number and document number,
issuer's name and document number. The file names are hashes. An entry lives as
long as its job.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import job_store
from .job_store import Job, JobDocument
from .result import DocumentResult

# A company's number may be printed with or without its country: PT501234567.
_COUNTRY_PREFIX = re.compile(r"^[A-Z]{2}(?=[0-9A-Z]{8})")


class Seen(BaseModel):
    """A document read earlier."""

    job_id: str
    index: int
    filename: str
    sha256: str | None = None


def _compact(value: Any) -> str:
    return re.sub(r"[\W_]", "", str(value or "")).upper()


def _party(data: dict, role: str) -> tuple[Any, list[Any]]:
    party = data.get(role) or {}
    return party.get("name"), [tax.get("value") for tax in party.get("tax_ids") or []]


def _identity(result: DocumentResult) -> tuple[list[Any], Any, list[Any]]:
    """What numbers the document, its issuer's name and tax numbers."""
    data = result.extracted or {}
    if result.schema_id == "invoice":
        return [data.get("invoice_number")], *_party(data, "seller")
    if result.schema_id == "credit_note":
        return [data.get("credit_note_number")], *_party(data, "seller")
    if result.schema_id == "receipt":
        # Tills start again from 1: the number says little without the day.
        return [data.get("receipt_number"), data.get("transaction_date")], data.get("merchant_name"), [data.get("merchant_tax_id")]
    return [], None, []


def keys(result: DocumentResult) -> list[str]:
    """Hashes two readings of one document share; none if it has no number."""
    numbers, name, tax_ids = _identity(result)
    number = [_compact(part) for part in numbers]
    if not number or not all(number):
        return []
    issuers = [["tax", _COUNTRY_PREFIX.sub("", _compact(tax_id))] for tax_id in tax_ids if _compact(tax_id)]
    if _compact(name):
        issuers = [*issuers, ["name", _compact(name)]]
    return [hashlib.sha256(json.dumps([result.schema_id, *issuer, *number]).encode()).hexdigest() for issuer in issuers]


def _folder() -> Path:
    return job_store.root() / "_documents"


def _read(path: Path) -> Seen | None:
    try:
        seen = Seen.model_validate_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValidationError):  # not noted, or cut short as the server died
        return None
    return seen if job_store.get(seen.job_id) is not None else None


def note(job: Job, document: JobDocument, result: DocumentResult) -> Seen | None:
    """Note a document that was read. Returns the other file with the same
    issuer and number, if there is one. The same bytes are not another file:
    those have `duplicate_of`."""
    mine = Seen(job_id=job.job_id, index=document.index, filename=document.filename, sha256=document.sha256)
    paths = [_folder() / f"{key}.json" for key in keys(result)]
    if not paths:
        return None
    with job_store.store_lock():
        known = {path: _read(path) for path in paths}
        _folder().mkdir(exist_ok=True)
        for path in (path for path, seen in known.items() if seen is None):
            path.write_text(mine.model_dump_json(), encoding="utf-8")
    same_bytes = {document.sha256} - {None}
    return next((seen for seen in known.values() if seen is not None and seen.sha256 not in same_bytes
                 and (seen.job_id, seen.index) != (mine.job_id, mine.index)), None)


def forget(job_ids: Iterable[str]) -> None:
    """Drop what was noted for jobs that are deleted."""
    gone = set(job_ids)
    if not gone:
        return
    with job_store.store_lock():
        for path in _folder().glob("*.json"):
            seen = _read(path)
            if seen is None or seen.job_id in gone:
                path.unlink(missing_ok=True)


__all__ = ["Seen", "forget", "keys", "note"]
