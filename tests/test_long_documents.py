from datetime import date

from docket import extract as extract_module
from docket.catalog import Invoice
from docket.llm_client import LLMError, LLMRequestError


def _invoice_payload() -> dict:
    return {
        "invoice_number": "INV-1",
        "issue_date": date(2026, 1, 1).isoformat(),
        "seller": {"name": "Acme"},
        "buyer": {"name": "Bob"},
        "subtotal": 10.0,
        "total_amount": 10.0,
    }


def test_long_document_processes_tail_and_merges_page_candidates(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        if "Merge the page-level" in prompt:
            return _invoice_payload()
        return {"invoice_number": "INV-1"}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    pages = ["start " + "a" * 1100, "b" * 1100 + " UNIQUE_END"]

    result, attempts = extract_module.extract_pages(pages, Invoice, max_retries=0)

    assert result is not None
    assert attempts > 2
    assert any("UNIQUE_END" in prompt for prompt in prompts)
    assert all("[PAGE " in prompt for prompt in prompts if "Document chunk" in prompt)
    merge_prompts = [p for p in prompts if "Merge the page-level" in p]
    assert len(merge_prompts) == 1


def test_partial_calls_request_schema_constrained_json(monkeypatch):
    seen: dict = {}

    def fake_chat(prompt, **kwargs):
        seen.update(kwargs)
        if "Merge the page-level" in prompt:
            return _invoice_payload()
        return {"invoice_number": "INV-1"}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    extract_module.extract_pages(
        ["start " + "a" * 1100, "b" * 1100], Invoice, max_retries=0
    )
    assert isinstance(seen.get("schema"), dict)


def test_retry_prompt_keeps_source_document(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        return {} if len(prompts) == 1 else _invoice_payload()

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    result, attempts = extract_module.extract_pages(["SOURCE_SENTINEL"], Invoice, max_retries=1)
    assert result is not None
    assert attempts == 2
    assert "SOURCE_SENTINEL" in prompts[1]


def test_date_convention_instruction_in_extraction_prompt(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        return _invoice_payload()

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    text = "[PAGE 1]\nInvoice date 11/02/2019\nDue 26/02/2019"
    extract_module.extract_pages([text], Invoice, max_retries=0)
    assert any("uses DMY" in p for p in prompts)


def test_decimal_comma_document_gets_the_day_first_instruction(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        return _invoice_payload()

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    extract_module.extract_pages(["[PAGE 1]\nDate : 03/09/2026\nTotal TTC : 484,80 €"], Invoice, max_retries=0)
    assert any("uses DMY" in p for p in prompts)


def test_chunks_break_between_lines_and_keep_every_character():
    lines = [f"Row {i} total {i},{i:03d}.67 EUR" for i in range(100, 200)]

    chunks = extract_module._page_chunks(["\n".join(lines)], 1000)

    assert len(chunks) > 1
    assert all(len(chunk) <= 1000 for chunk in chunks)
    read = [line for chunk in chunks for line in chunk.splitlines() if line and not line.startswith("[PAGE ")]
    assert read == lines


def test_a_line_longer_than_a_chunk_breaks_between_words():
    text = "word " * 300 + "12,345.67 EUR"

    chunks = extract_module._page_chunks([text], 1000)

    assert "".join(c.replace("\n[PAGE 1]\n", "") for c in chunks).split() == text.split()
    assert any("12,345.67" in chunk for chunk in chunks)


def test_text_without_any_space_is_still_split():
    chunks = extract_module._page_chunks(["x" * 2500], 1000)

    assert all(len(chunk) <= 1000 for chunk in chunks)
    assert sum(chunk.count("x") for chunk in chunks) == 2500


def test_merge_gets_the_quotes_but_not_the_whole_document_again(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        if "Merge the page-level" in prompt:
            return _invoice_payload()
        return {"invoice_number": "INV-1", "field_locations": {"invoice_number": {"page": 1, "quote": "No. INV-1"}}}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    extract_module.extract_pages(["FILLER line\n" * 500], Invoice, max_retries=0)

    assert "No. INV-1" in prompts[-1]
    assert "FILLER" not in prompts[-1]


def test_merge_gets_the_text_of_a_chunk_that_could_not_be_read(monkeypatch):
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        if "Merge the page-level" in prompt:
            return _invoice_payload()
        if "LOST" in prompt:
            raise RuntimeError("timeout")
        return {"invoice_number": "INV-1"}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    extract_module.extract_pages(["READ line\n" * 90, "LOST line\n" * 90], Invoice, max_retries=0)

    assert "LOST line" in prompts[-1]
    assert "READ line" not in prompts[-1]


def _table_rows(first: int, last: int) -> list[str]:
    return [f"Part {i} galvanised steel mounting bracket | {i} | 2.00 | {i * 2}.00" for i in range(first, last)]


def _partial_prompts(monkeypatch, pages: list[str]) -> list[str]:
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        return _invoice_payload() if "Merge the page-level" in prompt else {}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    extract_module.extract_pages(pages, Invoice, max_retries=0)
    return [p for p in prompts if "Document chunk:" in p]


HEADER = "Description | Qty | Unit price | Total"


def test_a_chunk_that_continues_a_table_is_told_its_header(monkeypatch):
    prompts = _partial_prompts(monkeypatch, ["\n".join(["INVOICE", HEADER, *_table_rows(1, 40)])])

    assert len(prompts) > 2
    assert all(HEADER in prompt for prompt in prompts)


def test_the_header_reaches_the_table_on_the_next_page(monkeypatch):
    pages = ["\n".join(["INVOICE", HEADER, *_table_rows(1, 16)]), "\n".join(["Page 2", *_table_rows(16, 28)])]
    prompts = _partial_prompts(monkeypatch, pages)

    assert HEADER in next(p for p in prompts if "[PAGE 2]" in p)


def test_a_chunk_without_the_table_is_not_given_its_header(monkeypatch):
    pages = ["\n".join([HEADER, *_table_rows(1, 16)]), "Terms and conditions apply. " * 34]
    prompts = _partial_prompts(monkeypatch, pages)

    assert HEADER not in prompts[-1]


def test_a_chunk_must_answer_with_its_rows_and_may_leave_the_rest_out(monkeypatch):
    schemas: list[dict] = []

    def fake_chat(prompt, **kwargs):
        schemas.append(kwargs["schema"])
        return _invoice_payload() if "Merge the page-level" in prompt else {}

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    extract_module.extract_pages(["\n".join([HEADER, *_table_rows(1, 40)])], Invoice, max_retries=0)

    partial, merged = schemas[0], schemas[-1]
    assert set(partial["required"]) == {"line_items", "references", "field_locations"}
    assert "invoice_number" in merged["required"]


def _row(number: int, page: int = 1) -> tuple[dict, dict]:
    quote = f"Part {number} | 1 | 5.00 | 5.00"
    return ({"description": f"Part {number}", "quantity": 1, "unit_price": 5.0, "total": 5.0},
            {"page": page, "quote": quote})


def _chunk_answer(numbers: list[int], **fields) -> dict:
    rows = [_row(n) for n in numbers]
    cites = {name: {"page": 1, "quote": str(value)} for name, value in fields.items()}
    return {**fields, "references": [], "line_items": [row for row, _ in rows],
            "field_locations": {**cites, **{f"line_items[{i}].total": cite for i, (_, cite) in enumerate(rows)}}}


FIRST = {"invoice_number": "INV-1", "issue_date": "2026-01-01", "seller": {"name": "Acme"}, "buyer": {"name": "Bob"}}
LAST = {"subtotal": 20.0, "total_amount": 20.0}


def _merge(monkeypatch, answers: list[dict], merged: dict | None = None):
    prompts: list[str] = []
    queue = list(answers)

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        return merged if "Merge the page-level" in prompt else queue.pop(0)

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    document, _ = extract_module.extract_pages(["x" * 900 for _ in answers], Invoice, max_retries=0)
    return document, [p for p in prompts if "Merge the page-level" in p]


def test_chunks_that_agree_are_joined_without_the_model(monkeypatch):
    document, merges = _merge(monkeypatch, [_chunk_answer([1, 2], **FIRST), _chunk_answer([3, 4], **LAST)])

    assert not merges
    assert [item.description for item in document.line_items] == ["Part 1", "Part 2", "Part 3", "Part 4"]
    assert document.field_locations["line_items[2].total"].quote.startswith("Part 3")
    assert document.field_locations["invoice_number"].quote == "INV-1"
    assert document.total_amount == 20.0


def test_equal_rows_of_two_chunks_are_two_rows_but_a_repeated_reference_is_one(monkeypatch):
    order = [{"kind": "purchase_order", "number": "PO-1"}]
    first, last = _chunk_answer([1, 1], **FIRST), _chunk_answer([1, 1], **LAST)
    document, _ = _merge(monkeypatch, [{**first, "references": order}, {**last, "references": order}])

    assert len(document.line_items) == 4
    assert len(document.references) == 1


def test_the_model_settles_a_conflict_and_keeps_every_row(monkeypatch):
    carried = _chunk_answer([1, 2], **FIRST, subtotal=10.0, total_amount=10.0)
    chosen = {**FIRST, **LAST, "field_locations": {}}
    document, merges = _merge(monkeypatch, [carried, _chunk_answer([3, 4], **LAST)], chosen)

    assert len(merges) == 1
    assert "Part 1" not in merges[0]
    assert len(document.line_items) == 4
    assert document.total_amount == 20.0
    assert document.field_locations["total_amount"].quote == "20.0"
    assert document.field_locations["line_items[3].total"].quote.startswith("Part 4")


def test_an_uncited_guess_gives_way_to_a_cited_value(monkeypatch):
    guess = _chunk_answer([3, 4], **LAST)
    guess = {**guess, "invoice_number": "N/A", "seller": {"name": "Not present"}, "currency": "USD"}
    document, merges = _merge(monkeypatch, [_chunk_answer([1, 2], **FIRST, currency="EUR"), guess])

    assert not merges
    assert (document.invoice_number, document.seller.name, document.currency) == ("INV-1", "Acme", "EUR")


def test_the_model_cannot_replace_a_value_a_chunk_cited(monkeypatch):
    first = _chunk_answer([1, 2], **{k: v for k, v in FIRST.items() if k != "issue_date"})
    merged = {**FIRST, "subtotal": 10.0, "total_amount": 10.0, "field_locations": {}}
    document, merges = _merge(monkeypatch, [first, _chunk_answer([3, 4], **LAST)], merged)

    assert len(merges) == 1  # no chunk gave the issue date
    assert document.issue_date == date(2026, 1, 1)
    assert document.total_amount == 20.0


def _answers(monkeypatch, outcomes: list) -> list[str]:
    """Play the outcomes back, one per call; returns the prompts as they come."""
    prompts: list[str] = []

    def fake_chat(prompt, **kwargs):
        prompts.append(prompt)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(extract_module, "chat_json", fake_chat)
    monkeypatch.setattr(extract_module.config, "EXTRACT_CHUNK_CHARS", 1000)
    return prompts


def test_a_failed_chunk_is_asked_again_on_its_own(monkeypatch):
    prompts = _answers(monkeypatch, [
        _chunk_answer([1, 2], **FIRST), LLMError("not valid JSON"), _chunk_answer([3, 4], **LAST)])
    document, attempts = extract_module.extract_pages(["x" * 900, "y" * 900], Invoice, max_retries=1)

    assert len(document.line_items) == 4 and attempts == 3
    assert prompts[1] == prompts[2]


def test_a_provider_that_is_down_ends_the_document_at_once(monkeypatch):
    prompts = _answers(monkeypatch, [LLMRequestError("401", status=401)])
    assert extract_module.extract_pages(["x" * 900] * 3, Invoice, max_retries=2) == (None, 1)
    assert len(prompts) == 1


def test_a_chunk_the_provider_refuses_does_not_cost_the_others(monkeypatch):
    prompts = _answers(monkeypatch, [
        LLMRequestError("too long", status=413), _chunk_answer([3, 4], **LAST), {**FIRST, **LAST}])
    document, attempts = extract_module.extract_pages(["LOST " * 180, "y" * 900], Invoice, max_retries=2)

    assert document is not None and attempts == 3
    assert "LOST" in prompts[-1]
