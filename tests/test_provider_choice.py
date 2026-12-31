"""Docket favours no model provider: until one is chosen, it says so."""
from __future__ import annotations

import pytest

from docket import OllamaBackend, ProcessOptions, config, llm_client
from docket.errors import ConfigurationError
from docket.ocr import get_ocr_backend
from docket.options import resolve


@pytest.fixture
def no_provider(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", None)


def test_no_provider_is_the_default():
    assert config.load(environ={}).values["LLM_PROVIDER"] is None
    assert config.load(environ={"DOCKET_LLM_PROVIDER": ""}).errors == []


def test_processing_without_a_provider_names_every_way_to_choose_one(no_provider):
    with pytest.raises(ConfigurationError) as error:
        resolve(ProcessOptions())
    for hint in ("DOCKET_LLM_PROVIDER", "openai", "ollama", "ProcessOptions(llm="):
        assert hint in str(error.value)


def test_a_backend_passed_in_code_needs_no_provider(no_provider):
    backend = OllamaBackend(text_model="m", vision_model="")
    assert resolve(ProcessOptions(llm=backend, ocr={"fallbacks": []})).llm is backend


def test_listing_ocr_backends_works_without_a_provider(no_provider):
    status = get_ocr_backend("vlm").availability()
    assert not status.available
    assert "DOCKET_LLM_PROVIDER" in status.reason


def test_no_models_are_offered_without_a_provider(no_provider):
    assert llm_client.list_models() == []
