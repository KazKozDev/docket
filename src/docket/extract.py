"""Schema-constrained extraction with page-aware handling for long documents."""
from __future__ import annotations

import json
from collections.abc import Callable

from pydantic import BaseModel, ValidationError

from . import chunk_merge, config
from .llm_client import LLMAnswerError, LLMRequestError, chat_json, pause_before_retry
from .logging_setup import get_logger

log = get_logger()

_EXTRACT_PROMPT = """Extract structured data from the complete document below.
Respond with one JSON object matching the JSON Schema exactly. Copy values;
do not repair contradictions in the source. Copy every digit exactly as
printed — never adjust a number to make totals reconcile.
{date_instruction}
Page markers are part of the provenance and must be retained in source citations.
Every material value needs a citation: cite top-level fields by their dotted
path, and cite every row of every repeated list per field, with its schema
path — "line_items[0].quantity", "items[0].price", "transactions[0].amount", ...
The quote for a row field is that row's own text on the page. A value with
no verifiable source is a fabrication; cite what you read, and read what you
cite.

JSON Schema:
{schema}

Document:
{text}
"""


_PARTIAL_PROMPT = """Extract every field explicitly present in this document chunk.
Return a JSON object containing only fields supported by this chunk. Do not
invent missing required fields and do not reconcile inconsistent numbers.
Leave out a total, a date or a name this chunk does not print; never add rows
up yourself. Fill in every field you cite.
Cite every material value in field_locations, including every row of every
repeated list per field ("line_items[0].total", "items[0].price", ...), with
the quote being that row's text.
{table_note}
Target JSON Schema:
{schema}

Document chunk:
{text}
"""

_MERGE_PROMPT = """Merge the page-level candidates into one object matching the
JSON Schema exactly. Prefer values with direct source citations. Preserve
contradictions verbatim; never recalculate or silently correct a value.
The candidates are in document order. Where two differ, the later one is often
the final figure and the earlier one a subtotal carried forward. Keep every row
of every list, and keep each value's citation in field_locations, renumbering
rows to match the merged lists. A chunk that could not be read comes as its source text
instead: extract its values from there.

JSON Schema:
{schema}

Page-level candidates:
{candidates}
"""

_RETRY_PROMPT = """Your previous JSON did not validate against the schema.

Validation error:
{error}

Previous output:
{previous}

Source document used for this attempt:
{text}

Fix only the validation problem. Respond with one JSON object matching this schema:
{schema}
"""


def _ask_again(exc: Exception, attempt: int, max_retries: int) -> bool:
    """Whether failed attempt `attempt` gets another, after a pause if it was
    the request that failed. A provider's refusal is final: its own retries
    are already used up."""
    log.warning("extraction request failed", extra={"attempt": attempt, "error_type": type(exc).__name__})
    if attempt > max_retries or isinstance(exc, LLMRequestError):
        return False
    if not isinstance(exc, LLMAnswerError):
        pause_before_retry(attempt - 1)
    return True


def _validated_call(
    prompt: str,
    source_text: str,
    model_cls: type[BaseModel],
    *,
    max_retries: int,
    schema: dict,
    complete: Callable[[dict], dict] = dict,
) -> tuple[BaseModel | None, int]:
    """Ask until the answer fits the model. `complete` adds what was read
    elsewhere to an answer given in a narrower `schema`."""
    attempt = 0
    while attempt <= max_retries:
        attempt += 1
        try:
            raw = chat_json(prompt, schema=schema)
        except Exception as exc:  # noqa: BLE001 — any model failure is one failed attempt, retried below
            if not _ask_again(exc, attempt, max_retries):
                return None, attempt
            continue
        try:
            return model_cls.model_validate(complete(raw)), attempt
        except ValidationError as exc:
            log.warning(
                "extraction schema validation failed",
                extra={
                    "attempt": attempt,
                    "fields": [str(error["loc"]) for error in exc.errors()],
                },
            )
            if attempt > max_retries:
                return None, attempt
            prompt = _RETRY_PROMPT.format(
                error=str(exc),
                previous=json.dumps(raw, ensure_ascii=False),
                text=source_text,
                schema=json.dumps(schema, ensure_ascii=False),
            )
    return None, attempt


def _split_text(text: str, limit: int) -> list[str]:
    """Pieces of at most `limit` characters, broken after a line, else after
    a space, so an amount or a table row is not cut in two."""
    pieces: list[str] = []
    start = 0
    while len(text) - start > limit:
        window = text[start : start + limit]
        cut = window.rfind("\n") + 1 or window.rfind(" ") + 1 or limit
        pieces.append(window[:cut])
        start += cut
    return [*pieces, text[start:]] if text[start:] else pieces


def _page_chunks(pages: list[str], limit: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for page_number, page in enumerate(pages, start=1):
        marker = f"\n[PAGE {page_number}]\n"
        body_limit = max(1, limit - len(marker))
        body = page.strip()
        pieces = [marker + piece for piece in _split_text(body, body_limit)] or [marker]
        for piece in pieces:
            if current and len(current) + len(piece) > limit:
                chunks.append(current)
                current = ""
            current += piece
    if current:
        chunks.append(current)
    return chunks


_TABLE_NOTE = """
The chunk continues a table that began earlier in the document. Extract every
one of its rows. The table's header line was:
{header}
"""


def _requested_schema(model_cls: type[BaseModel]) -> dict:
    """The schema a document is asked for in. Its citations are required here,
    though a document without them is valid: constrained to a schema where they
    are optional, a local model leaves them all out."""
    schema = model_cls.model_json_schema()
    required = schema.get("required", [])
    asked = [name for name in ("field_locations",) if name in schema.get("properties", {}) and name not in required]
    return {**schema, "required": [*required, *asked]}


def _partial_schema(schema: dict) -> dict:
    """The schema one chunk is answered in: every list and the citations are
    required, nothing else is.

    With the document's own required fields, a chunk from the middle had to
    name a seller it does not print, and could leave out the rows it does.
    """
    citations = [name for name in ("field_locations",) if name in schema.get("properties", {})]
    return {**schema, "required": [*chunk_merge.list_fields(schema), *citations]}


def _cell_count(line: str) -> int:
    return line.count("|") + 1 if "|" in line else 0


def _table_headers(chunks: list[str]) -> list[str | None]:
    """For each chunk, the header of the table it continues, if it does.

    Rows cut off from their header read as loose text, and a model skips
    them. A table is a run of lines with one number of cells; its first line
    is the header.
    """
    headers: list[str | None] = []
    header, cells = None, 0
    for chunk in chunks:
        rows = [line for line in chunk.splitlines() if _cell_count(line)]
        continues = header is not None and bool(rows) and _cell_count(rows[0]) == cells and rows[0] != header
        headers.append(header if continues else None)
        for line in rows:
            if _cell_count(line) != cells:
                header, cells = line, _cell_count(line)
    return headers


def _date_instruction_for(text: str) -> str:
    from .validate.dates import _document_date_convention

    convention = _document_date_convention(text)
    if convention == "dmy":
        return (
            "IMPORTANT: This document uses DMY (Day/Month/Year) date format, judging by its "
            "unambiguous dates or its decimal-comma amounts (e.g. DD/MM/YYYY). Interpret ALL ambiguous numeric dates "
            "(such as 11/02/2019 -> February 11, 2019) strictly as Day/Month/Year. "
            "Never mix conventions within one document."
        )
    if convention == "mdy":
        return (
            "IMPORTANT: This document uses MDY (Month/Day/Year) date format based on "
            "unambiguous dates (e.g. MM/DD/YYYY). Interpret ALL ambiguous numeric dates "
            "strictly as Month/Day/Year. Never mix conventions within one document."
        )
    return (
        "Interpret every ambiguous numeric date under a single consistent convention: "
        "prefer the one under which each date in the document is calendar-valid, and "
        "never mix conventions within one document."
    )


def _read_chunk(prompt: str, schema: dict, max_retries: int) -> tuple[dict | None, int]:
    """One chunk's answer, None if it could not be had, and the attempts it
    took. Raises LLMRequestError when the provider would refuse any chunk."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return chat_json(prompt, schema=schema), attempt
        except Exception as exc:
            if isinstance(exc, LLMRequestError) and not exc.about_this_prompt:
                raise
            if not _ask_again(exc, attempt, max_retries):
                return None, attempt


def extract_pages(
    pages: list[str],
    model_cls: type[BaseModel],
    *,
    max_retries: int | None = None,
) -> tuple[BaseModel | None, int]:
    """Extract all pages, chunking and merging when the source exceeds context."""
    max_retries = config.MAX_EXTRACT_RETRIES if max_retries is None else max_retries
    schema = _requested_schema(model_cls)
    chunks = _page_chunks(pages, max(1000, config.EXTRACT_CHUNK_CHARS)) or [""]

    if len(chunks) == 1:
        full_text = chunks[0]
        prompt = _EXTRACT_PROMPT.format(
            schema=json.dumps(schema, ensure_ascii=False),
            text=full_text,
            date_instruction=_date_instruction_for(full_text),
        )
        return _validated_call(prompt, full_text, model_cls, max_retries=max_retries, schema=schema)

    partial_schema = _partial_schema(schema)
    candidates: list[dict] = []
    attempts = 0
    for chunk, header in zip(chunks, _table_headers(chunks), strict=True):
        prompt = _PARTIAL_PROMPT.format(
            schema=json.dumps(partial_schema, ensure_ascii=False), text=chunk,
            table_note=_TABLE_NOTE.format(header=header) if header else "",
        )
        try:
            candidate, tries = _read_chunk(prompt, partial_schema, max_retries)
        except LLMRequestError as exc:
            log.warning("extraction stopped: the provider does not answer",
                        extra={"chunks": len(chunks), "status": exc.status})
            return None, attempts + 1
        attempts += tries
        candidates.append({"unread_source": chunk} if candidate is None else {"candidate": candidate})

    instance, merge_attempts = _merge(candidates, model_cls, schema, max_retries=max_retries)
    return instance, attempts + merge_attempts


def _merge(
    candidates: list[dict], model_cls: type[BaseModel], schema: dict, *, max_retries: int
) -> tuple[BaseModel | None, int]:
    """One document from the chunks' answers, and the model calls it took."""
    read = [c["candidate"] for c in candidates if isinstance(c.get("candidate"), dict)]
    if len(read) < len(candidates):  # some chunk was not read: the model needs its source
        text = json.dumps(candidates, ensure_ascii=False)
        prompt = _MERGE_PROMPT.format(schema=json.dumps(schema, ensure_ascii=False), candidates=text)
        return _validated_call(prompt, text, model_cls, max_retries=max_retries, schema=schema)

    joined = chunk_merge.join(read, schema)
    if not joined.conflicts:
        try:
            return model_cls.model_validate(joined.document), 0
        except ValidationError as exc:
            log.info("chunks do not add up to a document", extra={"fields": [str(e["loc"]) for e in exc.errors()]})
    text = json.dumps([{"candidate": chunk_merge.without_lists(c, schema)} for c in read], ensure_ascii=False)
    narrow = chunk_merge.schema_without_lists(schema)
    prompt = _MERGE_PROMPT.format(schema=json.dumps(narrow, ensure_ascii=False), candidates=text)
    return _validated_call(
        prompt, text, model_cls, max_retries=max_retries, schema=narrow,
        complete=lambda merged: joined.complete(merged, read),
    )
