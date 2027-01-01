"""The same invoice in another file goes to review instead of being booked twice."""
from datetime import datetime, timedelta, timezone

import pytest

from docket import config, job_runner, job_store, review_queue, same_document
from docket import extract as extract_module
from docket.job_store import JobOptions
from tests.factories import make_result
from tests.test_http_api import (  # noqa: F401 - a fixture
    INVOICE,
    PAYLOAD,
    _files,
    _wait,
    client,
)


@pytest.fixture(autouse=True)
def jobs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "JOBS_DIR", tmp_path / "jobs")


def _job(*contents: str):
    staged = []
    for n, content in enumerate(contents):
        path = job_store.incoming_dir() / f"{n}.txt"
        path.write_text(content)
        staged.append((f"{content}.txt", path))
    return job_store.create(staged, JobOptions())[0]


def _invoice(number="INV-7", name="Acme GmbH", tax_id=None, schema="invoice"):
    field = "credit_note_number" if schema == "credit_note" else "invoice_number"
    seller = {"name": name, "tax_ids": [{"value": tax_id}] if tax_id else []}
    return make_result(schema_id=schema, extracted={field: number, "seller": seller})


def _receipt(day, number="12"):
    return make_result(schema_id="receipt", extracted={"receipt_number": number, "transaction_date": day, "merchant_name": "Café"})


def _seen(first, second):
    one, two = _job("first"), _job("second")
    assert same_document.note(one, one.documents[0], first) is None
    return same_document.note(two, two.documents[0], second)


@pytest.mark.parametrize(("first", "second"), [
    (_invoice(), _invoice("inv 7", "ACME GmbH.")),
    (_invoice(tax_id="PT501234567"), _invoice(name="Acme", tax_id="501 234 567")),
    (_invoice(tax_id="PT501234567"), _invoice()),
    (_receipt("2026-03-02"), _receipt("2026-03-02")),
])
def test_the_same_issuer_and_number_are_found(first, second):
    seen = _seen(first, second)
    assert seen is not None and (seen.filename, seen.index) == ("first.txt", 0)


@pytest.mark.parametrize(("first", "second"), [
    (_invoice(), _invoice("INV-8")),
    (_invoice(), _invoice(name="Other Ltd")),
    (_invoice(), _invoice(schema="credit_note")),
    (_invoice(""), _invoice("")),
    (_receipt("2026-03-02"), _receipt("2026-03-03")),
    (_receipt("2026-03-02", None), _receipt("2026-03-02", None)),
    (make_result(schema_id="contract"), make_result(schema_id="contract")),
])
def test_other_documents_are_not(first, second):
    assert _seen(first, second) is None


def test_reading_the_same_document_again_is_no_repeat():
    job = _job("a")
    assert [same_document.note(job, job.documents[0], _invoice()) for _ in range(2)] == [None, None]


def test_a_deleted_job_is_forgotten():
    job = _job("a")
    same_document.note(job, job.documents[0], _invoice())
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    job_store._write(job.model_copy(update={"status": "completed", "updated_at": old}))
    same_document.forget(job_store.remove_expired(7))
    assert list((config.JOBS_DIR / "_documents").iterdir()) == []


def _send(client, text, **headers):  # noqa: F811
    sent = client.post("/jobs", files=_files(("new.txt", text.encode())), data={"document_type": "invoice"}, headers=headers)
    job = _wait(client, sent.json()["job_id"])
    return job, client.get(f"/jobs/{job['job_id']}/results/0").json()


def test_a_new_scan_of_an_invoice_goes_to_review_and_can_be_approved(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(extract_module, "chat_json", lambda *_a, **_k: PAYLOAD)
    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)
    first, result = _send(client, INVOICE)
    assert result["status"] == "succeeded"
    second, result = _send(client, INVOICE + "\nscanned again\n")
    assert second["counts"]["needs_review"] == 1 and result["status"] == "needs_review"
    assert any("new.txt" in reason and first["job_id"] in reason for reason in result["review_reasons"])
    [task] = review_queue.list_pending()
    assert task["document_id"] == result["document_id"] and "booked already" in str(task["reasons"])
    lock = review_queue.claim(task["document_id"], actor="anna")["lock_token"]
    assert review_queue.update(task["document_id"], status="approved", lock_token=lock)["status"] == "approved"


def test_the_same_bytes_read_again_are_only_marked(client):  # noqa: F811
    _send(client, INVOICE)
    job, result = _send(client, INVOICE, **{"Idempotency-Key": "again"})
    assert result["status"] == "succeeded" and job["documents"][0]["duplicate_of"]


def test_a_failed_reading_is_not_noted(monkeypatch):
    job = _job("a")
    failed = make_result(source="00000.txt", status="failed", error={"code": "x", "stage": "extract", "message": "m"})
    assert job_runner._checked_for_repeats(job, failed, None) is failed
    assert not (config.JOBS_DIR / "_documents").exists()
