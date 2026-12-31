"""The review database under several processes and with awkward values, on
SQLite and on PostgreSQL."""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from docket import review_queue
from tests.factories import flat_invoice, make_result

ROOT = Path(__file__).resolve().parent.parent


def _result(document_id: str = "doc_1", **extracted):
    invoice = flat_invoice(invoice_number="INV-1", issue_date="2026-01-01", vendor_name="Acme", customer_name="Bob",
                           subtotal=1.0, total_amount=1.0).model_dump(mode="json")
    return make_result(source="doc.txt", document_id=document_id, extracted={**invoice, **extracted})


def _in_processes(action: str, queue: str, tmp_path: Path, workers: int, documents: int) -> list:
    """Runs tests/review_writes.py in several processes at once; what each printed."""
    code = f"import sys; sys.path[:] = {[str(ROOT), str(ROOT / 'src'), *sys.path]!r}; from tests.review_writes import main; main()"
    started = [
        subprocess.Popen([sys.executable, "-c", code, action, queue, str(tmp_path / "docs"), str(n), str(documents)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for n in range(workers)
    ]
    for process in started:
        process.stdout.readline()  # "ready"
    with ThreadPoolExecutor(workers) as threads:
        ended = list(threads.map(lambda p: p.communicate("go\n", timeout=90), started))
    assert [p.returncode for p in started] == [0] * workers, [err[-1500:] for _, err in ended]
    return [json.loads(out) for out, _ in ended]


def test_processes_that_start_on_an_empty_database_together_lose_nothing(queue, tmp_path):
    workers, documents = 4, 10
    _in_processes("enqueue", queue, tmp_path, workers, documents)
    # Each its own documents, and all of them the same ten more.
    assert review_queue.count_pending(database_url=queue) == workers * documents + documents
    shared = review_queue.get("doc_shared_0", database_url=queue)
    assert len(shared["history"]) == workers and shared["version"] == workers


def test_reviewers_in_different_processes_never_get_the_same_task(queue, tmp_path):
    documents = 40
    for n in range(documents):
        review_queue.enqueue(_result(f"doc_{n}"), ["check"], database_url=queue)
    claimed = [document for won in _in_processes("claim", queue, tmp_path, 4, documents) for document in won]
    assert sorted(claimed) == sorted(f"doc_{n}" for n in range(documents))


def test_only_one_of_many_reviewers_gets_a_task(queue):
    review_queue.enqueue(_result(), ["check"], database_url=queue)

    def claim(n: int) -> bool:
        try:
            review_queue.claim("doc_1", actor=f"reviewer-{n}", database_url=queue)
        except review_queue.ReviewConflict:
            return False
        return True

    with ThreadPoolExecutor(8) as threads:
        assert sum(threads.map(claim, range(16))) == 1


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_number_json_cannot_hold_still_reaches_a_reviewer(queue, value):
    review_queue.enqueue(_result(subtotal=value), ["subtotal is not a number"], database_url=queue)
    [task] = review_queue.list_pending(database_url=queue)
    assert task["result"]["extracted"]["subtotal"] is None


def test_text_a_database_cannot_hold_still_reaches_a_reviewer(queue):
    odd = _result(notes="before\x00after \ud83d end").model_copy(update={"source": "sc\x00an.txt"})
    review_queue.enqueue(odd, ["nul \x00 in the text"], database_url=queue)
    [task] = review_queue.list_pending(database_url=queue)
    assert task["result"]["extracted"]["notes"].startswith("before")
    assert "\x00" not in task["source"] + task["reasons"][0] + task["result"]["extracted"]["notes"]


def test_a_long_name_is_no_reason_to_lose_a_task(queue):
    review_queue.enqueue(_result().model_copy(update={"document_type": "t" * 300}), ["check"], database_url=queue)
    claimed = review_queue.claim("doc_1", actor="a" * 300, database_url=queue)
    assert claimed["locked"]
    assert review_queue.release("doc_1", actor="a" * 300, lock_token=claimed["lock_token"], database_url=queue)


def test_a_plain_postgresql_url_uses_the_driver_docket_installs():
    pytest.importorskip("psycopg")
    engine = review_queue._create_engine("postgresql://user@localhost/reviews")
    assert engine.url.drivername == "postgresql+psycopg"
