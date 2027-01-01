"""Tells another system that a job has ended or a reviewer has decided.

The server posts one small JSON message to `DOCKET_WEBHOOK_URL`: the job's
status, counts and file names, or a document's id and the decision, never what was
read from the documents and never who decided. The
address is a setting, not part of a request: a caller could otherwise make the
server post to addresses inside its own network.

What is still to be sent is kept in job.json, or for a decision in the review
database, so it survives a restart. A message may arrive twice, when the server dies right after sending it; its
`X-Docket-Delivery` is then the same.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import config, job_store
from .job_store import Job, WebhookDelivery
from .logging_setup import get_logger

log = get_logger()

_TIMEOUT_S = 10.0
# 30 s, 1 min, 2 min ... up to an hour between attempts: about four hours in all.
MAX_ATTEMPTS = 10
_FIRST_WAIT_S = 30
_LONGEST_WAIT_S = 3600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def due() -> WebhookDelivery | None:
    """What to record on a job that ends now."""
    return WebhookDelivery(next_attempt_at=_now().isoformat()) if config.WEBHOOK_URL else None


def _is_waiting(job: Job) -> bool:
    return (job.webhook is not None and job.webhook.status == "pending"
            and datetime.fromisoformat(job.webhook.next_attempt_at) <= _now())


def waiting(jobs: Iterable[Job]) -> list[str]:
    """Jobs whose message should be sent now."""
    return [job.job_id for job in jobs if _is_waiting(job)] if config.WEBHOOK_URL else []


def _reviews_open() -> int | None:
    if not config.REVIEW_QUEUE_ENABLED:
        return None
    from . import review_queue

    try:
        return review_queue.count_pending()
    except Exception:  # a database that is down must not hold back the message
        log.exception("counting open reviews failed")
        return None


def _message(job: Job) -> bytes:
    results = {document.index: result for document, result in job_store.results(job)}
    documents = [{**d.model_dump(mode="json", include={"index", "filename", "sha256", "duplicate_of"}),
                  "document_id": results[d.index].document_id if d.index in results else None} for d in job.documents]
    # What failed and why, and how much waits for a person: enough to raise an alarm.
    errors = Counter(result.error.code for result in results.values() if result.error)
    return json.dumps({
        "event": f"job.{job.status}", "job_id": job.job_id, "status": job.status, "error": job.error,
        "created_at": job.created_at, "counts": job.counts.model_dump(),
        "errors": errors, "reviews_open": _reviews_open(), "documents": documents,
    }, ensure_ascii=False).encode()


def _headers(delivery_id: str, body: bytes) -> dict[str, str]:
    stamp = str(int(_now().timestamp()))
    headers = {"Content-Type": "application/json", "X-Docket-Delivery": delivery_id, "X-Docket-Timestamp": stamp}
    if not config.WEBHOOK_SECRET:
        return headers
    signature = hmac.new(config.WEBHOOK_SECRET.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return {**headers, "X-Docket-Signature": f"sha256={signature}"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs) -> None:
        return None  # a redirect is then an error like any other status


def _post(delivery_id: str, body: bytes) -> str | None:
    """Send the message. Returns why it was not accepted, without the address:
    it often holds a token. Not with httpx, which logs every address."""
    request = Request(config.WEBHOOK_URL or "", data=body, headers=_headers(delivery_id, body), method="POST")
    try:
        with build_opener(_NoRedirect).open(request, timeout=_TIMEOUT_S):
            return None
    except HTTPError as exc:
        exc.close()
        return f"HTTP {exc.code}"
    except URLError as exc:
        return type(exc.reason).__name__
    except (OSError, HTTPException, ValueError) as exc:
        return type(exc).__name__


def _wait(attempts: int) -> float:
    """Seconds to the next attempt after this many."""
    return min(_FIRST_WAIT_S * 2 ** (attempts - 1), _LONGEST_WAIT_S)


def _after(delivery: WebhookDelivery, problem: str | None) -> WebhookDelivery:
    attempts = delivery.attempts + 1
    if problem is None:
        return delivery.model_copy(update={"status": "sent", "attempts": attempts})
    return delivery.model_copy(update={
        "status": "failed" if attempts >= MAX_ATTEMPTS else "pending", "attempts": attempts,
        "next_attempt_at": (_now() + timedelta(seconds=_wait(attempts))).isoformat()})


def deliver(job_id: str) -> None:
    """One attempt, if it is time for one and no other server is at it."""
    if not config.WEBHOOK_URL or job_store.get(job_id) is None:
        return
    with job_store.claim(job_id) as mine:
        job = job_store.get(job_id)
        if not mine or job is None or job.webhook is None or not _is_waiting(job):
            return
        problem = _post(job.job_id, _message(job))
        delivery = _after(job.webhook, problem)
        job_store.update(job_id, webhook=delivery)
    if problem is not None:
        log.warning("webhook not accepted", extra={
            "job_id": job_id, "reason": problem, "attempt": delivery.attempts, "given_up": delivery.status == "failed"})


def deliver_review() -> bool:
    """One attempt for the oldest decision that is due. False when there is none."""
    if not (config.WEBHOOK_URL and config.REVIEW_QUEUE_ENABLED):
        return False
    from . import review_queue

    message = review_queue.take_message(_wait)
    if message is None:
        return False
    body = json.dumps({**message["event"], "reviews_open": _reviews_open()}, ensure_ascii=False).encode()
    problem = _post(message["id"], body)
    given_up = problem is not None and message["attempts"] >= MAX_ATTEMPTS
    if problem is None or given_up:
        review_queue.forget_message(message["id"])
    if problem is not None:
        log.warning("webhook not accepted", extra={
            "document_id": message["event"]["document_id"], "reason": problem, "attempt": message["attempts"],
            "given_up": given_up})
    return True


__all__ = ["MAX_ATTEMPTS", "deliver", "deliver_review", "due", "waiting"]
