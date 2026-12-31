"""The HTTP server with real worker processes, a real job and a stand-in model
server: what happens to it, and to the other documents, when one document
crashes or hangs its worker."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from docket import api, config, job_store
from tests.test_http_api import INVOICE, PAYLOAD, _wait

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="worker processes need POSIX")

FAKE_TESSERACT = """#!/bin/sh
case "$1" in
  --list-langs) echo "List of available languages (2):"; echo eng; echo osd; exit 0;;
  --version) echo "tesseract 5.3.0"; exit 0;;
esac
echo $$ >> "{marker}"
{action}
"""


class _Model(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"choices": [{"message": {"content": json.dumps(PAYLOAD)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server(tmp_path, monkeypatch):
    model = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    settings = {
        "WORKER_PROCESSES": 2, "DOCUMENT_TIMEOUT_S": 30.0, "API_KEY": None, "JOBS_DIR": tmp_path / "jobs",
        "REVIEW_QUEUE_ENABLED": False, "OCR_BACKEND": "tesseract", "OCR_FALLBACKS": [], "TEXT_MODEL": "stand-in",
        "LLM_PROVIDER": "openai", "LLM_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1",
    }
    for name, value in settings.items():
        monkeypatch.setattr(config, name, value)
    yield
    model.shutdown()
    model.server_close()


def _fake_tesseract(tmp_path, monkeypatch, action: str):
    marker, program = tmp_path / "pids", tmp_path / "bin" / "tesseract"
    program.parent.mkdir()
    program.write_text(FAKE_TESSERACT.format(marker=marker, action=action))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    return marker


def _image(tmp_path) -> bytes:
    from PIL import Image

    path = tmp_path / "scan.png"
    Image.new("RGB", (200, 200), "white").save(path)
    return path.read_bytes()


def _run_job(client, tmp_path):
    files = [("files", ("scan.png", _image(tmp_path))), ("files", ("inv.txt", INVOICE.encode()))]
    job = client.post("/jobs", files=files, data={"document_type": "invoice"}).json()
    _until(lambda: client.get(f"/jobs/{job['job_id']}").json()["status"] != "queued")
    assert client.get("/health").status_code == 200  # answers while the document hangs
    done = _wait(client, job["job_id"], timeout=60)
    return done, [client.get(f"/jobs/{job['job_id']}/results/{n}").json() for n in (0, 1)]


def _until(condition, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_a_document_that_kills_its_worker_fails_alone(server, tmp_path, monkeypatch):
    # The fake engine kills the process that called it, as a crash in native code does.
    _fake_tesseract(tmp_path, monkeypatch, "kill -SEGV $PPID; sleep 5")
    with TestClient(api.app) as client:
        job, (scan, text) = _run_job(client, tmp_path)
    assert (scan["status"], scan["error"]["code"]) == ("failed", "worker_crashed")
    assert "SIGSEGV" in scan["error"]["message"] and scan["document_id"].startswith("doc_")
    assert text["status"] == "succeeded", text
    assert (job["status"], job["counts"]["failed"], job["counts"]["succeeded"]) == ("completed", 1, 1)


def test_a_document_that_hangs_is_stopped_with_its_engine(server, tmp_path, monkeypatch):
    marker = _fake_tesseract(tmp_path, monkeypatch, "exec sleep 300")
    monkeypatch.setattr(config, "DOCUMENT_TIMEOUT_S", 8.0)
    with TestClient(api.app) as client:
        _job, (scan, text) = _run_job(client, tmp_path)
    assert (scan["status"], scan["error"]["code"]) == ("failed", "timeout")
    assert text["status"] == "succeeded", text
    _until(lambda: all(_gone(int(pid)) for pid in marker.read_text().split()))


def test_a_broken_pdf_is_refused_by_a_worker(server):
    with TestClient(api.app) as client:
        response = client.post("/process", files={"file": ("x.pdf", b"%PDF-1.4 broken")})
    assert response.status_code == 400 and response.json()["error"]["code"] == "unreadable_pdf"


def test_stopping_the_server_does_not_wait_for_a_hung_document(server, tmp_path, monkeypatch):
    marker = _fake_tesseract(tmp_path, monkeypatch, "exec sleep 300")
    with TestClient(api.app) as client:
        client.post("/jobs", files=[("files", ("scan.png", _image(tmp_path)))])
        _until(lambda: marker.exists() and marker.read_text().strip())
        stopped = time.monotonic()
    assert time.monotonic() - stopped < 10
    [job] = job_store.unfinished()
    assert all(path.exists() for path in job_store.document_paths(job))
    assert job_store.starts(job.job_id, "00000.png") == 0
