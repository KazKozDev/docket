"""DeepSeek's own API: JSON mode, its own switch for thinking, its own key."""
import httpx
import pytest

from docket import DeepSeekBackend, config, llm_client


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(config, "DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.setattr(config, "LLM_API_KEY", None)
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://somewhere.else/v1")
    monkeypatch.setattr(config, "TEXT_MODEL", "deepseek-flash")
    monkeypatch.setattr(config, "VISION_MODEL", "deepseek-flash")


@pytest.fixture
def sent(monkeypatch):
    requests = []

    def post(url, *, json, headers=None, timeout):
        requests.append({"url": url, "timeout": timeout, "headers": headers, **json})
        body = {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(llm_client.httpx, "post", post)
    return requests


@pytest.mark.parametrize(("think", "switch"), [(False, "disabled"), (True, "enabled")])
def test_requests_go_to_deepseek_in_json_mode(sent, monkeypatch, think, switch):
    monkeypatch.setattr(config, "ENABLE_THINKING", think)
    llm_client.chat_json("x", schema={"type": "object"})
    llm_client.vision_transcribe(b"png")
    assert {r["url"] for r in sent} == {"https://api.deepseek.com/chat/completions"}
    assert [r["thinking"] for r in sent] == [{"type": switch}] * 2
    assert sent[0]["response_format"] == {"type": "json_object"} and "response_format" not in sent[1]
    assert sent[0]["headers"] == {"Authorization": "Bearer ds-key"}
    assert sent[0]["timeout"] <= config.LLM_HOSTED_TIMEOUT_S


def test_a_key_given_to_docket_wins_over_the_shells(sent, monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "docket-key")
    llm_client.chat_json("x")
    with llm_client.use_backend(DeepSeekBackend(api_key="mine", text_model="deepseek-v4-pro", think=True)):
        llm_client.chat_json("x")
    assert [r["headers"]["Authorization"] for r in sent] == ["Bearer docket-key", "Bearer mine"]
    assert sent[1]["model"] == "deepseek-v4-pro" and sent[1]["thinking"] == {"type": "enabled"}


def test_its_models_are_listed(monkeypatch):
    def get(url, **_kwargs):
        assert url == "https://api.deepseek.com/models"
        return httpx.Response(200, json={"data": [{"id": "deepseek-flash"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(llm_client.httpx, "get", get)
    assert llm_client.list_models() == ["deepseek-flash"]
