"""oMLX: an OpenAI-compatible server for Apple Silicon, with its own switch
for thinking and a model list that says which models read images."""
import httpx
import pytest

from docket import OMLXBackend, config, llm_client


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "omlx")
    monkeypatch.setattr(config, "OMLX_HOST", "http://localhost:8000")
    monkeypatch.setattr(config, "LLM_API_KEY", None)
    monkeypatch.setattr(config, "TEXT_MODEL", "text")
    monkeypatch.setattr(config, "VISION_MODEL", "eyes")


@pytest.fixture
def sent(monkeypatch):
    requests = []

    def post(url, *, json, headers=None, timeout):
        requests.append({"url": url, "timeout": timeout, "headers": headers, **json})
        body = {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(llm_client.httpx, "post", post)
    return requests


@pytest.mark.parametrize("think", [False, True])
def test_the_thinking_setting_reaches_text_and_vision_requests(sent, monkeypatch, think):
    monkeypatch.setattr(config, "ENABLE_THINKING", think)
    assert llm_client.chat_json("x", schema={"type": "object"}) == {"ok": True}
    llm_client.vision_transcribe(b"png")
    assert [(r["model"], r["chat_template_kwargs"]) for r in sent] == [
        ("text", {"enable_thinking": think}), ("eyes", {"enable_thinking": think})]
    assert sent[0]["response_format"]["type"] == "json_schema" and "response_format" not in sent[1]


@pytest.mark.parametrize("host", ["http://mac.local:8000", "http://mac.local:8000/", "http://mac.local:8000/v1"])
def test_another_mac_is_still_a_slow_local_model(sent, monkeypatch, host):
    monkeypatch.setattr(config, "OMLX_HOST", host)
    monkeypatch.setattr(config, "LLM_HOSTED_TIMEOUT_S", 5.0)
    llm_client.chat_json("x")
    assert sent[0]["url"] == "http://mac.local:8000/v1/chat/completions" and sent[0]["timeout"] > 5


def test_arguments_win_over_the_settings(sent):
    with llm_client.use_backend(OMLXBackend(host="http://other:1", api_key="k", text_model="t", think=True)):
        llm_client.chat_json("x")
    [request] = sent
    assert request["url"].startswith("http://other:1/v1/") and request["model"] == "t"
    assert request["headers"] == {"Authorization": "Bearer k"} and request["chat_template_kwargs"] == {"enable_thinking": True}


def test_only_models_that_fit_the_work_are_listed(monkeypatch):
    models = [{"id": "text", "model_type": "llm"}, {"id": "eyes", "model_type": "vlm"}, {"id": "vectors", "model_type": "embedding"}]

    def get(url, **_kwargs):
        assert url == "http://localhost:8000/v1/models"
        return httpx.Response(200, json={"data": models}, request=httpx.Request("GET", url))

    monkeypatch.setattr(llm_client.httpx, "get", get)
    assert llm_client.list_models() == ["eyes", "text"]
    assert llm_client.list_models(vision_only=True) == ["eyes"]


def test_a_server_that_is_off_offers_no_models(monkeypatch):
    def get(*_args, **_kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(llm_client.httpx, "get", get)
    assert llm_client.list_models() == []
