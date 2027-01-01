"""A second, independent OCR reading against the one the values came from."""
from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel

from .. import checksums
from ..page_evidence import _IDENTIFIER_KINDS, _values
from ..schemas import ValidationIssue
from .citations import _citations_of
from .dates import _convention_from_dates, _dates_in
from .numbers import _amounts_on_line, _isclose
from .support import _REFERENCES
from .text import _alnum, _normalize


def _digit_signature(value: float) -> str:
    """The digits of a number with the decimal point's position discarded.

    Tesseract loses decimal separators routinely — 7.75 came back as 775.00,
    5.00 as 500, 15.00 as 1500 — so a disagreement that only moves the point
    is the witness being unreliable, not the transcript being altered. A
    changed *digit* is the thing worth reporting: 450.00 against 480.00
    survives this comparison, 7.75 against 775.00 does not.
    """
    digits = f"{value:.4f}".replace(".", "").lstrip("0").rstrip("0")
    return digits or "0"


def _label_of(line: str) -> str:
    """A line with its numbers removed — "Sales Tax 6.25% 9.06" -> "sales tax".

    What's left is the document's own wording for the field, which is what
    two transcripts of the same page can be anchored on without anyone
    having to supply a vocabulary.
    """
    without_numbers = re.sub(r"[\d.,%$€£]+", " ", line)
    return _normalize(without_numbers)


def _check_witness_contradicts(
    document, witness_pages: list[str | None] | None, fields: list[tuple[str, float]]
) -> list[ValidationIssue]:
    """Flag a number only when an independent reading of the same line
    disagrees with it.

    An earlier version required every extracted number to appear somewhere
    in a confidence-filtered Tesseract reading, and flagged the ones that
    didn't. That is absence of evidence read as evidence of error, and on a
    clean invoice it accused nine correct fields at once: the witness list
    held zip codes, a street number and fragments of dates, while "5.00" and
    "15.00" had come back as 500 and 1500 with the decimal point dropped. A
    sparse, noisy witness cannot confirm anything — but it can still
    contradict.

    So the anchor is the cited line's own wording. Strip the numbers from
    the line the extraction cited, find a line in the witness transcript
    whose wording matches exactly, and compare only there. A witness that
    never read that region stays silent, which is the honest answer.
    """
    issues: list[ValidationIssue] = []
    citations = _citations_of(document)
    witness_lines = [
        line
        for page in witness_pages or []
        if page
        for line in page.splitlines()
        if line.strip()
    ]
    if not witness_lines:
        return issues

    by_label: dict[str, list[float]] = {}
    for line in witness_lines:
        label = _label_of(line)
        if label:
            by_label.setdefault(label, []).extend(_amounts_on_line(line))

    for field, value in fields:
        cited = citations.get(field)
        if not cited:
            continue
        label = _label_of(cited)
        # A label needs enough words to identify a row; "1" or "$" does not.
        if len(label) < 3:
            continue
        witnessed = by_label.get(label)
        if not witnessed:
            continue
        if any(_isclose(value, n, tol=0.02) for n in witnessed):
            continue
        # Same digits, different decimal placement: that's the witness's own
        # known weakness, not evidence the value was altered.
        if any(_digit_signature(value) == _digit_signature(n) for n in witnessed):
            continue
        is_verified_arithmetic = False
        if field == "total_amount" and hasattr(document, "subtotal") and hasattr(document, "tax_amount"):
            sub = getattr(document, "subtotal", 0.0) or 0.0
            tax = getattr(document, "tax_amount", 0.0) or 0.0
            ship = getattr(document, "shipping_amount", 0.0) or 0.0
            disc = getattr(document, "discount_amount", 0.0) or 0.0
            items_sum = sum(
                getattr(li, "total", 0.0) for li in getattr(document, "line_items", [])
            )
            if _isclose(sub + tax + ship - disc, value) and (
                not getattr(document, "line_items", None) or _isclose(items_sum, sub)
            ):
                is_verified_arithmetic = True
        if "[" in field:
            # An item value contradicted by a garbled witness on a degraded
            # page is a warning, not a blocker, when the rows close their own
            # arithmetic: the items sum to the document's stated subtotal
            # (under either coupon layout).
            sub = getattr(document, "subtotal", None)
            items = getattr(document, "line_items", None) or getattr(document, "items", None) or []
            if sub:
                items_sum = sum(getattr(li, "total", getattr(li, "price", 0.0)) for li in items)
                discount = getattr(document, "discount_amount", 0.0) or 0.0
                if _isclose(items_sum, sub) or (discount and _isclose(items_sum, sub + discount)):
                    is_verified_arithmetic = True

        severity = "warning" if is_verified_arithmetic else "error"
        issues.append(
            ValidationIssue(
                field=field,
                message=(
                    f"an independent OCR reading of {label!r} gives "
                    f"{', '.join(f'{n:.2f}' for n in witnessed)}, but {field}={value:.2f} — "
                    f"the transcripts disagree; check against the original page"
                ),
                severity=severity,
            )
        )
    return issues


# One misread digit in a short number, two in a long one.
_DIGITS_PER_MISREAD = 8
_MIN_DIGITS = 4
# From this length on, a number that lost digits is still recognised as itself.
_LONG_NUMBER = 12
_DIGITS_PER_EDIT = 4
# "FS 102/272769": a misread in the document type must not hide one in the number.
_TYPE_PREFIX_RE = re.compile(r"^[A-Z]{2,3}\s+(?=\S*\d)")


def _misread_as(number: str, text: str, page: str) -> str | None:
    """What `text` prints in place of the number: as long, and different only
    in a digit or two. A number the page itself prints is another number."""
    allowed = max(1, len(number) // _DIGITS_PER_MISREAD)
    own = _alnum(page)
    for cell in re.split(r"[|\n]", text):
        glued = _alnum(cell)
        for start in range(len(glued) - len(number) + 1):
            window = glued[start : start + len(number)]
            differing = [(a, b) for a, b in zip(number, window, strict=True) if a != b]
            if differing and len(differing) <= allowed and all(a.isdigit() and b.isdigit() for a, b in differing) \
                    and window not in own:
                return window
    return None


def _closest_digits(digits: str, text: str) -> tuple[int, str]:
    """The stretch of `text` nearest to the digits, and how many were lost,
    added or changed between the two."""
    row = [(0, start) for start in range(len(text) + 1)]  # edits so far, where the stretch starts
    for count, digit in enumerate(digits, 1):
        below = [(count, 0)]
        for n, other in enumerate(text):
            below.append(min((row[n][0] + (digit != other), row[n][1]), (row[n + 1][0] + 1, row[n + 1][1]),
                             (below[n][0] + 1, below[n][1])))
        row = below
    edits, start, end = min((edits, start, end) for end, (edits, start) in enumerate(row))
    return edits, text[start:end]


def _garbled_as(number: str, text: str, page: str) -> str | None:
    """What `text` prints in place of a long number that lost or gained
    digits. A number this long has no near neighbour by chance."""
    digits = re.sub(r"\D", "", number)
    if len(digits) < _LONG_NUMBER:
        return None
    lines = [re.sub(r"\D", "", cell) for cell in re.split(r"[|\n]", text)]
    edits, read = min(_closest_digits(digits, line) for line in lines)
    printed = any(read in re.sub(r"\D", "", line) for line in page.splitlines())
    return read if 0 < edits <= len(digits) // _DIGITS_PER_EDIT and not printed else None


def _date_misread_as(day: date, text: str, page: str) -> date | None:
    """A date `text` prints that differs in the day, the month or the year
    alone, and that the page does not print."""
    read, own = (_dates_in(t, _convention_from_dates(t)) or set() for t in (text, page))
    if day in read:
        return None
    return next((other for other in sorted(read - own) if sum(
        a != b for a, b in zip((day.year, day.month, day.day), (other.year, other.month, other.day), strict=True)) == 1), None)


def _amount_misread_as(amount: float, text: str, page: str) -> float | None:
    """An amount `text` prints that differs from this one in a single digit
    and that the page does not print. Lines are not compared: two engines
    split one table row differently."""
    read, own = (_amounts_on_line(t) for t in (text, page))
    if any(_digit_signature(amount) == _digit_signature(other) for other in read):
        return None
    digits = f"{abs(amount):.2f}"
    for other in dict.fromkeys(read):
        shown = f"{abs(other):.2f}"
        if len(shown) == len(digits) and sum(a != b for a, b in zip(digits, shown, strict=True)) == 1 \
                and not any(_isclose(abs(other), abs(n)) for n in own):
            return other
    return None


def _checked_by_digits(value: str) -> bool:
    return checksums.validate_iban(value) or checksums.validate_vat(value) is True


def _disagreement(field: str, stated: str, read: str) -> ValidationIssue:
    return ValidationIssue(field=field, message=f"a second OCR reading of the page gives {read}, but {field} is "
                                                f"{stated} — check against the original page")


def check_second_reading(document: BaseModel, raw_text: str, readings: list[str | None]) -> list[ValidationIssue]:
    """Amounts, numbers and dates the second engine read differently.

    Only the configured second engine is asked. A reading that was rejected
    for its quality misreads digits itself: on photographed receipts it
    contradicted eleven values, ten of them right.
    """
    text = "\n".join(reading for reading in readings if reading)
    if not text:
        return []
    cited = _citations_of(document)
    issues: list[ValidationIssue] = []
    for path, value, kind in _values(document):
        if isinstance(value, date) and "[" not in path:
            if other := _date_misread_as(value, text, raw_text):
                issues.append(_disagreement(path, value.isoformat(), other.isoformat()))
            continue
        if isinstance(value, float):
            if value and path in cited and (amount := _amount_misread_as(value, text, raw_text)) is not None:
                issues.append(_disagreement(path, f"{value:.2f}", f"{amount:.2f}"))
            continue
        leaf = path.rsplit(".", 1)[-1]
        if not isinstance(value, str) or not (kind in _IDENTIFIER_KINDS or leaf in _REFERENCES or leaf.endswith("_number")):
            continue
        number = _alnum(_TYPE_PREFIX_RE.sub("", value))
        if sum(c.isdigit() for c in number) < _MIN_DIGITS or number in _alnum(text) or _checked_by_digits(value):
            continue
        if misread := _misread_as(number, text, raw_text) or _garbled_as(number, text, raw_text):
            issues.append(_disagreement(path, repr(value), repr(misread)))
    return issues


def _unconfirmed_vlm_issue() -> ValidationIssue:
    # The vision model can invent digits when reconciling. With no
    # confident OCR reading backing
    # any number, self-consistent output proves nothing — one review issue,
    # not one per field, and no value is rewritten.
    return ValidationIssue(
        field="*",
        message=(
            "VLM-transcribed values have no confident OCR support — "
            "verify key figures against the original page"
        ),
        # A warning, not an error: it names no specific fault, so on its own
        # it shouldn't queue a correct extraction for a human. It states the
        # epistemic position — nothing here was independently read — and
        # leaves the routing to checks that can point at something.
        severity="warning",
    )
