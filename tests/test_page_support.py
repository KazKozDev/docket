"""An optional value nothing else checks must still be printed on the page."""
import pytest
from pydantic import BaseModel

from docket import verify

PAGE = """Invoice no: INV-7
Date: 2026-03-02
From: Acme GmbH, Hauptstrasse 5, Berlin
To: Beta SA
Order: PO-4471
Payment terms: 30 days net
Widget | 2 | 50.00 | 100.00
Subtotal: 100.00
VAT: 21.00
Total: 121.00 EUR"""


def _invoice(page: str = PAGE, **changes):
    lines = {
        "invoice_number": "Invoice no: INV-7", "issue_date": "Date: 2026-03-02",
        "seller.name": "From: Acme GmbH, Hauptstrasse 5, Berlin", "buyer.name": "To: Beta SA",
        "line_items[0].total": "Widget | 2 | 50.00 | 100.00", "subtotal": "Subtotal: 100.00",
        "tax_amount": "VAT: 21.00", "total_amount": "Total: 121.00 EUR",
    }
    document = {
        "invoice_number": "INV-7", "issue_date": "2026-03-02", "seller": {"name": "Acme GmbH"},
        "buyer": {"name": "Beta SA"}, "currency": "EUR",
        "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 50.0, "total": 100.0}],
        "subtotal": 100.0, "tax_amount": 21.0, "total_amount": 121.0,
        "field_locations": {field: {"page": 1, "quote": quote} for field, quote in lines.items()},
        **changes,
    }
    return verify(document, page, document_type="invoice")


def _fields(result, severity: str) -> set[str]:
    return {i.field for i in result.validation_issues if i.severity == severity and "printed" in i.message}


def test_values_printed_on_the_page_raise_nothing():
    result = _invoice(
        references=[{"kind": "purchase_order", "number": "PO-4471"}], payment_terms="30 days net",
        seller={"name": "Acme GmbH", "address": {"street": "Hauptstrasse 5", "city": "Berlin", "country_code": "DE"}},
    )
    assert result.status.value == "succeeded"
    assert not _fields(result, "warning")


@pytest.mark.parametrize("changes, field", [
    ({"references": [{"kind": "purchase_order", "number": "PO-9000"}]}, "references[0].number"),
    ({"payment_reference": "RF18 5390"}, "payment_reference"),
    ({"buyer_reference": "04011000-12345"}, "buyer_reference"),
    ({"references": [{"kind": "purchase_order", "number": "PO-4471", "issue_date": "2026-01-15"}]},
     "references[0].issue_date"),
])
def test_an_invented_reference_goes_to_review(changes, field):
    result = _invoice(**changes)
    assert result.needs_review
    assert field in _fields(result, "error")


def test_part_of_a_longer_number_is_not_the_number():
    assert "references[0].number" in _fields(_invoice(references=[{"kind": "purchase_order", "number": "447"}]), "error")


def test_table_markers_are_not_part_of_the_page():
    page = PAGE.replace("Widget |", "[TABLE 1: 777 rows x 4 columns]\nWidget |")
    assert "buyer_reference" in _fields(_invoice(page, buyer_reference="777"), "error")


@pytest.mark.parametrize("changes, field", [
    ({"payment_terms": "2% discount within 10 days"}, "payment_terms"),
    ({"seller": {"name": "Acme GmbH", "phone": "+49 30 555 1234"}}, "seller.phone"),
    ({"seller": {"name": "Acme GmbH", "address": {"street": "Lindenallee 9"}}}, "seller.address.street"),
])
def test_invented_text_is_reported_without_a_review(changes, field):
    result = _invoice(**changes)
    assert field in _fields(result, "warning")
    assert result.status.value == "succeeded"


def test_text_wrapped_or_misread_by_ocr_is_still_printed():
    page = PAGE.replace("Hauptstrasse 5, Berlin", "Hauptstra55e 5\nBerlin")
    changes = {"seller": {"name": "Acme GmbH", "address": {"text": "Hauptstrasse 5, Berlin"}}}
    assert "seller.address.text" not in _fields(_invoice(page, **changes), "warning")


def test_a_day_the_receipt_does_not_print_goes_to_review():
    page = "Safil\nTOTAL 15,20 EUR\nENTREGUE 10/2020 13:01"
    document = {
        "merchant_name": "Safil", "transaction_date": "2020-10-01", "currency": "EUR", "total_amount": 15.2,
        "field_locations": {
            "merchant_name": {"page": 1, "quote": "Safil"}, "total_amount": {"page": 1, "quote": "TOTAL 15,20 EUR"},
            "transaction_date": {"page": 1, "quote": "ENTREGUE 10/2020 13:01"},
        },
    }
    assert "transaction_date" in _fields(verify(document, page, document_type="receipt"), "error")


def test_an_inferred_field_is_left_alone():
    page = "Cafe Sol\n2026-03-02\nTOTAL 15,20 EUR"
    document = {
        "merchant_name": "Cafe Sol", "transaction_date": "2026-03-02", "currency": "EUR", "total_amount": 15.2,
        "expense_category": "meals", "merchant_country": "PT",
        "field_locations": {
            "merchant_name": {"page": 1, "quote": "Cafe Sol"}, "total_amount": {"page": 1, "quote": "TOTAL 15,20 EUR"},
            "transaction_date": {"page": 1, "quote": "2026-03-02"},
        },
    }
    result = verify(document, page, document_type="receipt")
    assert not _fields(result, "warning") | _fields(result, "error")


def test_a_custom_schema_only_gets_a_warning():
    class Ticket(BaseModel):
        ticket_number: str
        verdict: str

    result = verify(Ticket(ticket_number="T-99", verdict="likely fraud"), "Ticket T-12")
    assert _fields(result, "warning") == {"ticket_number", "verdict"}
    assert not _fields(result, "error")


def test_without_text_there_is_nothing_to_compare_with():
    document = {"invoice_number": "INV-7", "issue_date": "2026-03-02", "seller": {"name": "A"}, "buyer": {"name": "B"},
                "currency": "EUR", "subtotal": 1.0, "total_amount": 1.0, "payment_reference": "X-1"}
    assert not _fields(verify(document, None, document_type="invoice"), "error")


@pytest.mark.parametrize("printed", ["2019 03 11", "11 03 2019", "2019- 03- 11", "11 03-2019", "11-Mar-19", "20190311"])
def test_a_date_ocr_spaced_out_is_printed(printed):
    page = f"Safil\nTOTAL 15,20 EUR\nData {printed}"
    document = {
        "merchant_name": "Safil", "transaction_date": "2019-03-11", "currency": "EUR", "total_amount": 15.2,
        "field_locations": {
            "merchant_name": {"page": 1, "quote": "Safil"}, "total_amount": {"page": 1, "quote": "TOTAL 15,20 EUR"},
            "transaction_date": {"page": 1, "quote": f"Data {printed}"},
        },
    }
    assert "transaction_date" not in _fields(verify(document, page, document_type="receipt"), "error")
