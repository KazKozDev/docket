"""What a document's model calls cost, at the prices the user gave."""
import csv
import io

import pytest

from docket import config
from docket.errors import ConfigurationError
from docket.export import tabular
from docket.llm_client import LLMReply, usage
from docket.result import ProcessingMetrics
from tests.factories import make_result

PRICES = "hub/text:31b=0.50/1.50, eyes=2/10"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(config, "LLM_PRICES", PRICES)
    usage.reset()


def _call(model: str, read: int | None, written: int | None) -> None:
    usage.record("prompt", "answer", model=model, reply=LLMReply("x", read, written))


def test_each_model_has_its_own_price():
    _call("hub/text:31b", 1_000_000, 100_000)
    _call("hub/text:31b", 1_000_000, 100_000)
    _call("eyes", 500_000, 10_000)
    assert usage.cost() == pytest.approx(1.0 + 0.3 + 1.0 + 0.1)


def test_no_calls_cost_nothing():
    assert usage.cost() == 0


@pytest.mark.parametrize("call", [("unknown", 10, 10), ("eyes", None, None)])
def test_a_cost_that_is_not_fully_known_is_left_out(call):
    _call("eyes", 100, 100)
    _call(*call)
    assert usage.cost() is None


def test_without_prices_there_is_no_cost(monkeypatch):
    monkeypatch.setattr(config, "LLM_PRICES", None)
    assert usage.cost() is None


@pytest.mark.parametrize("value", ["eyes", "eyes=1", "=1/2", "eyes=a/2", "eyes=-1/2", "eyes=nan/2", "eyes=1/2,eyes=3/4"])
def test_malformed_prices_are_refused(monkeypatch, value):
    monkeypatch.setattr(config, "LLM_PRICES", value)
    with pytest.raises(ConfigurationError, match=r"llm\.prices"):
        config.check()


def test_the_cost_is_in_the_csv():
    result = make_result().model_copy(update={"metrics": ProcessingMetrics(llm_cost=0.0123)})
    buffer = io.StringIO()
    writer = tabular.CsvWriter(buffer, tabular.RESULT_COLUMNS)
    writer.write(tabular.result_row(result))
    [row] = csv.DictReader(io.StringIO(buffer.getvalue()))
    assert row["llm_cost"] == "0.0123"


def test_the_prices_reach_a_worker_process(monkeypatch):
    from docket.isolation import WorkerPool

    pool = WorkerPool(1)
    try:
        assert pool.call(config.llm_prices, timeout=60) == config.llm_prices() == {"hub/text:31b": (0.5, 1.5), "eyes": (2.0, 10.0)}
    finally:
        pool.close()


def test_a_processed_document_states_its_cost(tmp_path):
    import json

    from docket import ProcessOptions, process_document
    from tests.test_http_api import INVOICE, PAYLOAD

    class Backend:
        text_model, vision_model = "hub/text:31b", ""

        def generate_json(self, prompt, *, schema, timeout):
            return LLMReply(json.dumps(PAYLOAD), 2000, 1000)

        def transcribe_image(self, image, *, mime, prompt, timeout):
            raise NotImplementedError

    path = tmp_path / "invoice.txt"
    path.write_text(INVOICE)
    result = process_document(path, ProcessOptions(llm=Backend(), document_type="invoice", ocr={"fallbacks": []}))
    assert result.metrics.llm_cost == pytest.approx(result.metrics.llm_calls * 0.0025) and result.metrics.llm_calls
