"""Shared fixtures."""
from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import uuid4

# Hermetic LLM settings, set before docket reads the environment: tests stub
# the model calls, and a model a developer happens to run locally must never
# answer the ones they don't stub (tests would pass there and fail in CI).
os.environ.update({
    "DOCKET_LLM_PROVIDER": "ollama",
    "OLLAMA_HOST": "http://127.0.0.1:9",
    "DOCKET_TEXT_MODEL": "test-text-model",
    "DOCKET_VISION_MODEL": "test-vision-model",
    "DOCKET_LLM_RETRIES": "0",
    "DOCKET_WORKER_PROCESSES": "0",  # stubs do not reach another process
})

import pytest

from docket import export as export_module
from docket import llm_client
from docket.catalog import Invoice, Receipt


@pytest.fixture(autouse=True)
def no_retry_pauses(monkeypatch):
    """Stubbed failures are retried at once, and end with their test."""
    llm_client.usage.reset()
    monkeypatch.setattr(llm_client, "_BACKOFF_S", 0.0)


@pytest.fixture
def json_format(monkeypatch) -> str:
    """A plain JSON export format, for tests of export_document itself rather
    than of any one format. Registered for this test only."""
    monkeypatch.setattr(export_module, "_REGISTRY", dict(export_module._REGISTRY))
    export_module.register_exporter(
        "plain-json", lambda doc: doc.model_dump(mode="json"), accepts=(Invoice, Receipt),
        media_type="application/json",
    )
    return "plain-json"


@pytest.fixture(params=["sqlite", "postgresql"])
def queue(request, tmp_path) -> Iterator[str]:
    """The URL of an empty review database, on each engine docket supports.
    PostgreSQL needs a server: DOCKET_TEST_POSTGRES_URL names it, and each test
    gets a database of its own there."""
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'reviews.db'}"
        return
    server = os.environ.get("DOCKET_TEST_POSTGRES_URL")
    if not server:
        pytest.skip("DOCKET_TEST_POSTGRES_URL is not set")
    from sqlalchemy import create_engine, make_url, text

    from docket import review_queue

    name = f"docket_test_{uuid4().hex}"
    url = make_url(server).set(drivername="postgresql+psycopg")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {name}"))
    target = make_url(server).set(database=name).render_as_string(hide_password=False)
    yield target
    engine = review_queue._ENGINES.pop(target, None)
    if engine is not None:
        engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
    admin.dispose()
