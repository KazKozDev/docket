"""Mistakes to plant in a right extraction, to see which of them the checks
catch. Each returns the changed document, or None where it does not apply."""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from docket.catalog import SchemaSpec

_PARTIES = (("seller", "buyer"), ("supplier", "buyer"))
_NUMBER_FIELDS = ("invoice_number", "credit_note_number", "receipt_number", "merchant_tax_id")
_TOTAL_FIELDS = ("total_amount", "closing_balance")


@dataclass(frozen=True)
class Planted:
    document: dict
    pages: list[str]
    # What a second OCR engine would read; None when there is no second reading.
    second_readings: list[str] | None = None


Mistake = Callable[[dict, list[str], SchemaSpec], "Planted | None"]


def _without_rows(document: dict, spec: SchemaSpec, kept: int) -> dict:
    path = spec.line_items.path  # type: ignore[union-attr]
    row = re.compile(rf"{re.escape(path)}\[(\d+)\]")
    cites = {k: v for k, v in document["field_locations"].items()
             if not (m := row.match(k)) or int(m[1]) < kept}
    return {**document, path: document[path][:kept], "field_locations": cites}


def _lose_rows(keep: Callable[[int], int]) -> Mistake:
    def mistake(document: dict, pages: list[str], spec: SchemaSpec) -> Planted | None:
        rows = (document.get(spec.line_items.path) or []) if spec.line_items else []
        return Planted(_without_rows(document, spec, keep(len(rows))), pages) if len(rows) > 1 else None

    return mistake


def _swapped_paths(cites: dict, first: str, second: str, suffix: str = "") -> dict:
    other = {first: second, second: first}
    path = re.compile(rf"({first}|{second})(?={re.escape(suffix)}|$)" if suffix else rf"({first}|{second})(?=\.|$)")
    return {path.sub(lambda m: other[m[1]], k, count=1) if path.match(k) else k: v for k, v in cites.items()}


def _swap_parties(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    for a, b in (*_PARTIES, ("shipper_name", "consignee_name")):
        if document.get(a) and document.get(b):
            cites = _swapped_paths(document["field_locations"], a, b)
            return Planted({**document, a: document[b], b: document[a], "field_locations": cites}, pages)
    return None


def _swap_tax_ids(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    for a, b in _PARTIES:
        first, second = document.get(a) or {}, document.get(b) or {}
        if first.get("tax_ids") and second.get("tax_ids"):
            changed = copy.deepcopy(document)
            changed[a]["tax_ids"], changed[b]["tax_ids"] = second["tax_ids"], first["tax_ids"]
            changed["field_locations"] = _swapped_paths(document["field_locations"], a, b, ".tax_ids")
            return Planted(changed, pages)
    return None


def _invent_order_number(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    if "references" not in document:
        return None
    invented = [*(document["references"] or []), {"kind": "purchase_order", "number": "PO-778812"}]
    return Planted({**document, "references": invented}, pages)


def _invent_payment_reference(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    return Planted({**document, "payment_reference": "RF18 5390 0754"}, pages) if "payment_reference" in document else None


def _change_total(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    """The model copied one digit of the total wrong; the page is as it was."""
    field = next((f for f in _TOTAL_FIELDS if document.get(f)), None)
    return Planted({**document, field: round(document[field] + 1, 2)}, pages) if field else None


def _misread(document: dict, pages: list[str], printed: str, wrong: str) -> Planted:
    """OCR read one digit wrong: the page text, the quote and the value agree."""
    changed = json.loads(json.dumps(document, ensure_ascii=False).replace(printed, wrong))
    return Planted(changed, [p.replace(printed, wrong) for p in pages], second_readings=pages)


def _misread_number(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    text = "\n".join(pages)
    for field in _NUMBER_FIELDS:
        value = document.get(field)
        digits = [i for i, c in enumerate(value or "") if c.isdigit()]
        if len(digits) < 4 or value not in text or not value.isascii() or '"' in value:
            continue
        at = digits[-2]
        return _misread(document, pages, value, f"{value[:at]}{(int(value[at]) + 3) % 10}{value[at + 1:]}")
    return None


def _misread_total(document: dict, pages: list[str], _spec: SchemaSpec) -> Planted | None:
    field = next((f for f in _TOTAL_FIELDS if document.get(f)), None)
    if field is None:
        return None
    value = float(document[field])
    text = "\n".join(pages)
    for point in ".,":
        printed = f"{value:.2f}".replace(".", point)
        if value < 1000 and re.search(rf"(?<![\d.,]){re.escape(printed)}(?!\d)", text):
            wrong = f"{int(printed[0]) % 9 + 1}{printed[1:]}"
            planted = _misread(document, pages, printed, wrong)
            amount = float(wrong.replace(",", "."))
            same = {f: amount for f in _TOTAL_FIELDS if document.get(f) == value}
            return Planted({**planted.document, **same}, planted.pages, planted.second_readings)
    return None


MISTAKES: dict[str, Mistake] = {
    "last row lost": _lose_rows(lambda count: count - 1),
    "all rows lost": _lose_rows(lambda count: 0),
    "parties swapped": _swap_parties,
    "tax numbers swapped": _swap_tax_ids,
    "order number invented": _invent_order_number,
    "payment reference invented": _invent_payment_reference,
    "total changed": _change_total,
    "digit of a number misread, second reading on": _misread_number,
    "digit of the total misread, second reading on": _misread_total,
}
