"""A party's name taken from the other party's column.

Where the seller's contact details stand beside the buyer's address, the text
of the page runs the two columns together line by line, and a contact person of
the seller can pass for the buyer. The word boxes still tell them apart: the
name stands between the other party's details and nowhere near its own address.
"""
from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from ..layout.locate import locate_all
from ..layout.models import BoundingBox, PageLayout
from ..schemas import ValidationIssue
from .text import value_at

_PARTY_PAIRS = (("seller", "buyer"), ("buyer", "seller"), ("supplier", "buyer"), ("buyer", "supplier"))
_ADDRESS = ("address.street", "address.postal_code")
_DETAILS = ("name", *_ADDRESS, "email", "phone")
_EXACT = 1.0


def _boxes(document: BaseModel, party: str, fields: Sequence[str], page: PageLayout) -> list[BoundingBox]:
    """Where the page prints these fields of a party, word for word."""
    values = [value_at(document, f"{party}.{field}") for field in fields]
    return [hit.bbox for value in values if isinstance(value, str)
            for hit in locate_all(value, page) if hit.match_score == _EXACT]


def _same_column(a: BoundingBox, b: BoundingBox) -> bool:
    return min(a.x1, b.x1) > max(a.x0, b.x0)


def _same_line(a: BoundingBox, b: BoundingBox) -> bool:
    return min(a.y1, b.y1) > max(a.y0, b.y0)


def _stands_among(name: BoundingBox, details: list[BoundingBox]) -> bool:
    column = [box for box in details if _same_column(name, box)]
    return any(box.y1 <= name.y0 for box in column) and any(box.y0 >= name.y1 for box in column)


def _is_misplaced(document: BaseModel, party: str, other: str, pages: Sequence[PageLayout]) -> bool:
    """Every print of the name is among the other party's details and away
    from the party's own address. An address that is not found proves nothing."""
    found = False
    for page in pages:
        names = _boxes(document, party, ("name",), page)
        if not names:
            continue
        address = _boxes(document, party, _ADDRESS, page)
        details = _boxes(document, other, _DETAILS, page)
        if not address or not all(_stands_among(name, details) for name in names):
            return False
        if any(_same_column(name, box) or _same_line(name, box) for name in names for box in address):
            return False
        found = True
    return found


def check_party_columns(document: BaseModel, pages: Sequence[PageLayout]) -> list[ValidationIssue]:
    return [
        ValidationIssue(field=f"{party}.name", message=(
            f"{value_at(document, f'{party}.name')!r} is printed in the column of the {other}'s details, "
            f"apart from the {party}'s address — it may be a contact of the {other}"))
        for party, other in _PARTY_PAIRS if _is_misplaced(document, party, other, pages)
    ]
