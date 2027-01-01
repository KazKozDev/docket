"""Stalled hosted models are cut short and retried; local models are given
their full timeout and never retried after one (a laptop can honestly need
minutes for a page)."""
from __future__ import annotations

import httpx
import pytest

from docket import config, llm_client
from docket.catalog import Invoice
from docket.extract import extract_pages


class _Server:
    """Plays back one outcome per request: an exception, or a status code."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.timeouts: list[float] = []

    def __call__(self, url, *, json, headers=None, timeout):
        self.timeouts.append(timeout)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, headers_out = outcome if isinstance(outcome, tuple) else (outcome, {})
        request = httpx.Request("POST", url)
        body = {"message": {"content": '{"ok": true}'}, "prompt_eval_count": 50, "eval_count": 5}
        return httpx.Response(status, json=body, headers=headers_out, request=request)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "LLM_HOSTED_TIMEOUT_S", 60.0)
    monkeypatch.setattr(config, "LLM_RETRIES", 2)
    monkeypatch.setattr(llm_client, "_BACKOFF_S", 0.0)

    def install(*outcomes, model="qwen3:8b"):
        monkeypatch.setattr(config, "TEXT_MODEL", model)
        fake = _Server(*outcomes)
        monkeypatch.setattr(llm_client.httpx, "post", fake)
        return fake

    return install


def test_a_stalled_cloud_model_is_cut_short_and_retried(server):
    fake = server(httpx.ReadTimeout("stalled"), 200, model="deepseek-v4.1-flash:cloud")
    assert llm_client.chat_json("x") == {"ok": True}
    assert fake.timeouts == [60.0, 60.0]


def test_a_local_model_keeps_its_timeout_and_is_not_retried_after_one(server):
    fake = server(httpx.ReadTimeout("slow laptop"), 200)
    with pytest.raises(llm_client.LLMError):
        llm_client.chat_json("x")
    assert fake.timeouts == [config.LLM_TIMEOUT_S]


def test_server_errors_are_retried_for_every_model(server):
    fake = server(502, 503, 200)
    assert llm_client.chat_json("x") == {"ok": True}
    assert len(fake.timeouts) == 3


def test_retries_run_out(server):
    fake = server(httpx.ReadTimeout("a"), httpx.ReadTimeout("b"), httpx.ReadTimeout("c"), model="gemma4:31b-cloud")
    with pytest.raises(llm_client.LLMError):
        llm_client.chat_json("x")
    assert len(fake.timeouts) == 3


def test_client_errors_are_not_retried(server):
    fake = server(400, 200, model="deepseek-v4.1-flash:cloud")
    with pytest.raises(llm_client.LLMError):
        llm_client.chat_json("x")
    assert len(fake.timeouts) == 1


@pytest.mark.parametrize("base_url, hosted", [
    ("https://api.mistral.ai/v1", True),
    ("http://localhost:8000/v1", False),
    ("http://127.0.0.1:8000/v1", False),
])
def test_openai_compatible_endpoints_are_hosted_unless_local(base_url, hosted):
    assert llm_client.OpenAICompatibleBackend(base_url=base_url).hosted is hosted


def test_retry_after_is_honoured_and_capped(monkeypatch, server):
    slept = []
    monkeypatch.setattr(llm_client.time, "sleep", slept.append)
    server((429, {"Retry-After": "7"}), (503, {"Retry-After": "3600"}), 200)
    assert llm_client.chat_json("x") == {"ok": True}
    assert slept == [7.0, llm_client._MAX_RETRY_AFTER_S]


def test_retry_after_as_an_http_date():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    resp = httpx.Response(429, headers={"Retry-After": when})
    assert 25 <= llm_client._retry_delay(0, resp) <= 30


def test_backoff_without_retry_after_grows_with_jitter(monkeypatch):
    monkeypatch.setattr(llm_client, "_BACKOFF_S", 2.0)
    first = [llm_client._retry_delay(0) for _ in range(50)]
    third = [llm_client._retry_delay(2) for _ in range(50)]
    assert all(1.0 <= d <= 3.0 for d in first) and len(set(first)) > 1
    assert all(4.0 <= d <= 12.0 for d in third)


def test_provider_token_counts_are_recorded(server):
    server(200)
    llm_client.usage.reset()
    llm_client.chat_json("x")
    assert (llm_client.usage.input_tokens, llm_client.usage.output_tokens) == (50, 5)
    assert llm_client.usage.models == ["qwen3:8b"]



def test_the_default_retries_outlast_a_one_minute_rate_limit(monkeypatch):
    monkeypatch.setattr(llm_client, "_BACKOFF_S", 2.0)
    monkeypatch.setattr(llm_client.random, "uniform", lambda low, high: 1.0)
    retries = next(s.default for s in config.SETTINGS if s.name == "LLM_RETRIES")
    waits = [llm_client._retry_delay(attempt) for attempt in range(retries)]
    assert 60 <= sum(waits) <= 90
    assert llm_client._retry_delay(9) <= llm_client._MAX_RETRY_AFTER_S


@pytest.mark.parametrize("outcomes, model", [
    ([429, 429, 429], "qwen3:8b"),
    ([401], "qwen3:8b"),
    ([httpx.ConnectError("down")] * 3, "qwen3:8b"),
    ([httpx.ReadTimeout("stalled")] * 3, "gemma4:31b-cloud"),
])
def test_a_request_that_was_refused_or_retried_is_not_sent_again_by_extraction(server, outcomes, model):
    fake = server(*outcomes, 200, model=model)
    instance, attempts = extract_pages(["INVOICE INV-7"], Invoice)
    assert instance is None and attempts == 1
    assert len(fake.timeouts) == len(outcomes)


def test_a_slow_local_model_gets_another_attempt_from_extraction(server):
    # The first request may only have waited for the model to load.
    fake = server(httpx.ReadTimeout("loading"), 401)
    assert extract_pages(["INVOICE INV-7"], Invoice) == (None, 2)
    assert len(fake.timeouts) == 2


def test_extraction_waits_after_a_failed_request_but_not_after_a_bad_answer(monkeypatch):
    waits = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    monkeypatch.setattr(llm_client, "_BACKOFF_S", 2.0)
    monkeypatch.setattr(llm_client.random, "uniform", lambda low, high: 1.0)
    outcomes = [RuntimeError("busy"), "not json", RuntimeError("busy")]

    class Own:
        text_model, vision_model = "own", ""

        def generate_json(self, prompt, *, schema, timeout):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return llm_client.LLMReply(outcome)

    with llm_client.use_backend(Own()):
        assert extract_pages(["INVOICE INV-7"], Invoice, max_retries=2) == (None, 3)
    assert waits == [2.0]


def test_a_local_server_that_is_not_running_is_given_up_on_soon(monkeypatch, server):
    fake = server(*[httpx.ConnectError("refused")] * 6)
    monkeypatch.setattr(config, "LLM_RETRIES", 5)
    with pytest.raises(llm_client.LLMRequestError):
        llm_client.chat_json("x")
    assert len(fake.timeouts) == 3


def test_once_the_provider_gave_up_other_requests_get_one_attempt(server):
    fake = server(429, 429, 429, 429, 200, 502, 200)
    llm_client.usage.reset()
    for _ in range(2):
        with pytest.raises(llm_client.LLMRequestError):
            llm_client.chat_json("x")
    assert len(fake.timeouts) == 4  # three attempts, then one
    assert llm_client.chat_json("x") == {"ok": True}  # it is back, and so are the retries
    assert llm_client.chat_json("x") == {"ok": True}
    assert len(fake.timeouts) == 7


def test_a_scan_does_not_wait_for_a_dead_provider_page_by_page(monkeypatch, tmp_path):
    from docket import OcrOptions, ProcessOptions, process_document
    from docket.layout import RawWord, build_page
    from docket.ocr.base import BackendStatus, Capabilities, OcrBackend

    class Engine(OcrBackend):
        name = "stub"
        capabilities = Capabilities(
            confidence=False, word_coordinates=True, lines=False, tables=False, rotation=False, inputs=["image"])

        def availability(self):
            return BackendStatus(name=self.name, available=True)

        def recognize_page(self, page):
            words = [RawWord(f"word{n}", 5, n * 10, 55, n * 10 + 8, 0.95, n) for n in range(500)]
            return build_page(page_number=page.number, width=60, height=5000, unit="px", backend=self.name, words=words,
                              confidence=0.95)

    from PIL import Image

    pages = [Image.new("RGB", (60, 60), "white") for _ in range(4)]
    pages[0].save(tmp_path / "scan.tiff", save_all=True, append_images=pages[1:])
    monkeypatch.setattr(config, "LLM_RETRIES", 2)
    waits, sent = [], []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)

    def refuse(url, **kwargs):
        sent.append(url)
        return httpx.Response(429, request=httpx.Request("POST", url))

    monkeypatch.setattr(llm_client.httpx, "post", refuse)
    result = process_document(tmp_path / "scan.tiff", ProcessOptions(
        document_type="invoice", ocr=OcrOptions(backend=Engine(), fallbacks=["vlm"])))
    assert result.needs_review
    assert len(sent) > 4 and len(waits) == 2
