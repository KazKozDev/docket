"""A second, independent OCR reading against the one the values came from."""
from __future__ import annotations

import re

from ..schemas import ValidationIssue
from .citations import _citations_of
from .numbers import _amounts_on_line, _isclose
from .text import _normalize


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
