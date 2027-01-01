"""A Portuguese receipt read wrong where its own page shows it."""
import pytest

from docket import verify

MERCHANT, CUSTOMER = "503513709", "121653897"
TABLE = "23.00 | 1.06 | 0.24 | 1.30\n13.00 | 6.37 | 0.83 | 7.20"


def _errors(page: str, **changes) -> set[str]:
    values = {"merchant_name": "Cafe Sol", "merchant_tax_id": MERCHANT, "transaction_date": "2026-03-02",
              "currency": "EUR", "total_amount": 8.5, **changes}
    quotes = {"merchant_name": values["merchant_name"], "transaction_date": "2026-03-02", "total_amount": "TOTAL 8,50 EUR"}
    if "receipt_number" in values:
        quotes["receipt_number"] = values["receipt_number"]
    document = {**values, "field_locations": {field: {"page": 1, "quote": quote} for field, quote in quotes.items()}}
    result = verify(document, f"{page}\nTOTAL 8,50 EUR", document_type="receipt")
    return {i.field for i in result.validation_issues if i.severity == "error"}


@pytest.mark.parametrize(("tax", "wrong"), [(1.07, False), (0.0, True), (0.24, True)])
def test_the_tax_is_the_sum_of_the_rates_table(tax, wrong):
    assert ("tax_amount" in _errors(f"Cafe Sol\nNIF {MERCHANT}\n2026-03-02\n{TABLE}", tax_amount=tax)) is wrong


def test_a_rates_table_that_is_not_the_whole_total_proves_nothing():
    page = f"Cafe Sol\nNIF {MERCHANT}\n2026-03-02\n{TABLE.splitlines()[0]}"
    assert "tax_amount" not in _errors(page, tax_amount=0.0)


@pytest.mark.parametrize(("number", "wrong"), [
    ("FT 0647007/1901010617/000174", True), ("FAC 2019/09/02/006532/289", True), ("FT 06470071901010617/000174", False),
    ("48 / 05 / 2020 / 9474", False), ("19/703/000777", False)])
def test_a_portuguese_document_number_has_one_slash(number, wrong):
    page = f"Cafe Sol\n1200-636 Lisboa\nNIF {MERCHANT}\n2026-03-02\n{number}"
    assert ("receipt_number" in _errors(page, receipt_number=number)) is wrong


def test_a_document_number_elsewhere_may_have_more_slashes():
    number = "INV 2026/03/0017"
    page = f"Cafe Sol\nVienna\n2026-03-02\n{number}"
    assert "receipt_number" not in _errors(page, receipt_number=number, merchant_tax_id=None)


def test_a_number_printed_in_the_heading_must_not_be_left_out():
    assert "merchant_tax_id" in _errors(f"Cafe Sol\nNr.Contr.{MERCHANT}\n2026-03-02", merchant_tax_id=None)
    assert "merchant_tax_id" not in _errors(f"Cafe Sol\n2026-03-02\nNIF {CUSTOMER}", merchant_tax_id=None)


def test_the_number_under_the_merchants_name_in_the_footer_is_the_merchants():
    page = f"Cafe Sol\n2026-03-02\nContribuinte: {CUSTOMER}\nLicenca: Cafe Sol\nContribuinte: {MERCHANT}"
    assert "merchant_tax_id" in _errors(page, merchant_tax_id=CUSTOMER)
    assert "merchant_tax_id" not in _errors(page)


def test_the_vat_code_marks_a_portuguese_receipt():
    page = "5033208426\nCafe Sol\n2026-03-02\nArt.40 n.5a) CIVA"
    assert "merchant_tax_id" in _errors(page, merchant_tax_id="5033208426")
    assert "merchant_tax_id" not in _errors(page.replace("CIVA", ""), merchant_tax_id="5033208426")


@pytest.mark.parametrize(("name", "footer", "wrong"), [
    ("Restaurante Manuel Ju", "RESTAURANTE MANUEL JULIO, LDA", True),
    ("Restaurante Manuel Ju", "Obrigado", False), ("Galp", "GALPGESTE SA", False)])
def test_a_name_cut_short_is_seen_when_the_page_prints_it_whole(name, footer, wrong):
    page = f"{name}\nNIF {MERCHANT}\n2026-03-02\n{footer}"
    assert ("merchant_name" in _errors(page, merchant_name=name)) is wrong


@pytest.mark.parametrize(("number", "printed", "wrong"), [
    ("C 8/26181028", "FTR 6/19328", True), ("NC 1/7", "FS 3/22", False), ("FS 3/22", "FT 9/1", False),
    ("1A1901/2750", "FS 1A1901/2750", False)])
def test_the_invoice_number_is_the_one_with_the_invoice_code(number, printed, wrong):
    page = f"Cafe Sol\n1200-636 Lisboa\nNIF {MERCHANT}\n2026-03-02\n{number}\n{printed}"
    assert ("receipt_number" in _errors(page, receipt_number=number)) is wrong


@pytest.mark.parametrize(("name", "wrong"), [("Farmact A", True), ("Farmacia", False), ("Silveira Lda", False)])
def test_a_name_is_compared_with_the_shops_web_address(name, wrong):
    page = f"{name}\nNIF {MERCHANT}\n2026-03-02\nalgarve@farmaciasilveira.com"
    assert ("merchant_name" in _errors(page, merchant_name=name)) is wrong
