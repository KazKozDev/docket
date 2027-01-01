import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))

from metrics import (
    error_breakdown,
    field_accuracy,
    field_precision_recall_f1,
    review_safety_metrics,
    validation_detection_metrics,
)


def test_all_fields_match():
    correct, total, mismatches = field_accuracy(
        {"a": 1, "b": "Hello"}, {"a": 1, "b": "hello"}
    )
    assert (correct, total, mismatches) == (2, 2, [])


def test_float_tolerance():
    correct, total, _ = field_accuracy({"total": 10.004}, {"total": 10.0})
    assert (correct, total) == (1, 1)


def test_another_printed_value_counts_as_right():
    expected = {"merchant_name": "galp", "_also": {"merchant_name": ["Petrosalsa,Lda."]}}
    for name, right in (("galp", 1), ("PETROSALSA, LDA", 1), ("Repsol", 0)):
        assert field_accuracy({"merchant_name": name}, expected)[:2] == (right, 1)
        assert field_precision_recall_f1([({"merchant_name": name}, expected)])["_micro"]["f1"] == right


def test_mismatch_is_reported():
    correct, total, mismatches = field_accuracy({"a": 1}, {"a": 2})
    assert (correct, total, mismatches) == (0, 1, ["a"])


def test_none_extracted_fails_everything():
    correct, total, mismatches = field_accuracy(None, {"a": 1, "b": 2})
    assert (correct, total, mismatches) == (0, 2, ["a", "b"])


def test_metadata_keys_are_not_graded():
    correct, total, _ = field_accuracy(
        {"a": 1}, {"a": 1, "_expect_validation_error_field": "x"}
    )
    assert (correct, total) == (1, 1)


def test_prf_all_correct_is_perfect():
    rows = [({"a": 1, "b": "x"}, {"a": 1, "b": "x"})]
    result = field_precision_recall_f1(rows)
    assert result["a"] == {"precision": 1.0, "recall": 1.0, "f1": 1.0, "support": 1}
    assert result["_micro"]["f1"] == 1.0


def test_prf_wrong_value_hits_precision_and_recall():
    rows = [({"a": 2}, {"a": 1})]
    result = field_precision_recall_f1(rows)
    assert result["a"] == {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 1}


def test_prf_missing_value_only_hits_recall():
    rows = [(None, {"a": 1})]
    result = field_precision_recall_f1(rows)
    # no FP was produced (nothing was output), so precision is undefined -> 0.0,
    # but recall is meaningfully 0 (the one expected value was never found)
    assert result["a"]["recall"] == 0.0
    assert result["a"]["support"] == 1


def test_prf_aggregates_across_documents():
    rows = [({"a": 1}, {"a": 1}), ({"a": 2}, {"a": 1})]
    result = field_precision_recall_f1(rows)
    assert result["a"]["support"] == 2
    assert result["a"]["precision"] == 0.5


def test_review_safety_counts_incorrect_documents_that_escape_review():
    rows = [
        {"classification_ok": True, "mismatches": [], "needs_review": False},
        {"classification_ok": False, "mismatches": [], "needs_review": False},
        {"classification_ok": True, "mismatches": ["total"], "needs_review": True},
    ]
    assert review_safety_metrics(rows) == {
        "incorrect_documents": 2,
        "incorrect_without_review": 1,
        "unsafe_pass_rate": 0.5,
    }


def test_validation_metrics_penalize_false_alarms():
    rows = [
        {
            "validation_expected": True,
            "validation_expected_detected": True,
            "validation_alerted": True,
        },
        {
            "validation_expected": False,
            "validation_expected_detected": False,
            "validation_alerted": True,
        },
    ]
    metrics = validation_detection_metrics(rows)
    assert metrics["precision"] == 0.5
    assert metrics["recall"] == 1.0


def test_error_breakdown_separates_failure_modes():
    rows = [
        {"classification_ok": False, "mismatches": [], "needs_review": False},
        {"classification_ok": True, "mismatches": ["total"], "needs_review": True},
    ]
    assert error_breakdown(rows) == {
        "pipeline_errors": 0,
        "classification_errors": 1,
        "field_extraction_errors": 1,
        "unsafe_passes": 1,
    }


def test_grouped_identifiers_match_their_compact_form():
    from metrics import _values_match

    assert _values_match("CH93 0076 2011 6238 5295 7", "CH9300762011623852957")
    assert not _values_match("ANNAMARIA", "ANNA MARIA")


def test_word_scores_are_order_insensitive_and_exact():
    from metrics import word_scores

    perfect = word_scores(["Total:", "12.00", "Invoice"], ["Invoice", "Total: 12.00"])
    assert perfect["f1"] == 1.0 and perfect["words"] == 3
    misread = word_scores(["Invoice", "Tota1:", "12.00", "extra"], ["Invoice", "Total: 12.00"])
    assert misread["recall"] == round(2 / 3, 4) and misread["precision"] == 0.5


def test_table_cells_allow_a_row_offset():
    from metrics import expected_cells, table_cell_matches

    expected = [["Item", "Qty"], ["Bolt", "10"], ["Nut", "5"]]
    detected_with_title = [[["Parts list", ""], ["Item", "Qty"], ["Bolt", "10"], ["Nut", "S"]]]
    assert expected_cells(expected) == 6
    assert table_cell_matches(detected_with_title, expected) == 5
    assert table_cell_matches([], expected) == 0


def test_line_items_match_one_to_one():
    from metrics import line_item_scores, prf

    expected = [{"description": "Toner black", "quantity": 6, "total": 351.0},
                {"description": "Paper A4", "quantity": 40, "total": 196.0}]
    extracted = [{"description": "Paper A4", "quantity": 40, "total": 196.0},
                 {"description": "Toner black TN", "quantity": 6, "total": 315.0},
                 {"description": "Paper A4", "quantity": 40, "total": 196.0}]
    scores = line_item_scores(extracted, expected)
    assert scores == {"correct": 1, "extracted": 3, "expected": 2}
    assert prf(1, 3, 2) == {"precision": 0.3333, "recall": 0.5, "f1": 0.4}


def test_punctuation_and_spacing_in_names_are_print_noise():
    from metrics import _values_match

    assert _values_match("SWC ENTERPRISE SDN.BHD", "SWC ENTERPRISE SDN BHD")
    assert _values_match("HENG KEE DELIGHTS BAK KUT TEH", "HENG KEE DELIGHTS BAK KUT TEH.")
    assert _values_match("BENS INDEPENDENT GROCER", "BEN'S INDEPENDENT GROCER")
    assert _values_match("018304/28865", "018304 / 28865")
    assert not _values_match("ANNAMARIA", "ANNA MARIA")          # a word break is not noise
    assert not _values_match("Brown Williamson", "Brown & Williamson")
    assert not _values_match("TSH ROWER HARDWARE", "TSH POWER HARDWARE")
