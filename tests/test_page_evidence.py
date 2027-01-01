"""Values a checksum or a default makes look right must still be on the page."""
import time

import pytest

from docket import verify
from docket.validate.dates import _named_month_dates

LINES = {
    "invoice_number": "Invoice no: INV-7",
    "issue_date": "Date: 2026-03-02",
    "seller.name": "From: Acme GmbH",
    "buyer.name": "To: Beta SA",
    "line_items[0].total": "Widget | 2 | 50.00 | 100.00",
    "subtotal": "Subtotal: 100.00",
    "tax_amount": "VAT: 21.00",
    "total_amount": "Total: 121.00 EUR",
}
PRINTED_IBAN = "IBAN DE02 1203 0000 0000 2020 51"
OTHER_IBAN = "DE89370400440532013000"  # valid check digits, not on the page


def _page(*extra: str, **replaced: str) -> str:
    return "\n".join([*{**LINES, **replaced}.values(), *extra])


def _check(page: str, *, omit: tuple[str, ...] = (), cite: dict[str, str] | None = None, **changes):
    quotes = {field: line for field, line in LINES.items() if line in page} | (cite or {})
    document = {
        "invoice_number": "INV-7",
        "issue_date": "2026-03-02",
        "seller": {"name": "Acme GmbH"},
        "buyer": {"name": "Beta SA"},
        "currency": "EUR",
        "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 50.0, "total": 100.0}],
        "subtotal": 100.0,
        "tax_amount": 21.0,
        "total_amount": 121.0,
        "field_locations": {field: {"page": 1, "quote": quote} for field, quote in quotes.items()},
        **changes,
    }
    kept = {key: value for key, value in document.items() if key not in omit}
    return verify(kept, page, document_type="invoice")


def _error_fields(result) -> set[str]:
    return {issue.field for issue in result.validation_issues if issue.severity == "error"}


# ---- bank and tax identifiers -------------------------------------------------


def test_valid_iban_that_is_not_on_the_page_needs_review():
    result = _check(_page(PRINTED_IBAN), payment_account={"iban": OTHER_IBAN})

    assert result.needs_review
    assert _error_fields(result) == {"payment_account.iban"}


def test_citing_the_line_of_the_real_iban_does_not_cover_another_one():
    result = _check(
        _page(PRINTED_IBAN),
        payment_account={"iban": OTHER_IBAN},
        cite={"payment_account.iban": PRINTED_IBAN},
    )

    assert _error_fields(result) == {"payment_account.iban"}


def test_iban_printed_in_groups_is_found():
    result = _check(_page(PRINTED_IBAN), payment_account={"iban": "DE02120300000000202051"})

    assert not result.needs_review, result.review_reasons


def test_valid_vat_number_that_is_not_on_the_page_needs_review():
    seller = {"name": "Acme GmbH", "tax_ids": [{"value": "DE136695976", "scheme": "vat"}]}

    assert _error_fields(_check(_page(), seller=seller)) == {"seller.tax_ids[0]"}


@pytest.mark.parametrize("printed", ["VAT DE136695976", "VAT DE 136 695 976", "USt-IdNr.: 136695976"])
def test_vat_number_is_found_however_it_is_spaced_or_prefixed(printed):
    seller = {"name": "Acme GmbH", "tax_ids": [{"value": "DE136695976", "scheme": "vat"}]}

    result = _check(_page(printed), seller=seller)

    assert not result.needs_review, result.review_reasons


def test_identifier_that_is_only_part_of_a_longer_number_is_not_on_the_page():
    account = {"account_number": "12345678"}

    assert _error_fields(_check(_page("Account 9912345678"), payment_account=account)) == {
        "payment_account.account_number"
    }


# ---- currency -----------------------------------------------------------------


def test_currency_the_page_contradicts_needs_review():
    assert _error_fields(_check(_page(), currency="GBP")) == {"currency"}


def test_currency_left_out_by_the_model_is_not_silently_usd():
    assert _error_fields(_check(_page(), omit=("currency",))) == {"currency"}


def test_currency_left_out_on_a_page_that_shows_none_needs_review():
    page = _page(total_amount="Total: 121.00")
    cite = {"total_amount": "Total: 121.00"}

    assert _error_fields(_check(page, omit=("currency",), cite=cite)) == {"currency"}


def test_unknown_currency_code_needs_review_without_a_page():
    result = _check("", currency="ZZZ")

    assert "currency" in _error_fields(result)


@pytest.mark.parametrize(
    ("currency", "total"),
    [("USD", "Total: $121.00"), ("CAD", "Total: $121.00"), ("GBP", "Total: £121.00"), ("eur", "Total: 121.00 €"),
     ("PLN", "Total: 121.00 zł"), ("CHF", "Total: 121.00")],
)
def test_currency_the_page_allows_passes(currency, total):
    result = _check(_page(total_amount=total), currency=currency, cite={"total_amount": total})

    assert "currency" not in _error_fields(result), result.review_reasons


def test_words_that_are_also_currency_codes_prove_nothing():
    page = _page("ALL 3 ITEMS", "TOP 10", total_amount="Total: £121.00")

    result = _check(page, currency="GBP", cite={"total_amount": "Total: £121.00"})

    assert "currency" not in _error_fields(result)


def test_a_stray_dollar_sign_from_ocr_does_not_contradict_the_currency():
    page = _page("FATURA | $0; 736725", "23,007 | 24, $8 | 5,61", total_amount="Total: 121.00")

    result = _check(page, cite={"total_amount": "Total: 121.00"})

    assert "currency" not in _error_fields(result)


# ---- due date and numbers -----------------------------------------------------


def test_due_date_that_nothing_on_the_page_supports_needs_review():
    assert _error_fields(_check(_page(), due_date="2026-04-17")) == {"due_date"}


def test_due_date_citing_a_line_that_holds_no_date_needs_review():
    result = _check(_page(), due_date="2026-04-17", cite={"due_date": "Invoice no: INV-7"})

    assert _error_fields(result) == {"due_date"}


@pytest.mark.parametrize(
    "line", ["Due 2026-04-17", "Due 17.04.2026", "Zahlbar bis 17. April 2026", "Due 17-Apr-26", "Due April 17, 2026",
             "Termin: 17 kwietnia 2026", "支払期限 2026年4月17日", "Due 20260417"],
)
def test_due_date_printed_in_any_form_passes_without_a_citation(line):
    result = _check(_page(line), due_date="2026-04-17")

    assert not result.needs_review, result.review_reasons


def test_due_date_printed_as_another_month_is_not_a_match():
    assert _error_fields(_check(_page("Shipped 17 May 2026"), due_date="2026-04-17")) == {"due_date"}


@pytest.mark.parametrize(("terms", "due"), [("Net 30", "2026-04-01"), ("30 days end of month", "2026-04-30")])
def test_due_date_worked_out_from_the_payment_terms_is_only_a_warning(terms, due):
    result = _check(_page(terms), due_date=due)

    assert not result.needs_review, result.review_reasons
    assert [i.field for i in result.validation_issues if i.severity == "warning"] == ["due_date"]


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_number_that_is_not_finite_needs_review_wherever_it_is(value):
    top = _check(_page(), discount_amount=value)
    row = {"description": "Widget", "quantity": 2, "unit_price": 50.0, "total": 100.0, "tax_rate_percent": None}
    receipt = verify(
        {"merchant_name": "Cafe", "transaction_date": "2026-01-15", "total_amount": 5.0, "currency": "EUR",
         "tax_amount": value, "items": [{"description": "Tea", "price": 5.0, "unit_price": value}]},
        "Cafe\n2026-01-15\nTea 5.00\nTotal 5.00 EUR", document_type="receipt",
    )

    assert "discount_amount" in _error_fields(top)
    assert {"tax_amount", "items[0].unit_price"} <= _error_fields(receipt)
    assert not _check(_page(), line_items=[row]).needs_review


# ---- names in other scripts ---------------------------------------------------


@pytest.mark.parametrize(
    ("printed", "wrong"),
    [("株式会社東京商事物流", "株式会社大阪商事物流"), ("北京华信科技有限公司", "上海远大贸易有限公司"),
     ("شركة النور للتجارة", "مؤسسة الخليج للنقل")],
)
def test_party_names_are_compared_in_any_script(printed, wrong):
    line = f"From: {printed}"
    page = _page(**{"seller.name": line})

    right = _check(page, seller={"name": printed}, cite={"seller.name": line})
    other = _check(page, seller={"name": wrong}, cite={"seller.name": line})

    assert not right.needs_review, right.review_reasons
    assert _error_fields(other) == {"seller.name"}


def test_japanese_name_spaced_out_on_the_page_is_found():
    line = "From: 株 式 会 社 東 京 商 事"

    result = _check(_page(**{"seller.name": line}), seller={"name": "東京商事株式会社"}, cite={"seller.name": line})

    assert not result.needs_review, result.review_reasons


# ---- hostile input ------------------------------------------------------------


def test_a_long_run_of_letters_does_not_stall_the_date_check():
    started = time.perf_counter()

    assert _named_month_dates("a" * 200_000 + " June 2, 2026") != set()

    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(("line", "terms", "missed"), [
    ("Date | 04/01/2026", "balance at 30 days", True), ("Agreed 2026-04-01", "Net 30", True),
    ("Shipped 2026-03-20", "Net 30", False), ("Date | 2026-04-01", None, False)])
def test_a_due_date_left_out_is_seen_by_the_payment_terms(line, terms, missed):
    page = _page(line, "Sent 03/17/2026", *([terms] if terms else []))
    result = _check(page, payment_terms=terms)

    assert ("due_date" in _error_fields(result)) is missed
