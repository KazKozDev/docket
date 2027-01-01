"""Corrections to the hand-typed labels of the Portuguese receipts."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))

from pt_labels import CORRECTIONS, corrected

LABELS = json.loads((ROOT / "eval" / "accuracy" / "labels.json").read_text(encoding="utf-8"))
RECEIPT, TERMINAL_SLIP = "pt_20210428_180758", "pt_20210318_114507"


def test_a_wrong_value_is_replaced_and_the_rest_kept():
    label = LABELS[RECEIPT]
    fixed = corrected(RECEIPT, label)
    assert (label["tax_amount"], fixed["tax_amount"]) == (0.02, 0.63)
    assert {**fixed, "tax_amount": 0.02} == label


def test_a_value_the_slip_does_not_print_is_not_graded():
    assert "receipt_number" not in corrected(TERMINAL_SLIP, LABELS[TERMINAL_SLIP])


def test_other_printed_names_are_added():
    fixed = corrected("pt_20210428_183255", LABELS["pt_20210428_183255"])
    assert fixed["_also"] == {"merchant_name": ["LELIMEL-MATERIAIS DE CONSTRUÇÃO,LDA"]}


def test_a_document_without_corrections_is_unchanged():
    assert corrected("invoice_de", {"total_amount": 1.0}) == {"total_amount": 1.0}


def test_a_changed_source_label_is_reported():
    with pytest.raises(ValueError, match="tax_amount"):
        corrected(RECEIPT, {**LABELS[RECEIPT], "tax_amount": 5.0})


def test_every_correction_fits_its_label():
    assert set(CORRECTIONS) <= set(LABELS)
    for name in CORRECTIONS:
        corrected(name, LABELS[name])
