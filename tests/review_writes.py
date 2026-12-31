"""Run in several processes at once by the review storage tests."""
from __future__ import annotations

import json
import sys

from docket import review_queue
from tests.factories import flat_invoice, make_result


def _claim(url: str, worker: int, count: int) -> list[str]:
    won = []
    for n in range(count):
        try:
            review_queue.claim(f"doc_{n}", actor=f"reviewer-{worker}", database_url=url)
        except review_queue.ReviewConflict:
            continue
        won.append(f"doc_{n}")
    return won


def _enqueue(url: str, documents_dir: str, worker: int, count: int) -> None:
    invoice = flat_invoice(invoice_number="INV-1", issue_date="2026-01-01", vendor_name="Acme", customer_name="Bob",
                           subtotal=1.0, total_amount=1.0).model_dump(mode="json")
    for n in range(count):
        for document_id in (f"doc_{worker}_{n}", f"doc_shared_{n}"):
            result = make_result(source=f"{document_id}.txt", document_id=document_id, extracted=invoice)
            review_queue.enqueue(result, ["check"], database_url=url, documents_dir=documents_dir)


def main() -> None:
    action, url, documents_dir, worker, count = *sys.argv[1:4], int(sys.argv[4]), int(sys.argv[5])
    print("ready", flush=True)
    sys.stdin.readline()  # all start together
    won = _claim(url, worker, count) if action == "claim" else _enqueue(url, documents_dir, worker, count)
    print(json.dumps(won))


if __name__ == "__main__":
    main()
