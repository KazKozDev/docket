"""Run in several processes at once by the review storage tests."""
from __future__ import annotations

import json
import sys

from docket import review_queue
from tests.factories import flat_invoice, make_result


def main() -> None:
    url, documents_dir, worker, count = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    invoice = flat_invoice(invoice_number="INV-1", issue_date="2026-01-01", vendor_name="Acme", customer_name="Bob",
                           subtotal=1.0, total_amount=1.0).model_dump(mode="json")
    sys.stdin.readline()  # all start together
    for n in range(count):
        for document_id in (f"doc_{worker}_{n}", f"doc_shared_{n}"):
            result = make_result(source=f"{document_id}.txt", document_id=document_id, extracted=invoice)
            review_queue.enqueue(result, ["check"], database_url=url, documents_dir=documents_dir)
    print(json.dumps("done"))


if __name__ == "__main__":
    main()
