"""A model that repeats itself: a line of dots on a receipt made one print dots
until the time ran out."""
import httpx
import pytest

from docket import config, llm_client

PROVIDERS = ["omlx", "ollama", "openai", "deepseek"]


@pytest.fixture
def server(monkeypatch):
    """Answers both APIs; `cut` makes every answer one that ran into its limit."""
    state = {"cut": False, "requests": []}
    monkeypatch.setattr(config, "TEXT_MODEL", "text")
    monkeypatch.setattr(config, "VISION_MODEL", "eyes")
    monkeypatch.setattr(config, "ENABLE_THINKING", False)
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://localhost:1/v1")

    def post(url, *, json, headers=None, timeout):
        state["requests"].append(json)
        reason = "length" if state["cut"] else "stop"
        message = {"content": '{"ok": true}'}
        body = ({"message": message, "done_reason": reason} if url.endswith("/api/chat")
                else {"choices": [{"message": message, "finish_reason": reason}]})
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(llm_client.httpx, "post", post)
    return state


@pytest.mark.parametrize("provider", PROVIDERS)
def test_half_a_page_is_not_taken_for_the_page(server, monkeypatch, provider):
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    assert llm_client.vision_transcribe(b"png")
    server["cut"] = True
    with pytest.raises(llm_client.LLMAnswerError, match="cut off"):
        llm_client.vision_transcribe(b"png")
    assert not llm_client.usage.unanswered  # the model is up: it is this page that failed


def _limit(request: dict) -> int | None:
    return request.get("max_tokens") or request.get("options", {}).get("num_predict")


@pytest.mark.parametrize("provider", ["omlx", "ollama"])
def test_a_local_page_has_a_length_limit_and_an_extraction_none(server, monkeypatch, provider):
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    llm_client.vision_transcribe(b"png")
    llm_client.chat_json("x")
    assert [_limit(request) for request in server["requests"]] == [llm_client.MAX_PAGE_TOKENS, None]


@pytest.mark.parametrize("provider", ["omlx", "ollama"])
def test_thinking_does_not_count_against_the_page(server, monkeypatch, provider):
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    monkeypatch.setattr(config, "ENABLE_THINKING", True)
    llm_client.vision_transcribe(b"png")
    assert _limit(server["requests"][0]) is None


@pytest.mark.parametrize("provider", ["openai", "deepseek"])
def test_other_servers_keep_their_own_limit(server, monkeypatch, provider):
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    llm_client.vision_transcribe(b"png")
    assert _limit(server["requests"][0]) is None
