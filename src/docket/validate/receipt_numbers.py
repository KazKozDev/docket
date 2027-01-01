"""A receipt with two tax numbers: the one in the heading is the merchant's.

A Portuguese till slip shows the merchant's number in its heading and the
customer's further down, often both as plain "NIF". Both are real numbers with
right check digits, so only their place tells them apart. The heading ends
where the date or the receipt number is printed: a shop that keeps its own
number for the footer has the customer's first, but below that line.
"""
from __future__ import annotations

import re

from .. import checksums
from ..catalog.models import Receipt
from ..schemas import ValidationIssue
from .roles import _TRADE, _printed_roles, _shows_name, _shows_number

# "NIF: 503513709", "Cont: 503 513 709", "N. Contrib.: PT503513709"
_LABELLED_NUMBER_RE = re.compile(
    r"\b(?:nif|n\.i\.f|nipc|cont(?:r(?:ib(?:uinte)?)?)?)\b[^\d\n]{0,12}?(?:PT\s?)?(\d{3}[ .]?\d{3}[ .]?\d{3})(?!\d)",
    re.IGNORECASE)
# What a receipt prints once its heading is over.
_BODY_STARTS = ("transaction_date", "receipt_number")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _heading(receipt: Receipt, raw_text: str) -> str:
    """From the merchant's name to the cited date or receipt number; empty
    when either end is not found."""
    lines = raw_text.splitlines()
    shows_name = _shows_name(receipt.merchant_name)
    start = next((n for n, line in enumerate(lines) if shows_name(line)), None)
    cited = [receipt.field_locations.get(field) for field in _BODY_STARTS]
    quotes = [cite.quote.strip().splitlines()[0] for cite in cited if cite and cite.quote.strip()]
    if start is None or not quotes:
        return ""
    end = next((n for n, line in enumerate(lines) if n > start and any(quote in line for quote in quotes)), start)
    return "\n".join(lines[start:end])


def _tax_numbers(text: str, raw_text: str) -> list[str]:
    """The valid labelled numbers in the text, in order, without those the
    page itself gives to the customer."""
    found = [_digits(match[1]) for match in _LABELLED_NUMBER_RE.finditer(text)]
    return [number for number in found if checksums.validate_vat(f"PT{number}")
            and _printed_roles(raw_text, _shows_number(number), _TRADE) != {"buyer"}]


def check_merchant_number(receipt: Receipt, raw_text: str | None) -> list[ValidationIssue]:
    chosen = _digits(receipt.merchant_tax_id or "")
    if not chosen or not raw_text:
        return []
    numbers = _tax_numbers(_heading(receipt, raw_text), raw_text)
    if not numbers or numbers[0] == chosen or chosen not in _tax_numbers(raw_text, raw_text):
        return []
    return [ValidationIssue(field="merchant_tax_id", message=(
        f"{receipt.merchant_tax_id!r} is not the first tax number in the receipt's heading, "
        f"{numbers[0]!r} is — it may be the customer's"))]
