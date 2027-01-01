"""The same file sent twice is read once, or marked where it has to be read again."""
import pytest

from docket import job_store
from docket.job_store import JobCounts, JobOptions
from tests.factories import make_result


@pytest.fixture(autouse=True)
def jobs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(job_store.config, "JOBS_DIR", tmp_path / "jobs")


def _send(*contents: str, key: str | None = None, **options):
    staged = []
    for n, content in enumerate(contents):
        path = job_store.incoming_dir() / f"{n}.txt"
        path.write_text(content)
        staged.append((f"{content}.txt", path))
    return job_store.create(staged, JobOptions(**options), idempotency_key=key)


def _marks(job) -> list[tuple[str, int] | None]:
    return [d.duplicate_of and (d.duplicate_of.job_id, d.duplicate_of.index) for d in job.documents]


@pytest.mark.parametrize("status", ["queued", "running", "completed"])
def test_the_same_files_sent_again_return_the_first_job(status):
    first, _ = _send("a", "b")
    job_store.update(first.job_id, status=status)
    again, created = _send("a", "b")
    assert (again.job_id, created) == (first.job_id, False)
    assert list(job_store.incoming_dir().iterdir()) == []


@pytest.mark.parametrize("changes", [{"status": "failed"}, {"status": "completed", "counts": JobCounts(total=1, done=1, failed=1)}])
def test_a_job_that_failed_can_be_sent_again(changes):
    first, _ = _send("a")
    job_store.update(first.job_id, **changes)
    again, created = _send("a")
    assert created and again.job_id != first.job_id
    assert _marks(again) == [None]  # nothing was read the first time


def test_other_options_or_a_new_key_read_the_file_again_and_say_so():
    first, _ = _send("a")
    for again, created in (_send("a", document_type="receipt"), _send("a", key="again")):
        assert created and _marks(again) == [(first.job_id, 0)]


def test_a_repeated_file_among_new_ones_is_marked():
    first, _ = _send("a", "b")
    second, created = _send("c", "b", "c")
    assert created and _marks(second) == [None, (first.job_id, 1), (second.job_id, 0)]


@pytest.mark.parametrize("status", ["completed", "failed"])
def test_files_sent_again_after_a_failure_are_marked_where_they_were_read(status):
    first, _ = _send("a", "b")
    lines = [make_result(source=f"{n:05d}.txt", status=s).model_dump_json() for n, s in enumerate(("succeeded", "failed"))]
    job_store.results_path(first.job_id).write_text("\n".join(lines) + "\n")
    job_store.update(first.job_id, status=status, counts=JobCounts(total=2, done=2, succeeded=1, failed=1))
    again, created = _send("a", "b")
    assert created and _marks(again) == [(first.job_id, 0), None]


def test_a_known_key_still_returns_its_job():
    first, _ = _send("a", key="k")
    again, created = _send("other", key="k")
    assert (again.job_id, created) == (first.job_id, False)


def test_a_job_written_before_hashes_existed_is_still_read():
    first, _ = _send("a")
    path = job_store.job_dir(first.job_id) / "job.json"
    old = first.model_copy(update={"documents": [d.model_copy(update={"sha256": None}) for d in first.documents]})
    path.write_text(old.model_dump_json(exclude_none=True))
    _, created = _send("a")
    assert created
