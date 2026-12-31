"""Worker processes: reused between calls, killed when they hang or crash,
and never able to take the caller, its limits or stray children with them."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from docket import config, limits
from docket.isolation import WorkerCrashed, WorkerPool, WorkersStopped, WorkerTimeout
from tests import isolated_calls as calls

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")


@pytest.fixture
def pool():
    pool = WorkerPool(2)
    yield pool
    pool.close()


def _until(condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def _alive(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout.strip()
    return bool(state) and not state.startswith("Z")


def test_a_worker_answers_and_is_reused(pool):
    assert pool.call(calls.add, 2, 3) == 5
    first = pool.call(calls.pid)
    assert first == pool.call(calls.pid) != os.getpid()


def test_a_worker_has_the_settings_of_its_parent(monkeypatch, pool):
    monkeypatch.setattr(config, "TEXT_MODEL", "chosen-in-a-file")
    assert pool.call(calls.text_model) == "chosen-in-a-file"


def test_exceptions_come_back(pool):
    with pytest.raises(ValueError, match="no such page"):
        pool.call(calls.refuse)
    with pytest.raises(RuntimeError, match="Unpicklable: odd failure"):
        pool.call(calls.refuse_oddly)
    assert pool.call(calls.add, 1, 1) == 2


def test_a_crash_ends_only_its_own_call(pool):
    with pytest.raises(WorkerCrashed, match="SIGABRT"):
        pool.call(calls.crash)
    assert pool.call(calls.add, 1, 1) == 2


def test_a_hung_call_is_killed_with_the_programs_it_started(pool, tmp_path):
    marker = tmp_path / "pids"
    pool.call(calls.add, 1, 1)  # starting up is not part of the two seconds
    with pytest.raises(WorkerTimeout, match="2 s"):
        pool.call(calls.hang, str(marker), timeout=2)
    pids = [int(p) for p in marker.read_text().split()]
    _until(lambda: not any(_alive(p) for p in pids))
    assert pool.call(calls.add, 1, 1) == 2


def test_a_worker_that_died_idle_is_replaced(pool):
    dead = pool.call(calls.pid)
    os.kill(dead, signal.SIGKILL)
    _until(lambda: not _alive(dead))
    assert pool.call(calls.pid) != dead


def test_the_limits_hold_across_workers(monkeypatch, pool):
    monkeypatch.setattr(config, "OCR_CONCURRENCY", 1)
    limits.reset_peaks()
    pool.call(calls.add, 1, 1)
    threads = [threading.Thread(target=pool.call, args=(calls.hold_slot, "ocr", 0.2)) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert limits.peak("ocr") == 1


def test_a_crashed_worker_gives_its_slot_back(monkeypatch, pool):
    monkeypatch.setattr(config, "LLM_CONCURRENCY", 1)
    with pytest.raises(WorkerCrashed):
        pool.call(calls.crash_holding, "llm")
    assert pool.call(calls.hold_slot, "llm", 0.0, timeout=10)


def test_waiting_for_a_slot_does_not_count_as_time_spent(monkeypatch, pool):
    monkeypatch.setattr(config, "LLM_CONCURRENCY", 1)
    pool.call(calls.add, 1, 1)
    with limits.slot("llm"):
        done = []
        waiting = threading.Thread(target=lambda: done.append(pool.call(calls.hold_slot, "llm", 0.0, timeout=1)))
        waiting.start()
        time.sleep(1.5)
    waiting.join(timeout=10)
    assert len(done) == 1


def test_closing_ends_calls_in_progress(tmp_path):
    pool = WorkerPool(1)
    marker, ended = tmp_path / "pids", []

    def call():
        try:
            pool.call(calls.hang, str(marker))
        except WorkersStopped as exc:
            ended.append(exc)

    thread = threading.Thread(target=call)
    thread.start()
    _until(lambda: marker.exists() and marker.read_text())
    pool.close()
    thread.join(timeout=10)
    assert len(ended) == 1
    with pytest.raises(WorkersStopped):
        pool.call(calls.add, 1, 1)


def test_a_worker_ends_when_its_parent_is_killed(tmp_path):
    marker = tmp_path / "pids"
    program = (f"import sys; sys.path[:] = {sys.path!r}\nfrom docket.isolation import WorkerPool\n"
               f"from tests import isolated_calls as calls\nWorkerPool(1).call(calls.hang, {str(marker)!r})")
    parent = subprocess.Popen([sys.executable, "-c", program])
    _until(lambda: marker.exists() and marker.read_text())
    parent.kill()
    parent.wait()
    _until(lambda: not any(_alive(int(p)) for p in marker.read_text().split()))


@pytest.mark.parametrize("ending, error", [("crash", WorkerCrashed), ("hang", WorkerTimeout)])
def test_a_killed_worker_leaves_no_temporary_files(monkeypatch, tmp_path, pool, ending, error):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    pool.call(calls.add, 1, 1)
    with pytest.raises(error):
        pool.call(calls.leave_a_file_and, ending, timeout=2)
    assert list(tmp_path.rglob("page_*")) == []


def test_closing_the_pool_leaves_no_temporary_files(monkeypatch, tmp_path, pool):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    page = pool.call(calls.leave_a_file_and, "return")
    assert tmp_path in Path(page).parents
    pool.close()
    assert list(tmp_path.iterdir()) == []


def test_a_worker_whose_server_was_killed_removes_its_temporary_files(tmp_path):
    program = (f"import sys, time; sys.path[:] = {sys.path!r}\n"
               "from docket.isolation import WorkerPool\nfrom tests import isolated_calls as calls\n"
               "print(WorkerPool(1).call(calls.leave_a_file_and, 'return'), flush=True); time.sleep(300)")
    server = subprocess.Popen([sys.executable, "-c", program], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "TMPDIR": str(tmp_path)})
    assert tmp_path in Path(server.stdout.readline().strip()).parents
    server.kill()
    server.wait()
    _until(lambda: list(tmp_path.iterdir()) == [])
