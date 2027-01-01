"""A second OCR engine reads every page the first one read, and may contradict it."""
from pathlib import Path

import pytest

from docket import OcrOptions, ProcessOptions, verify
from docket import config as config_module
from docket.catalog import get_schema
from docket.catalog.models import Receipt
from docket.errors import ConfigurationError
from docket.layout import text_only_page
from docket.ocr import AcquisitionOptions, acquire
from docket.options import resolve
from docket.validate import validate
from docket.validate.citations import _check_name_legibility
from docket.validate.witness import check_second_reading
from tests.factories import ScriptedBackend, words_page, write_png

LINES = ["Cafe Sol", "NIF 509094570", "2026-03-02", "FS 2026/1184", "TOTAL 12.00"]


def _read(tmp_path: Path, second: ScriptedBackend | None, **options):
    first = ScriptedBackend("first", {0: words_page(LINES)})
    settings = {"backend": first, "fallbacks": [], **options}
    return acquire(write_png(tmp_path / "scan.png"), AcquisitionOptions(second_reading=second, **settings))


def test_an_accepted_page_is_read_again_by_the_second_engine(tmp_path):
    second = ScriptedBackend("second", {0: words_page([*LINES[:-1], "TOTAL 72.00"])})
    page = _read(tmp_path, second).report.pages[0]

    assert page.backend == "first" and page.second_reading
    assert "72.00" in page.witness.text
    assert page.attempts[-1].outcome == "second_reading"


def test_without_the_setting_no_page_is_read_twice(tmp_path):
    page = _read(tmp_path, None).report.pages[0]
    assert page.witness is None and not page.second_reading


@pytest.mark.parametrize("second", [
    ScriptedBackend("second", error=RuntimeError("model file is missing")),
    ScriptedBackend("second", {0: words_page(LINES, confidence=0.2)}),
    ScriptedBackend("second"),
])
def test_a_second_reading_that_fails_leaves_the_first_one_alone(tmp_path, second):
    result = _read(tmp_path, second)
    page = result.report.pages[0]
    assert "TOTAL 12.00" in result.text
    assert page.witness is None and not page.second_reading
    assert page.attempts[-1].backend == "second" and page.attempts[-1].reason


def test_the_engine_that_read_the_page_does_not_check_itself(tmp_path):
    garbled = ScriptedBackend("first", {0: words_page(["C4fe"], confidence=0.3)})
    other = ScriptedBackend("second", {0: words_page(LINES)})
    page = _read(tmp_path, other, backend=garbled, fallbacks=[other]).report.pages[0]
    assert page.backend == "second" and not page.second_reading
    assert other.calls == [1]


def test_it_replaces_the_rejected_reading_of_a_page_the_vision_model_read(tmp_path):
    garbled = ScriptedBackend("first", {0: words_page(["C4fe", "T0TAL 1200"], confidence=0.3)})
    vision = ScriptedBackend("vlm", {0: text_only_page(page_number=1, text="\n".join(LINES), backend="vlm")}, geometry=False)
    second = ScriptedBackend("second", {0: words_page(LINES)})
    page = _read(tmp_path, second, backend=garbled, fallbacks=[vision]).report.pages[0]
    assert page.backend == "vlm" and page.second_reading and page.witness.backend == "second"


def test_the_setting_names_an_engine_that_must_run_here(monkeypatch):
    options = ProcessOptions(ocr=OcrOptions(backend=ScriptedBackend("first"), fallbacks=[],
                                            second_reading=ScriptedBackend("second", available=False)))
    with pytest.raises(ConfigurationError):
        resolve(options)
    with pytest.raises(ConfigurationError, match="differ"):
        resolve(ProcessOptions(ocr=OcrOptions(backend=ScriptedBackend("first"), fallbacks=[],
                                              second_reading=ScriptedBackend("first"))))


def test_the_environment_sets_it(monkeypatch):
    engine = ScriptedBackend("second")
    monkeypatch.setattr(config_module, "OCR_SECOND_READING", engine)
    resolved = resolve(ProcessOptions(ocr=OcrOptions(backend=ScriptedBackend("first"), fallbacks=[])))
    assert resolved.acquisition.second_reading is engine


# ---- what a contradiction is ---------------------------------------------------

DOCUMENT = {
    "merchant_name": "Cafe Sol", "merchant_tax_id": "509094571", "transaction_date": "2026-03-02", "currency": "EUR",
    "receipt_number": "FS 2026/1184", "total_amount": 12.0,
    "field_locations": {
        "merchant_name": {"page": 1, "quote": "Cafe Sol"}, "transaction_date": {"page": 1, "quote": "2026-03-02"},
        "receipt_number": {"page": 1, "quote": "FS 2026/1184"}, "total_amount": {"page": 1, "quote": "TOTAL 12.00 EUR"},
        "merchant_tax_id": {"page": 1, "quote": "Tax no 509094571"}},
}
PAGE = "Cafe Sol\nTax no 509094571\n2026-03-02\nFS 2026/1184\nTOTAL 12.00 EUR"


def _errors(second: str | None, page: str = PAGE, **changes) -> set[str]:
    spec = get_schema("receipt")
    issues = validate(spec.model.model_validate({**DOCUMENT, **changes}), pages=[page], witness_pages=[second],
                      second_readings=[second], spec=spec)
    return {i.field for i in issues if i.severity == "error"}


def test_two_readings_that_agree_raise_nothing():
    assert _errors(PAGE) == set()


@pytest.mark.parametrize("printed, other, field", [
    ("Tax no 509094571", "Tax no 503094571", "merchant_tax_id"),
    ("FS 2026/1184", "FS 2026/1784", "receipt_number"),
    ("2026-03-02", "2026-03-22", "transaction_date"),
    ("TOTAL 12.00", "TOTAL 72.00", "total_amount"),
])
def test_one_digit_read_differently_goes_to_review(printed, other, field):
    assert _errors(PAGE.replace(printed, other)) == {field}


def test_a_second_reading_that_missed_the_line_says_nothing():
    assert _errors("Cafe Sol\nTOTAL 12.00 EUR") == set()


def test_another_number_the_page_prints_is_not_a_contradiction():
    page = PAGE + "\nPrevious FS 2026/1183 of 2026-03-01"
    assert _errors(page.replace("\nFS 2026/1184", "\nFS").replace("\n2026-03-02", "\n"), page) == set()


def test_valid_check_digits_settle_it():
    page = PAGE.replace("509094571", "PT509094570")
    changes = {"merchant_tax_id": "PT509094570", "field_locations": {
        **DOCUMENT["field_locations"], "merchant_tax_id": {"page": 1, "quote": "Tax no PT509094570"}}}
    assert _errors(page.replace("509094570", "503094570"), page, **changes) == set()


def test_a_reading_that_was_rejected_does_not_accuse_a_number():
    spec = get_schema("receipt")
    garbled = PAGE.replace("509094571", "503094571")
    issues = validate(spec.model.model_validate(DOCUMENT), pages=[PAGE], witness_pages=[garbled], spec=spec)
    assert not [i for i in issues if i.severity == "error"]


# ---- a tax number whose country the model did not give --------------------------

@pytest.mark.parametrize("number, ok", [("500483310", True), ("500483910", False), ("302 790", False)])
def test_a_portuguese_number_is_checked_without_a_country(number, ok):
    page = f"Autovidreira, LDA\nNIF {number}\n1200-636 Lisboa\n2026-03-02\nTOTAL 12.00 EUR"
    document = {**DOCUMENT, "merchant_name": "Autovidreira", "merchant_tax_id": number, "receipt_number": None,
                "field_locations": {"merchant_name": {"page": 1, "quote": "Autovidreira, LDA"},
                                    "transaction_date": {"page": 1, "quote": "2026-03-02"},
                                    "total_amount": {"page": 1, "quote": "TOTAL 12.00 EUR"}}}
    issues = verify(document, page, document_type="receipt").validation_issues
    assert any(i.field == "merchant_tax_id" and i.severity == "error" for i in issues) is not ok


@pytest.mark.parametrize("value, country, ok", [
    ("NIPC 302 790", None, False),  # cut off by OCR
    ("302 790", None, False),  # the label left on the page
    ("NIPC 502 790 024", None, True),
    ("NIPC 502 790 024", "PT", True),
    ("NIF: 502790024", "PT", True),
    ("NIF: 502790025", "PT", False),
])
def test_a_tax_number_is_checked_without_its_label(value, country, ok):
    """NIPC is a word only Portugal uses; the postal code is misread here."""
    label = "" if value.startswith("NI") else "NIPC "
    page = f"Autovidreira, LDA\n15599 Rana\nRC Cascais {label}{value}\n2026-03-02\nTOTAL 12.00 EUR"
    document = {**DOCUMENT, "merchant_name": "Autovidreira", "merchant_tax_id": value, "merchant_country": country,
                "receipt_number": None,
                "field_locations": {"merchant_name": {"page": 1, "quote": "Autovidreira, LDA"},
                                    "transaction_date": {"page": 1, "quote": "2026-03-02"},
                                    "total_amount": {"page": 1, "quote": "TOTAL 12.00 EUR"}}}
    issues = verify(document, page, document_type="receipt").validation_issues
    assert any(i.field == "merchant_tax_id" and i.severity == "error" for i in issues) is not ok


def test_an_amount_the_second_engine_put_on_another_line_is_not_a_contradiction():
    split = PAGE.replace("TOTAL 12.00 EUR", "TOTAL 1.50\nEUR\n12.00")
    assert _errors(split) == set()


def test_a_lost_decimal_point_is_not_a_contradiction():
    assert _errors(PAGE.replace("12.00", "1200")) == set()


def test_a_row_amount_is_compared_in_every_document_type():
    spec = get_schema("waybill")
    page = "Waybill WB-7\n2026-03-02\nShipper: A1 AB\nConsignee: Sur SL\nBolt M8 | 40 pcs | 118.50"
    cites = {"waybill_number": "Waybill WB-7", "waybill_date": "2026-03-02", "shipper_name": "Shipper: A1 AB",
             "consignee_name": "Consignee: Sur SL", "items[0].total_price": "Bolt M8 | 40 pcs | 118.50"}
    document = spec.model.model_validate({
        "waybill_number": "WB-7", "waybill_date": "2026-03-02", "shipper_name": "A1 AB", "consignee_name": "Sur SL",
        "items": [{"item_name": "Bolt M8", "quantity": 40, "total_price": 118.5}],
        "field_locations": {k: {"page": 1, "quote": v} for k, v in cites.items()}})
    issues = validate(document, pages=[page], second_readings=[page.replace("118.50", "113.50")], spec=spec)
    assert {i.field for i in issues if i.severity == "error"} == {"items[0].total_price"}


def _tax_errors(seller_town: str, buyer_town: str, seller_id: str, buyer_id: str) -> set[str]:
    def party(name: str, town: str, number: str) -> dict:
        return {"name": name, "address": {"text": town}, "tax_ids": [{"value": number, "scheme": "tax_id"}]}

    page = (f"Invoice INV-7 of 2026-03-02\nAcme, {seller_town}\nNIF {seller_id}\nBeta, {buyer_town}\nNIF {buyer_id}\n"
            "TOTAL 12.00 EUR")
    document = {"invoice_number": "INV-7", "issue_date": "2026-03-02", "currency": "EUR", "subtotal": 12.0,
                "total_amount": 12.0, "seller": party("Acme", seller_town, seller_id),
                "buyer": party("Beta", buyer_town, buyer_id)}
    issues = verify(document, page, document_type="invoice").validation_issues
    return {i.field for i in issues if i.severity == "error" and "tax number" in i.message}


def test_only_the_portuguese_party_of_an_invoice_is_checked_as_one():
    lisbon, berlin = "1200-636 Lisboa", "10115 Berlin"
    assert _tax_errors(lisbon, berlin, "500483310", "123456788") == set()
    assert _tax_errors(berlin, lisbon, "123456788", "500483310") == set()
    assert _tax_errors(lisbon, berlin, "500483910", "123456788") == {"seller.tax_ids[0]"}
    assert _tax_errors(berlin, lisbon, "123456788", "500483910") == {"buyer.tax_ids[0]"}


def test_a_misread_document_type_does_not_hide_a_misread_number():
    receipt = get_schema("receipt").model.model_validate({
        "merchant_name": "Cafe Sol", "transaction_date": "2026-03-02", "total_amount": 5.0, "receipt_number": "FS 102/272767"})
    fields = [[i.field for i in check_second_reading(receipt, "FS 102/272767", [second])]
              for second in ("F3 102/272769", "F3 102/272767")]
    assert fields == [["receipt_number"], []]


LONG_NUMBER_PAGE = "Cafe Sol\nNo.02402019100000/089053\n2026-03-02\nTOTAL 12.00 EUR"


def _number_error(second: str, page: str = LONG_NUMBER_PAGE) -> bool:
    receipt = Receipt(merchant_name="Cafe Sol", transaction_date="2026-03-02", receipt_number="02402019100000/089053",
                      items=[], total_amount=12.0, currency="EUR")
    return "receipt_number" in {i.field for i in check_second_reading(receipt, page, [second])}


def test_digits_lost_from_a_long_number_are_noticed():
    assert _number_error("Cafe Sol\nNo. 0240202019100000/095093\nTOTAL 12.00")


@pytest.mark.parametrize("second", [
    "No.02402019100000/089053",  # the same number
    "Tel 210457900\nNIF 502607920 C.P. 1300-553\nMOV:181019 457697/000039",  # other numbers only
    "No.0240",  # a scrap of it
])
def test_a_long_number_is_contradicted_only_by_a_version_of_itself(second):
    assert not _number_error(second)


def test_a_similar_number_the_page_prints_too_is_another_number():
    other = "0240202019100000/095093"
    assert not _number_error(f"Ref {other}", LONG_NUMBER_PAGE + f"\nRef {other}")


@pytest.mark.parametrize(("name", "legible"), [
    ("TransEuro Sp. z 0.0.", False), ("Novak s.r.0.", False), ("TransEuro Sp. z o.o.", True), ("Studio 10.0", True)])
def test_zeros_in_a_legal_form_are_misread_letters(name, legible):
    receipt = get_schema("receipt").model.model_validate({"merchant_name": name, "transaction_date": "2026-03-02", "total_amount": 5.0})
    assert (not _check_name_legibility(receipt)) is legible
