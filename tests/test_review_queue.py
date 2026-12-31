from datetime import date
from pathlib import Path

import pytest

from docket import review_queue, review_reasons
from docket.result import DocumentResult
from docket.schemas import ClassificationResult, ValidationIssue
from tests.factories import acquisition, flat_invoice, make_result, words_page


def _result(**overrides) -> DocumentResult:
    defaults = dict(
        source="doc.txt",
        extracted=flat_invoice(
            invoice_number="INV-1",
            issue_date=date(2026, 1, 1),
            vendor_name="Acme",
            customer_name="Bob",
            subtotal=100.0,
            total_amount=100.0,
        ).model_dump(mode="json"),
    )
    defaults.update(overrides)
    return make_result(**defaults)


def test_clean_result_has_no_review_reasons():
    assert review_reasons.reasons_for(_result()) == []


def test_low_confidence_triggers_review():
    result = _result(
        classification=ClassificationResult(
            doc_type="invoice", confidence=0.2, method="llm"
        )
    )
    reasons = review_reasons.reasons_for(result)
    assert any("confidence" in r for r in reasons)


def test_unknown_doc_type_triggers_review():
    result = _result(
        classification=ClassificationResult(
            doc_type="unknown", confidence=0.9, method="llm"
        )
    )
    reasons = review_reasons.reasons_for(result)
    assert any("unrecognized" in r for r in reasons)


def test_failed_extraction_triggers_review():
    result = _result(extracted=None)
    reasons = review_reasons.reasons_for(result)
    assert any("extraction failed" in r for r in reasons)


def test_error_severity_validation_issue_triggers_review():
    result = _result(
        validation_issues=[ValidationIssue(field="total_amount", message="bad total")]
    )
    reasons = review_reasons.reasons_for(result)
    assert any("validation error" in r for r in reasons)


def test_warning_severity_alone_does_not_trigger_review():
    result = _result(
        validation_issues=[
            ValidationIssue(
                field="vendor_tax_id", message="looks odd", severity="warning"
            )
        ]
    )
    assert review_reasons.reasons_for(result) == []


def test_enqueue_and_list_pending_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(review_queue.config, "REVIEW_DATABASE_URL", f"sqlite:///{tmp_path / 'queue.db'}")
    monkeypatch.setattr(
        review_queue.config, "REVIEW_DOCUMENTS_DIR", tmp_path / "documents"
    )
    result = _result(extracted=None)
    review_queue.enqueue(result, review_reasons.reasons_for(result))

    pending = review_queue.list_pending()
    assert len(pending) == 1
    assert pending[0]["source"] == "doc.txt"

    review_queue.clear()
    assert review_queue.list_pending() == []


def test_review_preserves_original_and_records_correction_history(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(review_queue.config, "REVIEW_DATABASE_URL", f"sqlite:///{tmp_path / 'queue.db'}")
    monkeypatch.setattr(
        review_queue.config, "REVIEW_DOCUMENTS_DIR", tmp_path / "documents"
    )
    source = tmp_path / "invoice.txt"
    source.write_text("INVOICE")
    result = _result(source=str(source))

    document_id = review_queue.enqueue(result, review_reasons.reasons_for(result))
    source.unlink()
    claimed = review_queue.claim(document_id, actor="alice")
    record = review_queue.update(
        document_id,
        status="corrected",
        corrections={"total_amount": 100.0},
        actor="alice",
        lock_token=claimed["lock_token"],
        expected_version=claimed["version"],
        note="checked against original",
    )

    assert Path(record["original_path"]).read_text() == "INVOICE"
    assert record["status"] == "corrected"
    assert record["corrections"] == {"total_amount": 100.0}
    assert record["history"][-1]["actor"] == "alice"


def test_review_lock_excludes_another_reviewer(tmp_path):
    queue = f"sqlite:///{tmp_path / 'reviews.db'}"
    document_id = review_queue.enqueue(_result(), ["manual"], database_url=queue)
    alice = review_queue.claim(document_id, actor="alice", database_url=queue)

    with pytest.raises(review_queue.ReviewConflict):
        review_queue.claim(document_id, actor="bob", database_url=queue)
    with pytest.raises(review_queue.ReviewConflict):
        review_queue.update(document_id, status="approved", actor="bob", lock_token="wrong", database_url=queue)

    released = review_queue.release(document_id, actor="alice", lock_token=alice["lock_token"], database_url=queue)
    assert released["status"] == "pending" and not released["locked"]


def test_correction_creates_revision_and_revalidates(tmp_path):
    queue = f"sqlite:///{tmp_path / 'reviews.db'}"
    document_id = review_queue.enqueue(_result(), ["manual"], database_url=queue)
    claimed = review_queue.claim(document_id, actor="alice", database_url=queue)
    corrected = review_queue.update(
        document_id, status="corrected", corrections={"invoice_number": "INV-2"},
        actor="alice", lock_token=claimed["lock_token"], expected_version=claimed["version"], database_url=queue,
    )
    assert corrected["corrections"]["invoice_number"] == "INV-2"
    assert corrected["history"][-1]["action"] == "corrected"


def test_degraded_page_triggers_review():
    page = words_page(["TOTAL 12.00"], confidence=0.3)
    acq = acquisition([page], degraded={1})
    result = _result(layout=acq.layout, ocr=acq.report)
    reasons = review_reasons.reasons_for(result)
    assert any("page(s) 1" in r and "confidence gate" in r for r in reasons)


def test_page_without_text_triggers_review():
    blank = words_page([], page_number=2)
    acq = acquisition([words_page(["TOTAL 12.00"]), blank])
    reasons = review_reasons.reasons_for(_result(layout=acq.layout, ocr=acq.report))
    assert any("incomplete" in r and "2" in r for r in reasons)


def test_failed_document_reports_its_error():
    from docket.result import DocumentError, DocumentStatus

    result = _result(
        status=DocumentStatus.FAILED,
        extracted=None,
        error=DocumentError(code="no_text", stage="acquire", message="nothing readable"),
    )
    assert review_reasons.reasons_for(result) == ["acquire failed: nothing readable"]


def test_a_clean_result_with_page_text_can_be_approved(tmp_path):
    """Stored results keep citations in `field_sources`, not in the data. A
    person's approval must not be refused for want of them."""
    db = f"sqlite:///{tmp_path / 'r.db'}"
    result = _result(layout=acquisition([words_page("INVOICE INV-1")]).layout)
    document_id = review_queue.enqueue(result, ["check"], database_url=db, documents_dir=tmp_path / "docs")
    claimed = review_queue.claim(document_id, actor="ann", database_url=db)
    record = review_queue.update(document_id, status="approved", actor="ann",
                                 lock_token=claimed["lock_token"], database_url=db)
    assert record["status"] == "approved"


def test_a_task_stored_under_an_older_schema_version_can_be_approved(tmp_path):
    db = f"sqlite:///{tmp_path / 'r.db'}"
    stored = Path(__file__).resolve().parent.parent / "eval/results/golden_results/receipt_scan.png.result.json"
    result = DocumentResult.model_validate_json(stored.read_text(encoding="utf-8")).model_copy(
        update={"schema_version": "1.2"})
    document_id = review_queue.enqueue(result, ["check"], database_url=db, documents_dir=tmp_path / "docs")
    claimed = review_queue.claim(document_id, actor="ann", database_url=db)
    record = review_queue.update(document_id, status="approved", actor="ann",
                                 lock_token=claimed["lock_token"], database_url=db)
    assert record["status"] == "approved"


# ---- the same document processed again -------------------------------------------


def _reviewed(queue: str, status: str, corrections: dict | None = None) -> str:
    document_id = review_queue.enqueue(_result(), ["first"], database_url=queue)
    claimed = review_queue.claim(document_id, actor="alice", database_url=queue)
    review_queue.update(document_id, status=status, corrections=corrections, actor="alice",
                        lock_token=claimed["lock_token"], database_url=queue)
    if status == "corrected":
        review_queue.release(document_id, actor="alice", lock_token=claimed["lock_token"], database_url=queue)
    return document_id


def _other_reading() -> DocumentResult:
    first = _result()
    return first.model_copy(update={"extracted": {**(first.extracted or {}), "invoice_number": "INV-9"}})


@pytest.mark.parametrize("status", ["approved", "corrected"])
def test_reprocessing_keeps_a_person_s_decision_and_corrections(tmp_path, status):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    document_id = _reviewed(queue, status, {"invoice_number": "INV-2"})

    review_queue.enqueue(_other_reading(), ["second"], database_url=queue)

    record = review_queue.get(document_id, database_url=queue)
    assert record["status"] == status
    assert record["corrections"] == {"invoice_number": "INV-2"}
    assert record["result"]["extracted"]["invoice_number"] == "INV-1"
    assert record["history"][-1]["action"] == "reprocessed"


def test_reprocessing_does_not_take_a_task_from_its_reviewer(tmp_path):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    document_id = review_queue.enqueue(_result(), ["first"], database_url=queue)
    claimed = review_queue.claim(document_id, actor="alice", database_url=queue)

    review_queue.enqueue(_other_reading(), ["second"], database_url=queue)

    record = review_queue.update(document_id, status="approved", actor="alice", lock_token=claimed["lock_token"],
                                 expected_version=claimed["version"], database_url=queue)
    assert record["status"] == "approved"


@pytest.mark.parametrize("corrections", [None, {"invoice_number": "INV-2"}])
def test_a_rejected_document_returns_only_with_a_new_reading(tmp_path, corrections):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    document_id = _reviewed(queue, "rejected", corrections)

    review_queue.enqueue(_result(), ["same"], database_url=queue)
    assert review_queue.get(document_id, database_url=queue)["status"] == "rejected"

    review_queue.enqueue(_other_reading(), ["new"], database_url=queue)
    assert review_queue.get(document_id, database_url=queue)["status"] == "pending"


def test_a_task_nobody_worked_on_takes_the_new_reading(tmp_path):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    document_id = review_queue.enqueue(_result(), ["first"], database_url=queue)

    review_queue.enqueue(_other_reading(), ["second"], database_url=queue)

    record = review_queue.get(document_id, database_url=queue)
    assert record["reasons"] == ["second"]
    assert record["result"]["extracted"]["invoice_number"] == "INV-9"


def test_corrections_do_not_outlive_a_change_of_document_type(tmp_path):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    document_id = _reviewed(queue, "approved", {"invoice_number": "INV-2"})

    review_queue.enqueue(_result(schema_id="receipt", document_type="receipt"), ["now a receipt"], database_url=queue)

    record = review_queue.get(document_id, database_url=queue)
    assert (record["status"], record["corrections"]) == ("pending", None)


def test_pending_tasks_are_listed_in_pages(tmp_path):
    queue = f"sqlite:///{tmp_path / 'r.db'}"
    ids = [review_queue.enqueue(_result(document_id=f"doc_{n}"), ["check"], database_url=queue) for n in range(5)]

    pages = [review_queue.list_pending(database_url=queue, limit=2, offset=offset) for offset in (0, 2, 4)]

    assert [r["document_id"] for page in pages for r in page] == ids
    assert [len(page) for page in pages] == [2, 2, 1]
    assert all(r["history"][0]["action"] == "queued" for page in pages for r in page)
    assert len(review_queue.list_pending(database_url=queue)) == 5
    assert review_queue.count_pending(database_url=queue) == 5
