"""Run the HTTP server under load, with failures, and check every answer.

    python scripts/load_test.py                          # one minute
    python scripts/load_test.py --minutes 30 --servers 2 \\
        --database-url postgresql://user@localhost/reviews

Starts `docket-api` and a stand-in for the language model that is slow at times
and answers some requests with 429, 500 or text that is not JSON. Clients send
jobs of invoices, each with its own number, mixed with a real scan for Tesseract
and broken PDFs. Worker processes are killed as it goes. Fails if a job does not
finish, a result is missing or belongs to another document, a document fails for
no reason, the review queue does not match the results, temporary files are left,
or memory or open files keep growing. The review database must be empty; everything else is temporary.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median

import httpx

ROOT = Path(__file__).resolve().parent.parent
SCAN = ROOT / "eval" / "golden_dataset" / "receipt_scan.png"
PAGE = ("INVOICE\nInvoice no: {number}\nDate: 2026-03-02\nFrom: Acme GmbH\nTo: Beta SA\n"
        "Widget | 2 | 50.00 | 100.00\nSubtotal: 100.00\nVAT: 21.00\nTotal: {total}\n")
QUOTES = {"invoice_number": "Invoice no: {number}", "issue_date": "Date: 2026-03-02", "seller.name": "From: Acme GmbH",
          "buyer.name": "To: Beta SA", "subtotal": "Subtotal: 100.00", "tax_amount": "VAT: 21.00",
          "total_amount": "Total: 121.00", "line_items[0].total": "Widget | 2 | 50.00 | 100.00"}
JOB_TIMEOUT_S = 180
SAMPLE_EVERY_S = 2.0
# Growth between the first and the last third of the run that is not a leak.
MEMORY_SLACK_MB = 60
FILES_SLACK = 20


def _answer(number: str) -> str:
    return json.dumps({
        "invoice_number": number, "issue_date": "2026-03-02", "seller": {"name": "Acme GmbH"}, "buyer": {"name": "Beta SA"},
        "currency": "EUR", "subtotal": 100.0, "tax_amount": 21.0, "total_amount": 121.0, "references": [],
        "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 50.0, "total": 100.0}],
        "field_locations": {k: {"page": 1, "quote": q.format(number=number)} for k, q in QUOTES.items()},
    })


class Model(BaseHTTPRequestHandler):
    """The stand-in: it reads the invoice number out of the prompt."""

    def do_POST(self) -> None:
        prompt = self.rfile.read(int(self.headers["Content-Length"])).decode()
        time.sleep(random.choice((0.01, 0.02, 0.05, 0.3)))
        luck = random.random()
        if luck < 0.04:
            self._reply(429, {"error": "slow down"}, {"Retry-After": "1"})
        elif luck < 0.06:
            self._reply(500, {"error": "broken"})
        else:
            found = re.search(r"INV-\d+", prompt)
            content = "Sorry, I cannot." if luck < 0.08 else _answer(found[0] if found else "INV-0")
            self._reply(200, {"choices": [{"message": {"content": content}}]})

    def _reply(self, status: int, body: dict, headers: dict | None = None) -> None:
        data = json.dumps(body).encode()
        try:
            self.send_response(status)
            for name, value in {"Content-Length": str(len(data)), **(headers or {})}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass  # the worker that asked was killed

    def log_message(self, *args: object) -> None:
        pass


@dataclass
class Tally:
    lock: threading.Lock = field(default_factory=threading.Lock)
    problems: list[str] = field(default_factory=list)
    documents: Counter = field(default_factory=Counter)
    to_review: set[str] = field(default_factory=set)
    waits: list[tuple[float, float]] = field(default_factory=list)  # (when, seconds to accept a job)
    kills: int = 0

    def problem(self, text: str) -> None:
        with self.lock:
            self.problems.append(text)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Server:
    process: subprocess.Popen
    url: str


def start_server(folder: Path, model_port: int, database_url: str) -> Server:
    port = _free_port()
    (folder / "tmp").mkdir(exist_ok=True)
    settings = {
        "DOCKET_JOBS_DIR": folder / "jobs", "DOCKET_REVIEW_QUEUE_ENABLED": "true", "DOCKET_REVIEW_DATABASE_URL": database_url,
        "DOCKET_REVIEW_DOCUMENTS": folder / "originals", "DOCKET_LLM_PROVIDER": "openai", "DOCKET_TEXT_MODEL": "stand-in",
        "DOCKET_LLM_BASE_URL": f"http://127.0.0.1:{model_port}/v1", "DOCKET_OCR_BACKEND": "tesseract", "DOCKET_OCR_FALLBACKS": "",
        "DOCKET_OCR_QUALITY_CHECK": "false", "DOCKET_LOG_LEVEL": "ERROR", "DOCKET_API_KEY": "",
        "TMPDIR": folder / "tmp",
    }
    env = {**os.environ, **{k: str(v) for k, v in settings.items()}}
    process = subprocess.Popen([sys.executable, "-c", "from docket.api import run; run()", "--port", str(port)],
                               env=env, cwd=folder, stdout=(folder / f"server-{port}.log").open("w"), stderr=subprocess.STDOUT)
    server = Server(process, f"http://127.0.0.1:{port}")
    for _ in range(300):
        try:
            httpx.get(f"{server.url}/health")
            return server
        except httpx.HTTPError:
            time.sleep(0.1)
    raise SystemExit("the server did not start:\n" + (folder / f"server-{port}.log").read_text()[-3000:])


def _workers(server: Server) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(server.process.pid)], capture_output=True, text=True, check=False).stdout
    return [int(pid) for pid in out.split()]


def kill_workers(servers: list[Server], every_s: float, stop: threading.Event, tally: Tally) -> None:
    while every_s and not stop.wait(every_s):
        workers = _workers(random.choice(servers))
        if workers:
            try:
                os.kill(random.choice(workers), signal.SIGKILL)
                tally.kills += 1
            except ProcessLookupError:
                pass


def _open_files(pid: int) -> int:
    if Path(f"/proc/{pid}/fd").exists():
        return len(list(Path(f"/proc/{pid}/fd").iterdir()))
    out = subprocess.run(["lsof", "-n", "-P", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
    return max(0, len(out.splitlines()) - 1)


def _memory_mb(pids: list[int]) -> int:
    out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join(map(str, pids))], capture_output=True, text=True, check=False).stdout
    return sum(int(kb) for kb in out.split()) // 1024


def sample(servers: list[Server], stop: threading.Event, samples: list[dict]) -> None:
    while not stop.wait(SAMPLE_EVERY_S):
        server, workers = servers[0], _workers(servers[0])
        samples.append({"memory": _memory_mb([server.process.pid]), "files": _open_files(server.process.pid),
                        "workers": len(workers), "worker_memory": _memory_mb(workers) if workers else 0})


def _job_files(numbers: list[str]) -> list[tuple[str, tuple[str, bytes]]]:
    # One in ten states another total than the model reports: it needs a person.
    files = [("files", (f"{n}.txt", PAGE.format(number=n, total="999.00" if n.endswith("7") else "121.00").encode()))
             for n in numbers]
    return [*files, ("files", ("scan.png", SCAN.read_bytes()))] if numbers[0].endswith("0") else files


def _check(job: dict, results: list[dict], numbers: list[str], tally: Tally) -> None:
    by_name = {result["source"]: result for result in results}
    if job["status"] != "completed" or len(results) != len(job["documents"]) or job["counts"]["done"] != len(results):
        tally.problem(f"{job['job_id']}: {job['status']}, {len(results)} of {len(job['documents'])} results, {job['counts']}")
    for result in results:
        number, status = Path(result["source"]).stem, result["status"]
        error = (result.get("error") or {}).get("code")
        with tally.lock:
            tally.documents[error or status] += 1
            if status == "needs_review":
                tally.to_review.add(result["document_id"])
        if error not in (None, "worker_crashed"):
            tally.problem(f"{number}: failed with {result['error']}")
        read = (result.get("extracted") or {}).get("invoice_number")
        if number in numbers and error is None and read not in (number, None):
            tally.problem(f"{number}: holds the result of {read}")
        if number in numbers and error is None and (status == "needs_review") != (number.endswith("7") or read is None):
            tally.problem(f"{number}: {status}, {result['review_reasons']}")
    if missing := {f"{n}.txt" for n in numbers} - set(by_name):
        tally.problem(f"{job['job_id']}: no result for {sorted(missing)}")


def client(index: int, server: Server, started: float, deadline: float, tally: Tally) -> None:
    with httpx.Client(base_url=server.url, timeout=60) as http:
        for turn in range(1_000_000):
            if time.monotonic() > deadline:
                return
            numbers = [f"INV-{index}{turn:05}{n}" for n in range(10)]
            try:
                began = time.monotonic()
                accepted = http.post("/jobs", files=_job_files(numbers), data={"document_type": "invoice"})
                accepted.raise_for_status()
                tally.waits.append((began - started, time.monotonic() - began))
                job = accepted.json()
                while job["status"] not in ("completed", "failed"):
                    if time.monotonic() - began > JOB_TIMEOUT_S:
                        raise TimeoutError(f"{job['job_id']} still {job['status']}: {job['counts']}")
                    time.sleep(0.1)
                    job = http.get(f"/jobs/{job['job_id']}").raise_for_status().json()
                lines = http.get(f"/jobs/{job['job_id']}/results.jsonl").raise_for_status().text.split("\n")
                _check(job, [json.loads(line) for line in lines if line], numbers, tally)
                if turn % 5 == 0:
                    broken = http.post("/process", files={"file": ("x.pdf", b"%PDF-1.7 not really")})
                    if broken.status_code not in (400, 422):
                        tally.problem(f"a broken PDF got {broken.status_code}: {broken.text[:200]}")
            except (httpx.HTTPError, TimeoutError, KeyError, ValueError) as exc:
                tally.problem(f"client {index}: {type(exc).__name__}: {exc}")
                return


def growth(samples: list[dict], key: str) -> tuple[float, float]:
    third = max(1, len(samples) // 3)
    return median(s[key] for s in samples[:third]), median(s[key] for s in samples[-third:])


def _shutdown(servers: list[Server], tally: Tally) -> None:
    for server in servers:
        if server.process.poll() is not None:
            tally.problem(f"a server died with exit code {server.process.returncode}")
            continue
        workers = _workers(server)
        server.process.terminate()
        try:
            server.process.wait(20)
        except subprocess.TimeoutExpired:
            tally.problem("the server did not stop in 20 s")
            server.process.kill()
        time.sleep(0.5)
        if left := [pid for pid in workers if _memory_mb([pid])]:
            tally.problem(f"workers outlived their server: {left}")


def run(args: argparse.Namespace, folder: Path) -> int:
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    database_url = args.database_url or f"sqlite:///{folder / 'reviews.db'}"
    servers = [start_server(folder, model.server_port, database_url) for _ in range(args.servers)]
    tally, samples, stop = Tally(), [], threading.Event()
    helpers = [threading.Thread(target=kill_workers, args=(servers, args.kill_every, stop, tally)),
               threading.Thread(target=sample, args=(servers, stop, samples))]
    started = time.monotonic()
    clients = [threading.Thread(target=client, args=(n + 1, servers[n % len(servers)], started, started + args.minutes * 60, tally))
               for n in range(args.clients)]
    try:
        for thread in (*helpers, *clients):
            thread.start()
        for thread in clients:
            thread.join()
        took = time.monotonic() - started
        stop.set()
        for thread in helpers:
            thread.join()
        queued = int(httpx.get(f"{servers[0].url}/review-queue", params={"limit": 1}).headers["X-Total-Count"])
    finally:
        stop.set()
        _shutdown(servers, tally)
    if queued != len(tally.to_review):
        tally.problem(f"{len(tally.to_review)} documents need review, {queued} are queued")
    lost = tally.documents["worker_crashed"]
    if lost > tally.kills:
        tally.problem(f"{lost} documents lost their worker, {tally.kills} workers were killed")
    left = [path.name for path in (folder / "tmp").iterdir()]
    if left:
        tally.problem(f"{len(left)} temporary files were left: {left[:5]}")
    memory, files, worker_memory = (growth(samples, key) for key in ("memory", "files", "worker_memory"))
    if not args.kill_every and worker_memory[1] - worker_memory[0] > MEMORY_SLACK_MB * samples[-1]["workers"]:
        tally.problem(f"the workers' memory grew from {worker_memory[0]} to {worker_memory[1]} MB")
    if memory[1] - memory[0] > MEMORY_SLACK_MB:
        tally.problem(f"the server's memory grew from {memory[0]} to {memory[1]} MB")
    if files[1] - files[0] > FILES_SLACK:
        tally.problem(f"the server's open files grew from {files[0]} to {files[1]}")

    done = sum(tally.documents.values())
    third = max(1, len(tally.waits) // 3)
    waits = [w for _, w in sorted(tally.waits)]
    print(f"{done} documents in {took:.0f} s ({done / took:.1f} a second), {len(tally.waits)} jobs: {dict(tally.documents)}")
    print(f"workers killed {tally.kills}, queued for review {queued}")
    print(f"server memory {memory[0]} -> {memory[1]} MB, open files {files[0]} -> {files[1]}, "
          f"workers' memory {worker_memory[0]} -> {worker_memory[1]} MB in {samples[-1]['workers']} processes")
    print(f"a job is accepted in {median(waits[:third]) * 1000:.0f} -> {median(waits[-third:]) * 1000:.0f} ms, {max(waits) * 1000:.0f} at most")
    print(*(f"PROBLEM {p}" for p in tally.problems[:30]), sep="\n")
    print("FAILED" if tally.problems else "OK")
    return 1 if tally.problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--minutes", type=float, default=1.0)
    parser.add_argument("--clients", type=int, default=4, help="jobs of ten documents sent at once")
    parser.add_argument("--servers", type=int, default=1, help="server processes sharing one jobs folder")
    parser.add_argument("--kill-every", type=float, default=7.0, metavar="SECONDS",
                        help="kill a worker process this often; 0 never does, which shows whether their memory grows")
    parser.add_argument("--database-url", help="empty review database; default a temporary SQLite file")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="docket-load-") as folder:
        return run(args, Path(folder))


if __name__ == "__main__":
    raise SystemExit(main())
