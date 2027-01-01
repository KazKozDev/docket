# Running docket on a server

One machine, Docker Compose, all data in one volume. You need Docker with the
Compose plugin and a model: a hosted API, or a model server of your own
([LLM.md](LLM.md)). `python scripts/check_deployment.py` goes through this page
with a stand-in model; CI runs it too.

## Start

```bash
git clone https://github.com/KazKozDev/docket.git && cd docket
cp .env.example .env && chmod 600 .env    # then fill it in, see below
docker compose up -d --build
curl http://127.0.0.1:8000/health
```

In `.env` set `DOCKET_API_KEY` (`openssl rand -hex 32` makes one) and uncomment one
model block. A model server on the same machine is `http://host.docker.internal:…`
from inside the container, not `localhost`. Without a vision model, set
`DOCKET_OCR_FALLBACKS=` with nothing after it. `compose.yaml` itself turns the review queue on and
keeps everything under `/app/data`.

Send a document:

```bash
KEY=the-value-of-DOCKET_API_KEY
curl -H "X-API-Key: $KEY" -F files=@invoice.pdf http://127.0.0.1:8000/jobs
```

The review page is at `http://127.0.0.1:8000/review`.

The port is open on this machine only. To reach it from outside, put a reverse
proxy with TLS in front, for example Caddy, and let it accept uploads of
`DOCKET_MAX_BATCH_BYTES` (200 MB):

```
docket.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

docket has no rate limit and one shared key, so do not offer it to strangers as
it is ([SECURITY.md](SECURITY.md)).

**Memory:** about 135 MB for each of the `DOCKET_WORKER_PROCESSES` (4), plus what
OCR needs for a page. **Logs:** `docker compose logs -f`, one JSON object a line.

## Files sent twice

`POST /jobs` with the same files and options as an earlier job returns that job,
and nothing is read again. A job with a failed document does not count, so sending
its files again retries them: all are read, and those that succeeded before carry
`duplicate_of`. To read the same files again anyway, send a new `Idempotency-Key`.

When the model does not answer (it is down, its quota is used up, the key is wrong),
the document fails with `model_unavailable` and the provider's reason, and does not
enter the review queue. Send the files again once the model is back.

When only some files of a job are known, or the options differ, they are read and
carry `duplicate_of` with the earlier job and index. Check it before you book or
pay an invoice.

A new scan or photo of the same invoice is another file. It is read, and goes to
review when an earlier document has the same issuer (tax number or name) and the
same number; for a receipt the day has to match too. The reason names the earlier
file and its job. Approve it if it is a different document after all.

Limits: a number or issuer misread in one of the two files hides the repeat.
Documents read before version 0.7.0 are not compared this way. Jobs deleted by
`DOCKET_JOB_RETENTION_DAYS` are forgotten. `/process`, the command line and the
library do not look for repeats.

## Webhook

With `DOCKET_WEBHOOK_URL` set, the server posts there when a job ends:

```json
{"event": "job.completed", "job_id": "job_…", "status": "completed", "error": null,
 "created_at": "…", "counts": {"total": 3, "done": 3, "succeeded": 1, "needs_review": 1, "failed": 1},
 "errors": {"model_unavailable": 1}, "reviews_open": 12,
 "documents": [{"index": 0, "filename": "invoice.pdf", "sha256": "…", "duplicate_of": null,
                "document_id": "doc_…"}]}
```

`job.completed` means that every document was tried, not that all were read: look
at `counts`. `job.failed` means that the job itself broke. The message holds no
extracted data; get it from `GET /jobs/{job_id}/results/{index}`.

- **Alarms:** send yourself a message when `errors` is not empty (`model_unavailable`
  means the model is down or its quota is used up) or when `reviews_open` grows past
  what you can handle. It is `null` without a review queue. A server that is down
  sends nothing: let an uptime monitor call `GET /health`.
- **Retries:** any answer but 2xx is tried again, 10 times over about four hours.
  Redirects are not followed.
- **Repeats:** a message can arrive twice. `X-Docket-Delivery` is then the same.
- **Files sent twice:** a job that is returned again sends no second message. Look at
  the `status` in the answer to `POST /jobs`.
- **Signature:** with `DOCKET_WEBHOOK_SECRET` set, `X-Docket-Signature` is `sha256=` and
  the HMAC-SHA256 of `X-Docket-Timestamp`, a dot and the body. Refuse old timestamps.

With the review queue on, a reviewer's decision is posted too:

```json
{"event": "review.approved", "document_id": "doc_…", "status": "approved", "version": 3,
 "corrected": true, "decided_at": "…", "reviews_open": 11}
```

The event is `review.approved` or `review.rejected`. `document_id` is the one in the
message of the job. `corrected` says that the reviewer changed something: get the
changes from `GET /review-queue/{document_id}`. A task can be opened and decided
again; the higher `version` counts, whatever order the messages arrive in. Saving
without deciding sends nothing. Retries and the signature are the same as above.

## Cost of a document

With `DOCKET_LLM_PRICES=model=0.50/1.50` (input and output, per million tokens),
each result states `metrics.llm_cost`, and `results.csv` has a column for it. It
is empty when a model has no price or the provider reported no token counts.

## Back up

The volume holds the jobs, the results, the review database and copies of the
documents under review. Stop the server first: a copy of a database in use can be
broken. Documents being read go back to the queue.

```bash
docker compose stop
docker compose run --rm --no-deps -T docket tar czf - -C /app/data . > docket-backup.tar.gz
docker compose start
```

The archive holds customers' documents. Encrypt it and keep it on another machine,
with a copy of `.env`.

## Restore

On a new server, or after moving the old volume away. The volume must be empty:

```bash
docker compose create --build
docker compose run --rm --no-deps -T docket tar xzf - -C /app/data < docket-backup.tar.gz
docker compose up -d
```

Then open a job and a review task from before the backup. Try this once before you
need it.

## Update

Back up, then:

```bash
git pull && docker compose up -d --build
```

Read the breaking changes in the [changelog](../CHANGELOG.md) first.
