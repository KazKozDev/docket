"""Corrections to the labels of the Portuguese receipts.

The dataset's fields were typed by hand and some are wrong: one VAT rate of
two, a card terminal's id for a receipt number, a digit misread. Where a saved
result and its label disagreed, the photo was read again, and
`accuracy/pt_receipts_corrections.json` holds what it prints, with the old
value and the reason. `also_printed` lists other forms of a value on the same
slip, such as the company's legal name under the shop sign; any of them counts
as right.
"""
from __future__ import annotations

import json
from pathlib import Path

CORRECTIONS: dict[str, dict] = json.loads(
    (Path(__file__).resolve().parent / "accuracy" / "pt_receipts_corrections.json").read_text(encoding="utf-8"))


def corrected(name: str, label: dict) -> dict:
    """The label with its corrections. A field corrected to null is dropped:
    the slip does not print it. Raises when the source label has changed."""
    entry = CORRECTIONS.get(name, {})
    changes = entry.get("corrected", {})
    stale = [field for field, change in changes.items() if label.get(field) != change["was"]]
    if stale:
        raise ValueError(f"{name}: the label of {', '.join(stale)} is not the one that was corrected")
    fields = {**label, **{field: change["is"] for field, change in changes.items()}}
    also = {"_also": entry["also_printed"]} if "also_printed" in entry else {}
    return {field: value for field, value in fields.items() if value is not None} | also
