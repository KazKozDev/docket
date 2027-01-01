"""Go through docs/DEPLOYMENT.md with Docker Compose and a stand-in model.

Builds the image, starts compose.yaml with settings of its own in a temporary
folder, reads one invoice that needs review, checks the webhook, the repeated
upload and the cost, backs the data up, restores it into a new volume and looks
for the job and the review task there. Everything it starts is removed again.

    python scripts/check_deployment.py
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parent.parent
KEY = "check-key"
LINES = {
    "invoice_number": "Invoice no: INV-7", "issue_date": "Date: 2026-03-02", "seller.name": "From: Acme GmbH",
    "buyer.name": "To: Beta SA", "subtotal": "Subtotal: 100.00", "tax_amount": "VAT: 21.00", "total_amount": "Total: 999.00",
}
INVOICE = "INVOICE\n" + "\n".join(LINES.values())
# The total does not add up: a person has to see it.
ANSWER = {
    "invoice_number": "INV-7", "issue_date": "2026-03-02", "seller": {"name": "Acme GmbH"}, "buyer": {"name": "Beta SA"},
    "currency": "EUR", "subtotal": 100.0, "tax_amount": 21.0, "total_amount": 999.0,
    "field_locations": {field: {"page": 1, "quote": quote} for field, quote in LINES.items()},
}


class Stub(BaseHTTPRequestHandler):
    """The model and the receiver of the webhook."""

    webhooks: ClassVar[list[dict]] = []

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/hook":
            self.webhooks.append(body)
        reply = json.dumps({
            "choices": [{"message": {"content": json.dumps(ANSWER)}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args) -> None:
        pass


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Deployment:
    """compose.yaml under a project name of its own."""

    def __init__(self, folder: Path, name: str, stub_port: int) -> None:
        self.folder, self.name, self.port = folder / name, name, _free_port()
        self.folder.mkdir()
        shutil.copy(ROOT / "compose.yaml", self.folder)
        host = f"http://host.docker.internal:{stub_port}"
        (self.folder / ".env").write_text(
            f"DOCKET_API_KEY={KEY}\nDOCKET_PORT={self.port}\nDOCKET_LLM_PROVIDER=openai\nDOCKET_LLM_BASE_URL={host}/v1\n"
            f"DOCKET_TEXT_MODEL=stub\nDOCKET_OCR_FALLBACKS=\nDOCKET_LLM_PRICES=stub=1/2\nDOCKET_WEBHOOK_URL={host}/hook\n")
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", headers={"X-API-Key": KEY}, timeout=30)

    def compose(self, *args: str, **options) -> None:
        subprocess.run(["docker", "compose", "-p", self.name, *args], cwd=self.folder, check=True, **options)

    def up(self) -> None:
        self.compose("up", "-d", "--no-build")
        _until(self._healthy, "the server to answer")

    def _healthy(self) -> bool:
        with suppress(httpx.HTTPError):
            return self.http.get("/health").is_success
        return False

    def tar(self, mode: str, *files: str, **options) -> None:
        self.compose("run", "--rm", "--no-deps", "-T", "docket", "tar", mode, "-", "-C", "/app/data", *files, **options)

    def send(self) -> dict:
        return self.http.post("/jobs", files={"files": ("invoice.txt", INVOICE.encode())},
                              data={"document_type": "invoice"}).raise_for_status().json()

    def get(self, path: str) -> dict:
        return self.http.get(path).raise_for_status().json()

    def remove(self) -> None:
        self.http.close()
        self.compose("down", "--volumes", "--timeout", "5")


def _until(condition, what: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"waited {timeout:.0f} s for {what}")
        time.sleep(0.2)


def _check(name: str, condition: bool, seen: object) -> None:
    print(f"{'ok  ' if condition else 'FAIL'} {name}")
    if not condition:
        raise SystemExit(f"{name}: {seen}")


def _use(server: Deployment) -> tuple[str, str]:
    """One document through the server; its job and its review task."""
    server.up()
    _check("no key, no answer", httpx.get(f"{server.http.base_url}/review-queue").status_code == 401, None)
    job_id = server.send()["job_id"]
    _until(lambda: server.get(f"/jobs/{job_id}")["status"] == "completed", "the job")
    job, result = server.get(f"/jobs/{job_id}"), server.get(f"/jobs/{job_id}/results/0")
    _check("the invoice needs review", job["counts"]["needs_review"] == 1, job)
    _check("the result states its cost", bool(result["metrics"]["llm_cost"]), result["metrics"])
    _until(lambda: bool(Stub.webhooks), "the webhook")
    _check("the webhook names the job", Stub.webhooks[0]["job_id"] == job_id, Stub.webhooks)
    _check("the same file is the same job", server.send()["job_id"] == job_id, job)
    return job_id, result["document_id"]


def main() -> None:
    stub = ThreadingHTTPServer(("0.0.0.0", 0), Stub)  # containers reach it through the host's address
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    subprocess.run(["docker", "build", "-q", "-t", "docket:local", "."], cwd=ROOT, check=True)
    run = f"docket-check-{uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as folder:
        old, new = (Deployment(Path(folder), f"{run}-{part}", stub.server_port) for part in ("old", "new"))
        archive = Path(folder) / "backup.tar.gz"
        try:
            job_id, document_id = _use(old)
            old.compose("stop")
            with archive.open("wb") as out:
                old.tar("czf", ".", stdout=out)
            old.compose("start")
            _until(old._healthy, "the server to start again")
            new.compose("create", "--no-build")
            with archive.open("rb") as saved:
                new.tar("xzf", stdin=saved)
            new.up()
            _check("the job is back", new.get(f"/jobs/{job_id}/results/0")["extracted"]["invoice_number"] == "INV-7", job_id)
            task = new.get(f"/review-queue/{document_id}")
            _check("the review task is back", task["status"] == "pending", task)
            original = new.http.get(f"/review-queue/{document_id}/original")
            _check("its document is back", original.text == INVOICE, original.text)
            _check("the restored server takes work", new.send()["job_id"] == job_id, job_id)
        except BaseException:
            for server in (old, new):
                server.compose("logs", "--tail", "40")
            raise
        finally:
            for server in (old, new):
                server.remove()
    print("deployment, backup and restore work")


if __name__ == "__main__":
    sys.exit(main())
