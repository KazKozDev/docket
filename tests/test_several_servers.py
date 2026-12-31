"""Several API processes on one jobs folder: one of them runs each job, one
job is made for each idempotency key, and the jobs of a process that died are
picked up by another."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import time

import pytest

from docket import api, config, job_runner, job_store
from docket.server_work import ServerWork


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(config, "JOB_RETENTION_DAYS", 0)
    monkeypatch.setattr(job_runner, "_work", ServerWork())


def _job(tmp_path, key=None):
    upload = job_store.incoming_dir() / "a.txt"
    upload.write_text("INVOICE")
    return job_store.create([("a.txt", upload)], job_store.JobOptions(), idempotency_key=key)[0]


def _python(tmp_path, code: str) -> subprocess.Popen:
    program = f"from pathlib import Path\nfrom docket import config, job_store\nconfig.JOBS_DIR = Path({str(tmp_path / 'jobs')!r})\n"
    return subprocess.Popen([sys.executable, "-c", program + textwrap.dedent(code)], stdout=subprocess.PIPE, text=True)


def _hold(tmp_path, job_id: str) -> subprocess.Popen:
    holder = _python(tmp_path, f"""
        import time
        with job_store.claim({job_id!r}) as mine:
            print(mine, flush=True)
            time.sleep(60)
        """)
    assert holder.stdout.readline().strip() == "True"
    return holder


def test_a_job_another_process_runs_is_left_alone_until_that_process_dies(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(job_runner, "_run_batch", lambda job: ran.append(job.job_id))
    job = _job(tmp_path)
    holder = _hold(tmp_path, job.job_id)
    try:
        assert job_runner._run_claimed(job.job_id).status == "queued" and ran == []
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
    assert job_runner._run_claimed(job.job_id).status == "completed" and ran == [job.job_id]


def test_a_job_that_finished_while_it_waited_is_not_run_again(tmp_path, monkeypatch):
    monkeypatch.setattr(job_runner, "_run_batch", lambda job: pytest.fail("ran a finished job"))
    job = _job(tmp_path)
    job_store.update(job.job_id, status="completed")
    assert job_runner._run_claimed(job.job_id).status == "completed"


def test_one_key_makes_one_job_across_processes(tmp_path):
    code = """
        import sys
        for n in range(20):
            path = job_store.incoming_dir() / f"{sys.argv[0]}{__import__('os').getpid()}-{n}.txt"
            path.write_text("x")
            print(job_store.create([("a.txt", path)], job_store.JobOptions(), idempotency_key=f"key-{n}")[0].job_id)
        """
    servers = [_python(tmp_path, code) for _ in range(3)]
    made = [server.communicate(timeout=60)[0].split() for server in servers]
    assert len(made[0]) == 20 and made[0] == made[1] == made[2]
    assert len(job_store.all_jobs()) == 20


def test_a_running_server_picks_up_jobs_left_by_another(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(config, "API_KEY", None)
    monkeypatch.setattr(job_runner, "_RESCAN_S", 0.05)
    monkeypatch.setattr(job_runner, "_run_batch", lambda job: None)
    with TestClient(api.app) as client:
        job = _job(tmp_path)  # stored by a process that then died
        deadline = time.monotonic() + 10
        while client.get(f"/jobs/{job.job_id}").json()["status"] != "completed":
            assert time.monotonic() < deadline
            time.sleep(0.02)


def test_removing_expired_jobs_tolerates_one_already_gone(tmp_path, monkeypatch):
    job = _job(tmp_path)
    job_store._write(job.model_copy(update={"status": "completed", "updated_at": "2020-01-01T00:00:00+00:00"}))
    real = job_store.shutil.rmtree

    def removed_twice(path, *args, **kwargs):
        real(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(job_store.shutil, "rmtree", removed_twice)
    assert job_store.remove_expired(1) == [job.job_id]
