"""Every value the document states must be printed somewhere on its pages.

Amounts, key fields and identifiers have checks of their own. What was left is
the optional rest — an order number, a payment reference, a phone number, the
payment terms. Nothing adds up to them, so a model could invent one unnoticed.
The whole text is searched, not a cited line: optional fields often come
without a citation. Fields a model is meant to infer are left out.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from datetime import date, datetime
from difflib import get_close_matches
from functools import cached_property

from pydantic import BaseModel

from ..catalog.models import Contract, Invoice
from ..page_evidence import _IDENTIFIER_KINDS, _printed, _values
from ..schemas import ValidationIssue
from .dates import _convention_from_dates, _dates_in, _loosely_printed
from .text import _alnum

# Classified, normalised or summarised by the model, not copied from the page.
_INFERRED = frozenset(
    {"country_code", "merchant_country", "currency", "scheme", "electronic_address_scheme", "kind",
     "expense_category", "unit_of_measure", "risk_factors", "key_obligations"}
)
# Values that point at another document or a payment: one wrong character
# points somewhere else, so they must be printed exactly.
_REFERENCES = frozenset({"number", "reference", "payment_reference", "buyer_reference", "bic"})
_MARKER_RE = re.compile(r"^\[(?:PAGE|TABLE|COLUMN) [^\]\n]*\]$", re.MULTILINE)
_WORD_RE = re.compile(r"\w+")
# How many of a text's words the page must print, and how close a misread one
# may be: OCR breaks and garbles words the model then spells correctly.
_WORDS_PRINTED = 0.7
_WORD_MATCH = 0.75


def _plain(text: str) -> str:
    """Lowercase, without accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


class _PageText:
    """The document's text as each kind of value is looked up in it."""

    def __init__(self, raw_text: str):
        self.text = _MARKER_RE.sub("", raw_text)
        self.lowered = self.text.casefold()
        self.order = _convention_from_dates(self.text)
        self.dates = _dates_in(self.text, self.order) or set()

    @cached_property
    def glued(self) -> str:
        return _alnum(self.text)

    @cached_property
    def words(self) -> frozenset[str]:
        return frozenset(_WORD_RE.findall(_plain(self.text)))

    def prints_reference(self, value: str) -> bool:
        compact = _alnum(value)
        return not compact or _printed(compact, self.lowered)

    def prints_text(self, value: str) -> bool:
        if _alnum(value) in self.glued:
            return True
        words = _WORD_RE.findall(_plain(value))
        found = sum(word in self.words or self._misread(word) for word in words)
        return found >= _WORDS_PRINTED * len(words)

    def _misread(self, word: str) -> bool:
        return not word.isdigit() and bool(get_close_matches(word, self.words, n=1, cutoff=_WORD_MATCH))

    def prints_date(self, day: date) -> bool:
        return day in self.dates or _loosely_printed(day, self.text)


def _leaf(path: str) -> str:
    return re.sub(r"\[\d+\]$", "", path.rsplit(".", 1)[-1])


def _unprinted_dates(document: BaseModel, page: _PageText) -> Iterator[tuple[str, date, bool]]:
    """(path, date, whether it must be printed) of dates the page does not show.

    A contract spells its dates out or derives them, and the rows of a
    statement often leave the year out: neither is an error.
    """
    locations = getattr(document, "field_locations", None) or {}
    for path, value, _ in _values(document):
        if not isinstance(value, date) or path == "due_date":  # a due date may follow from the terms
            continue
        day = value.date() if isinstance(value, datetime) else value
        if page.prints_date(day):
            continue
        location = locations.get(path)
        if location is not None and _dates_in(location.quote, page.order) is not None:
            continue  # compared with the cited line's own date
        in_row = "[" in path and not path.startswith("references[")
        yield path, day, not (in_row or isinstance(document, Contract))


def check_support(document: BaseModel, raw_text: str) -> list[ValidationIssue]:
    """References and dates that are not printed are errors, other text is a
    warning. A custom schema may infer any of its fields: only warnings."""
    page = _PageText(raw_text)
    builtin = type(document).__module__ == Invoice.__module__
    issues: list[ValidationIssue] = []

    def report(path: str, shown: str, must: bool) -> None:
        issues.append(ValidationIssue(
            field=path, message=f"{shown} is not printed anywhere in the document",
            severity="error" if must and builtin else "warning",
        ))

    for path, value, kind in _values(document):
        leaf = _leaf(path)
        if not isinstance(value, str) or not value.strip() or leaf in _INFERRED or kind in _IDENTIFIER_KINDS:
            continue
        exact = leaf in _REFERENCES or leaf.endswith("_number")
        if not (page.prints_reference(value) if exact else page.prints_text(value)):
            report(path, repr(value if len(value) <= 80 else value[:77] + "..."), exact)
    for path, day, must in _unprinted_dates(document, page):
        report(path, day.isoformat(), must)
    return issues
