"""A model that does not answer is a failure with its reason, not a document
somebody has to review."""
import json
import time

import httpx
import pytest

from docket import LLMError, ProcessOptions, config, llm_client, process_document
from docket import extract as extract_module
from docket.llm_client import LLMReply, LLMRequestError
from tests.test_http_api import (  # noqa: F401 - a fixture
    INVOICE,
    PAYLOAD,
    _files,
    _wait,
    client,
)

LIMIT = "you have reached your monthly usage limit"


class Backend:
    """Raises or answers as told, the last item for ever."""

    text_model, vision_model = "m", "m"

    def __init__(self, *answers, transcript=None):
        self.answers, self.transcript = list(answers), transcript

    def generate_json(self, prompt, *, schema, timeout):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return LLMReply(json.dumps(answer), 1, 1)

    def transcribe_image(self, image, *, mime, prompt, timeout):
        if isinstance(self.transcript, Exception):
            raise self.transcript
        return LLMReply(self.transcript, 1, 1)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)


def _read(tmp_path, backend, **options):
    path = tmp_path / "invoice.txt"
    path.write_text(INVOICE)
    return process_document(path, ProcessOptions(llm=backend, ocr={"fallbacks": []}, **options))


@pytest.mark.parametrize("error", [LLMRequestError(LIMIT, status=429), LLMRequestError("no connection"), LLMError("timed out")])
@pytest.mark.parametrize("options", [{}, {"document_type": "invoice"}])
def test_a_model_that_does_not_answer_fails_the_document(tmp_path, error, options):
    result = _read(tmp_path, Backend(error), **options)
    assert (result.status, result.error.code, result.error.stage) == ("failed", "model_unavailable", "extract")
    assert str(error) in result.error.message


@pytest.mark.parametrize("answer", [{"nonsense": 1}, LLMRequestError("refused content", status=400)])
def test_a_document_the_model_cannot_read_still_goes_to_a_person(tmp_path, answer):
    result = _read(tmp_path, Backend(answer), document_type="invoice")
    assert (result.status, result.error) == ("needs_review", None)


def test_one_refusal_before_an_answer_is_no_failure(tmp_path):
    result = _read(tmp_path, Backend(LLMError("timed out"), PAYLOAD), document_type="invoice")
    assert result.error is None and result.extracted["invoice_number"] == PAYLOAD["invoice_number"]


def test_a_scan_nobody_could_read_names_the_model(tmp_path, monkeypatch):
    from PIL import Image

    path = tmp_path / "scan.png"
    Image.new("RGB", (300, 300), "white").save(path)
    options = ProcessOptions(llm=Backend(PAYLOAD, transcript=LLMRequestError(LIMIT, status=429)), ocr={"backend": "vlm", "fallbacks": []})
    result = process_document(path, options)
    assert (result.status, result.error.code, result.error.stage) == ("failed", "model_unavailable", "acquire")
    assert LIMIT in result.error.message


def test_a_refused_second_reading_does_not_replace_the_first(tmp_path, monkeypatch):
    from docket import pipeline

    wrong = {**PAYLOAD, "total_amount": 999.0}
    monkeypatch.setattr(pipeline, "_uses_ocr", lambda _acquisition: True)
    monkeypatch.setattr(pipeline, "looks_garbled", lambda _text: False)
    path = tmp_path / "invoice.txt"
    path.write_text(INVOICE)
    backend = Backend(wrong, LLMRequestError(LIMIT, status=429))
    result = process_document(path, ProcessOptions(llm=backend, document_type="invoice", ocr={"fallbacks": ["vlm"]}))
    assert result.error is None and result.needs_review
    assert result.extracted["total_amount"] == 999.0


@pytest.mark.parametrize("body", [{"error": LIMIT}, {"error": {"message": LIMIT}}, {"message": LIMIT}])
def test_the_providers_own_reason_is_kept(body):
    request = httpx.Request("POST", "https://host/v1")
    response = httpx.Response(429, json=body, request=request)
    error = llm_client._request_error("Model", httpx.HTTPStatusError("x", request=request, response=response), hosted=True)
    assert "429" in str(error) and LIMIT in str(error)


@pytest.mark.parametrize(("status", "content"), [(400, b'{"error": "secret text of the document"}'), (502, b"<html>secret</html>")])
def test_a_refusal_about_the_prompt_or_without_a_reason_is_not_quoted(status, content):
    request = httpx.Request("POST", "https://host/v1")
    response = httpx.Response(status, content=content, request=request)
    error = llm_client._request_error("Model", httpx.HTTPStatusError("x", request=request, response=response), hosted=True)
    assert str(status) in str(error) and "secret" not in str(error)


def test_the_same_file_is_read_once_the_model_is_back(client, monkeypatch):  # noqa: F811
    def send():
        files = _files(("a.txt", INVOICE.encode()))
        return _wait(client, client.post("/jobs", files=files, data={"document_type": "invoice"}).json()["job_id"])

    def refuse(*_args, **_kwargs):
        llm_client._call(Backend(LLMRequestError(LIMIT, status=429)).generate_json, "", schema=None, timeout=1)

    monkeypatch.setattr(config, "REVIEW_QUEUE_ENABLED", True)
    monkeypatch.setattr(extract_module, "chat_json", refuse)
    first = send()
    assert first["counts"]["failed"] == 1
    assert client.get("/review-queue").json() == []
    monkeypatch.setattr(extract_module, "chat_json", lambda *_a, **_k: PAYLOAD)
    again = send()
    assert again["job_id"] != first["job_id"] and again["counts"]["succeeded"] == 1
    assert again["documents"][0].get("duplicate_of") is None
