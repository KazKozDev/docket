"""The server tells another system that a job has ended."""
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from docket import config, job_store, webhooks
from docket.errors import ConfigurationError
from docket.job_store import JobOptions
from tests.factories import make_result
from tests.test_http_api import INVOICE, _files, _wait, client  # noqa: F401 - a fixture


@pytest.fixture(autouse=True)
def jobs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "JOBS_DIR", tmp_path / "jobs")


@pytest.fixture
def receiver(monkeypatch):
    """A server on this machine; `answers` holds the statuses it will give."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            server.requests.append((self.path, dict(self.headers), body))
            self.send_response(server.answers.pop(0) if server.answers else 200)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.answers = [], []
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setattr(config, "WEBHOOK_URL", f"http://127.0.0.1:{server.server_port}/hook?token=hidden")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cret")
    yield server
    server.shutdown()
    server.server_close()


def _ended(status: str = "completed"):
    path = job_store.incoming_dir() / "a.txt"
    path.write_text("x")
    job, _ = job_store.create([("bill.txt", path)], JobOptions())
    return job_store.update(job.job_id, status=status, webhook=webhooks.due())


def test_an_ended_job_is_announced_once_with_a_signature(receiver):
    job = _ended()
    webhooks.deliver(job.job_id)
    webhooks.deliver(job.job_id)
    [(path, headers, body)] = receiver.requests
    stamp = headers["X-Docket-Timestamp"]
    expected = hmac.new(b"s3cret", f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    assert path == "/hook?token=hidden" and headers["X-Docket-Signature"] == f"sha256={expected}"
    event = json.loads(body)
    assert (event["event"], event["job_id"], event["status"]) == ("job.completed", job.job_id, "completed")
    assert headers["X-Docket-Delivery"] == job.job_id
    assert [d["filename"] for d in event["documents"]] == ["bill.txt"] and "stored_as" not in event["documents"][0]
    assert job_store.get(job.job_id).webhook.status == "sent"


@pytest.mark.parametrize("answer", [500, 404, 302])
def test_a_refused_call_is_tried_again_later(receiver, answer):
    receiver.answers.append(answer)
    job = _ended()
    webhooks.deliver(job.job_id)
    waiting = job_store.get(job.job_id).webhook
    assert (waiting.status, waiting.attempts) == ("pending", 1)
    webhooks.deliver(job.job_id)  # too early
    assert len(receiver.requests) == 1  # and the redirect was not followed
    job_store.update(job.job_id, webhook=waiting.model_copy(update={"next_attempt_at": job.created_at}))
    assert webhooks.waiting(job_store.all_jobs()) == [job.job_id]
    webhooks.deliver(job.job_id)
    assert job_store.get(job.job_id).webhook.status == "sent" and len(receiver.requests) == 2


def test_it_gives_up_in_the_end(receiver):
    receiver.answers.append(500)
    job = _ended()
    last = webhooks.due().model_copy(update={"attempts": webhooks.MAX_ATTEMPTS - 1})
    job_store.update(job.job_id, webhook=last)
    webhooks.deliver(job.job_id)
    assert job_store.get(job.job_id).webhook.status == "failed"
    assert webhooks.waiting(job_store.all_jobs()) == []


def test_the_address_is_a_secret(receiver, caplog):
    caplog.set_level("DEBUG")
    receiver.answers.append(500)
    job = _ended()
    webhooks.deliver(job.job_id)
    assert job_store.get(job.job_id).webhook.status == "pending"
    assert "hidden" not in caplog.text and "hidden" not in json.dumps(config.describe())


def test_without_an_address_nothing_is_due(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_URL", None)
    assert webhooks.due() is None


@pytest.mark.parametrize("url", ["ftp://host/x", "host/x", "http://"])
def test_a_malformed_address_stops_the_start(monkeypatch, url):
    monkeypatch.setattr(config, "WEBHOOK_URL", url)
    with pytest.raises(ConfigurationError, match=r"api\.webhook_url") as error:
        config.check()
    assert f"{url}x" not in str(error.value) and "host/x" not in str(error.value)


def test_the_server_announces_a_job_it_ran(receiver, client):  # noqa: F811
    sent = client.post("/jobs", files=_files(("a.txt", INVOICE.encode())), data={"document_type": "invoice"}).json()
    _wait(client, sent["job_id"])
    client.portal.call(_settled, sent["job_id"])
    [(_, _, body)] = receiver.requests
    assert json.loads(body)["counts"]["succeeded"] == 1
    again = client.post("/jobs", files=_files(("a.txt", INVOICE.encode())), data={"document_type": "invoice"}).json()
    assert again["job_id"] == sent["job_id"] and len(receiver.requests) == 1


def test_the_message_says_what_failed_and_how_much_waits(receiver, monkeypatch):
    from docket import review_queue

    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)
    monkeypatch.setattr(review_queue, "count_pending", lambda: 12)
    job = _ended()
    error = {"code": "model_unavailable", "stage": "extract", "message": "monthly limit"}
    failed = make_result(source="00000.txt", status="failed", error=error)
    job_store.results_path(job.job_id).write_text(failed.model_dump_json() + "\n")
    webhooks.deliver(job.job_id)
    [(_, _, body)] = receiver.requests
    event = json.loads(body)
    assert (event["errors"], event["reviews_open"]) == ({"model_unavailable": 1}, 12)
    assert "monthly limit" not in body.decode()


def test_a_review_database_that_is_down_does_not_hold_back_the_message(receiver, monkeypatch):
    from docket import review_queue

    def down():
        raise OSError("no database")

    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)
    monkeypatch.setattr(review_queue, "count_pending", down)
    job = _ended()
    webhooks.deliver(job.job_id)
    [(_, _, body)] = receiver.requests
    assert json.loads(body)["reviews_open"] is None


def test_a_message_left_by_a_stopped_server_is_sent_at_the_next_start(receiver, monkeypatch):
    from fastapi.testclient import TestClient

    from docket import api, job_runner

    job = _ended()
    waiting = job.webhook.model_copy(update={"attempts": 2})
    job_store.update(job.job_id, webhook=waiting)
    monkeypatch.setattr(config, "WORKER_PROCESSES", 0)
    monkeypatch.setattr(job_runner, "_run_batch", lambda job: pytest.fail("read the documents again"))
    with TestClient(api.app) as started:
        started.portal.call(_settled, job.job_id)
    after = job_store.get(job.job_id)
    assert len(receiver.requests) == 1 and after.webhook.attempts == 3
    assert (after.status, after.counts) == (job.status, job.counts)


async def _settled(job_id: str) -> None:
    import asyncio

    for _ in range(200):
        if job_store.get(job_id).webhook.status == "sent":
            return
        await asyncio.sleep(0.02)
    raise AssertionError("no webhook was sent")
