"""The accuracy gate itself: planted mistakes are what they claim to be, and a
check that stops working shows up as a difference from the baseline."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))

import check_accuracy
from planted_errors import MISTAKES

RUN = "golden"


@pytest.fixture(scope="module")
def expected():
    return check_accuracy.labels()


@pytest.fixture(scope="module")
def baseline():
    return json.loads(check_accuracy.BASELINE.read_text(encoding="utf-8"))


def _differences(baseline, expected):
    checks = {**baseline["checks"], RUN: check_accuracy.measure_run(RUN, expected)}
    return check_accuracy.differences(baseline, {"checks": checks})


def test_the_golden_run_matches_its_baseline(baseline, expected):
    assert _differences(baseline, expected) == []


@pytest.mark.parametrize("check, kind", [
    ("check_roles", "parties swapped"),
    ("check_support", "order number invented"),
    ("check_lost_rows", "all rows lost"),
    ("check_second_reading", "misread"),
])
def test_a_check_that_stops_working_is_noticed(baseline, expected, monkeypatch, check, kind):
    monkeypatch.setattr(f"docket.validate.{check}", lambda *args, **kwargs: [])
    found = _differences(baseline, expected)
    assert any(line.startswith("+") and "missed" in line and kind in line for line in found), found


def test_an_improvement_has_to_be_recorded_too(baseline, expected):
    worse = json.loads(json.dumps(baseline))
    worse["checks"][RUN]["wrong_but_passed"]["receipt_scan.png"] = ["total_amount"]
    assert _differences(worse, expected) == [
        "- golden / wrong_but_passed / receipt_scan.png: ['total_amount'] -> None"]


def test_a_worse_reading_of_the_scans_is_noticed(baseline):
    ocr = baseline["ocr"]
    slightly, much = ({**ocr, "word_f1": ocr["word_f1"] - loss} for loss in (0.01, 0.05))
    checks = baseline["checks"]
    assert check_accuracy.differences(baseline, {"checks": checks, "ocr": slightly}) == []
    assert len(check_accuracy.differences(baseline, {"checks": checks, "ocr": much})) == 1


def test_every_planted_mistake_changes_the_document_and_leaves_the_original(expected):
    planted = set()
    for saved in check_accuracy.saved_results(RUN, expected):
        document = saved.document
        before = json.dumps(document)
        for kind, mistake in MISTAKES.items():
            change = mistake(document, saved.pages, saved.spec)
            if change is not None:
                planted.add(kind)
                assert change.document != document, (saved.name, kind)
        assert json.dumps(document) == before
    assert planted >= set(MISTAKES) - {"tax numbers swapped"}
