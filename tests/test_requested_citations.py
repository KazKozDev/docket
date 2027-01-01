"""Citations are optional in a document but not in what the model is asked for:
local models leave out what the schema does not require."""
import json

from docket import config
from docket import extract as extract_module
from docket.catalog import Invoice
from tests.test_http_api import INVOICE, PAYLOAD


def _asked(monkeypatch, pages, answers):
    asked = []

    def chat(prompt, *, schema=None):
        asked.append((prompt, schema))
        return answers[min(len(asked), len(answers)) - 1]

    monkeypatch.setattr(extract_module, "chat_json", chat)
    instance, _ = extract_module.extract_pages(pages, Invoice)
    return instance, asked


def test_a_short_document_is_asked_for_citations_in_the_prompt_and_the_schema(monkeypatch):
    _, [(prompt, schema)] = _asked(monkeypatch, [INVOICE], [PAYLOAD])
    assert "field_locations" in schema["required"] and "invoice_number" in schema["required"]
    assert json.dumps(schema, ensure_ascii=False) in prompt
    assert "field_locations" not in Invoice.model_json_schema()["required"]


def test_an_answer_without_them_is_still_a_document(monkeypatch):
    bare = {name: value for name, value in PAYLOAD.items() if name != "field_locations"}
    instance, asked = _asked(monkeypatch, [INVOICE], [bare])
    assert instance is not None and len(asked) == 1


def test_a_merge_asks_for_them_too(monkeypatch):
    monkeypatch.setattr(config, "EXTRACT_CHUNK_CHARS", 1000)
    other = {**PAYLOAD, "total_amount": 5.0}
    _, asked = _asked(monkeypatch, ["a\n" * 450, "b\n" * 450], [PAYLOAD, other, PAYLOAD])
    assert len(asked) == 3 and all("field_locations" in schema["required"] for _, schema in asked)
