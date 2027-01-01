"""The server tells another system what a reviewer decided."""
import json

import pytest

from docket import config, job_store, review_queue, webhooks
from tests.factories import flat_invoice, make_result
from tests.test_http_api import client  # noqa: F401 - a fixture
from tests.test_webhooks import _ended, jobs_dir, receiver  # noqa: F401 - fixtures

NUMBER = "INV-SECRET-1"


@pytest.fixture(autouse=True)
def reviews(monkeypatch, queue, jobs_dir):  # noqa: F811
    monkeypatch.setattr(config, "REVIEW_DATABASE_URL", queue)
    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)


def _queued(document_id: str = "doc_1") -> str:
    invoice = flat_invoice(invoice_number=NUMBER, issue_date="2026-01-01", vendor_name="Acme", customer_name="Bob",
                           subtotal=1.0, total_amount=1.0).model_dump(mode="json")
    return review_queue.enqueue(make_result(source="doc.txt", document_id=document_id, extracted=invoice), ["check"])


def _decide(document_id: str, status: str = "approved", **changes) -> dict:
    token = review_queue.claim(document_id, actor="Alice")["lock_token"]
    return review_queue.update(document_id, status=status, actor="Alice", lock_token=token, **changes)


def _events(server) -> list[dict]:
    return [json.loads(body) for _, _, body in server.requests]


@pytest.mark.parametrize("status", ["approved", "rejected"])
def test_a_decision_is_announced_once(receiver, status):  # noqa: F811
    record = _decide(_queued(), status)
    assert webhooks.deliver_review() and not webhooks.deliver_review()
    [(_, headers, body)] = receiver.requests
    event = json.loads(body)
    assert (event["event"], event["document_id"], event["status"]) == (f"review.{status}", "doc_1", status)
    assert (event["version"], event["corrected"], event["reviews_open"]) == (record["version"], False, 0)
    assert headers["X-Docket-Signature"].startswith("sha256=") and headers["X-Docket-Delivery"]


def test_the_message_holds_no_data_and_no_name(receiver):  # noqa: F811
    _decide(_queued(), corrections={"payment_terms": "30 days"}, note="called Bob")
    webhooks.deliver_review()
    [(_, _, body)] = receiver.requests
    assert json.loads(body)["corrected"] is True
    assert not [word for word in (NUMBER, "Alice", "Bob", "30 days") if word in body.decode()]


def test_work_that_is_not_a_decision_sends_nothing(receiver):  # noqa: F811
    _decide(_queued(), "corrected")
    assert not webhooks.deliver_review()


def test_without_an_address_nothing_is_kept(receiver, monkeypatch):  # noqa: F811
    address = config.WEBHOOK_URL
    monkeypatch.setattr(config, "WEBHOOK_URL", None)
    _decide(_queued())
    assert not webhooks.deliver_review()
    monkeypatch.setattr(config, "WEBHOOK_URL", address)
    assert not webhooks.deliver_review()


def test_a_refused_message_waits_and_keeps_its_id(receiver, monkeypatch):  # noqa: F811
    receiver.answers.append(500)
    _decide(_queued())
    assert webhooks.deliver_review() and not webhooks.deliver_review()
    monkeypatch.setattr(review_queue.time, "time", lambda now=review_queue.time.time: now() + webhooks._FIRST_WAIT_S + 1)
    assert webhooks.deliver_review() and not webhooks.deliver_review()
    first, second = (headers["X-Docket-Delivery"] for _, headers, _ in receiver.requests)
    assert first == second


def test_a_refused_message_does_not_hold_back_the_next(receiver):  # noqa: F811
    receiver.answers.append(500)
    for name in ("doc_1", "doc_2"):
        _decide(_queued(name))
    assert webhooks.deliver_review() and webhooks.deliver_review()
    assert [event["document_id"] for event in _events(receiver)] == ["doc_1", "doc_2"]


def test_it_gives_up_in_the_end(receiver, monkeypatch):  # noqa: F811
    monkeypatch.setattr(webhooks, "MAX_ATTEMPTS", 1)
    receiver.answers.append(500)
    _decide(_queued())
    assert webhooks.deliver_review()
    monkeypatch.setattr(review_queue.time, "time", lambda now=review_queue.time.time: now() + 10 * webhooks._LONGEST_WAIT_S)
    assert not webhooks.deliver_review()


def test_a_decision_that_fails_to_be_saved_is_not_announced(receiver):  # noqa: F811
    document_id = _queued()
    with pytest.raises(review_queue.ReviewValidationError):
        _decide(document_id, corrections={"total_amount": 999.0})
    assert not webhooks.deliver_review()


def test_a_job_message_names_the_documents_as_the_review_does(receiver):  # noqa: F811
    job = _ended()
    job_store.results_path(job.job_id).write_text(
        make_result(source="00000.txt", document_id="doc_1").model_dump_json() + "\n")
    webhooks.deliver(job.job_id)
    assert _events(receiver)[0]["documents"][0]["document_id"] == "doc_1"


def test_the_server_sends_it_right_after_the_decision(receiver, client, monkeypatch, queue):  # noqa: F811
    monkeypatch.setattr(config, "REVIEW_DATABASE_URL", queue)
    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)
    document_id = _queued()
    token = client.post(f"/review-queue/{document_id}/claim", json={"actor": "Alice"}).json()["lock_token"]
    answer = client.patch(f"/review-queue/{document_id}", json={"status": "approved", "lock_token": token, "actor": "Alice"})
    assert answer.status_code == 200
    assert [event["event"] for event in _events(receiver)] == ["review.approved"]


def test_a_decision_left_by_a_stopped_server_is_sent_at_the_next_start(receiver, monkeypatch):  # noqa: F811
    import time

    from fastapi.testclient import TestClient

    from docket import api

    _decide(_queued())
    monkeypatch.setattr(config, "WORKER_PROCESSES", 0)
    with TestClient(api.app):
        deadline = time.monotonic() + 5
        while not receiver.requests and time.monotonic() < deadline:
            time.sleep(0.02)
    assert [event["document_id"] for event in _events(receiver)] == ["doc_1"]
