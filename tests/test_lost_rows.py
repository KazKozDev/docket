"""Table rows the page prints and the extraction left out."""
from docket import verify

HEAD = "Delivery note WB-7\nDate 2026-03-02\nShipper: Nordlager AB\nConsignee: Sur Obra SL\n"
ROWS = ("Bolt M8 | A-1 | 40 | 2.5", "Nut M8 | A-2 | 60 | 1.5", "Washer | A-3 | 25 | 0.5")
TABLE = "[TABLE 1: 4 rows x 4 columns]\nItem | Code | Qty | Weight\n" + "\n".join(ROWS)


def _waybill(page: str, *rows: tuple[str, float, str], **changes):
    lines = {"waybill_number": "Delivery note WB-7", "waybill_date": "Date 2026-03-02",
             "shipper_name": "Shipper: Nordlager AB", "consignee_name": "Consignee: Sur Obra SL"}
    lines |= {f"items[{n}].quantity": quote for n, (_, _, quote) in enumerate(rows)}
    document = {
        "waybill_number": "WB-7", "waybill_date": "2026-03-02", "shipper_name": "Nordlager AB",
        "consignee_name": "Sur Obra SL", "items": [{"item_name": name, "quantity": q} for name, q, _ in rows],
        "field_locations": {field: {"page": 1, "quote": quote} for field, quote in lines.items()}, **changes,
    }
    return verify(document, page, document_type="waybill")


def _lost(result) -> list[str]:
    return [i.message for i in result.validation_issues if i.severity == "error" and "left out" in i.message]


BOLT, NUT, WASHER = (("Bolt M8", 40, ROWS[0]), ("Nut M8", 60, ROWS[1]), ("Washer", 25, ROWS[2]))


def test_every_row_extracted_raises_nothing():
    assert _waybill(HEAD + TABLE, BOLT, NUT, WASHER).status.value == "succeeded"


def test_a_missing_row_goes_to_review():
    for kept in ((BOLT, NUT), (BOLT, WASHER), (NUT, WASHER)):
        result = _waybill(HEAD + TABLE, *kept)
        assert result.needs_review
        assert len(_lost(result)) == 1


def test_a_row_after_a_wrapped_description_is_seen():
    page = HEAD + TABLE.replace(ROWS[1], "zinc plated, box of 40\n" + ROWS[1])
    assert _lost(_waybill(page, BOLT, WASHER))


def test_a_totals_line_is_not_a_missing_row():
    page = HEAD + TABLE + "\nAll goods | - | 125 | 4.5"
    assert not _lost(_waybill(page, BOLT, NUT, WASHER))


def test_rows_that_add_up_to_a_printed_total_are_complete():
    page = HEAD + TABLE + "\nTotal quantity: 100"
    assert not _lost(_waybill(page, BOLT, NUT, total_quantity=100))


def test_a_total_the_page_does_not_print_proves_nothing():
    assert _lost(_waybill(HEAD + TABLE, BOLT, NUT, total_quantity=100))


def test_another_table_is_not_part_of_this_one():
    page = HEAD + TABLE + "\nPackages\nType | Code | Count | Net\nPallet | P-1 | 2 | 80"
    assert not _lost(_waybill(page, BOLT, NUT, WASHER))


INVOICE = """Invoice no: INV-7
Date: 2026-03-02
From: Acme GmbH
To: Beta SA
{table}
Subtotal: 150.00
VAT: 0.00
Total: 150.00 EUR"""


def _invoice_without_rows(table: str):
    lines = {"invoice_number": "Invoice no: INV-7", "issue_date": "Date: 2026-03-02", "seller.name": "From: Acme GmbH",
             "buyer.name": "To: Beta SA", "subtotal": "Subtotal: 150.00", "total_amount": "Total: 150.00 EUR"}
    document = {
        "invoice_number": "INV-7", "issue_date": "2026-03-02", "seller": {"name": "Acme GmbH"},
        "buyer": {"name": "Beta SA"}, "currency": "EUR", "subtotal": 150.0, "total_amount": 150.0,
        "field_locations": {field: {"page": 1, "quote": quote} for field, quote in lines.items()},
    }
    return verify(document, INVOICE.format(table=table), document_type="invoice")


def test_no_rows_at_all_goes_to_review_when_the_page_has_them():
    assert _lost(_invoice_without_rows("Item | Qty | Price | Total\nWidget | 2 | 50.00 | 100.00\nGadget | 1 | 50.00 | 50.00"))


def test_priced_lines_are_seen_without_a_table():
    assert _lost(_invoice_without_rows("Widget\n2 X 50,00 100,00\nGadget, large\n1 x 50,00 50,00"))
    assert _lost(_invoice_without_rows("Consulting 3 x 50,00 150,00"))


def test_a_terminal_line_of_dates_and_codes_is_not_a_priced_line():
    assert not _lost(_invoice_without_rows("2019-01-18 13:43:36 Per067 Tr019 Msg577\n2019-01-18 13:43:39 Per067 Tr019 Msg578"))


def test_an_invoice_that_prints_no_rows_is_fine():
    assert _invoice_without_rows("Consulting in February").status.value == "succeeded"


def test_a_tax_summary_is_not_a_list_of_goods():
    table = "Rate | Net | Tax | Gross\nStandard | 80.00 | 20.00 | 100.00\nReduced | 45.00 | 5.00 | 50.00"
    assert not _lost(_invoice_without_rows(table))


def test_a_waybill_quantity_must_match_its_line():
    result = _waybill(HEAD + TABLE, ("Bolt M8", 70, ROWS[0]), NUT, WASHER)
    assert any(i.field == "items[0].quantity" and i.severity == "error" for i in result.validation_issues)


def test_a_unit_price_with_four_decimals_is_a_price():
    assert _lost(_invoice_without_rows("1 | Rental | 25,0000 | 2 days | 50,00\nCover | 50,0000 | 2 | 100,00"))


def test_rows_printed_over_two_lines_are_seen():
    assert _lost(_invoice_without_rows("Widget | 43,20 | 2 h | 19 %\n86,40\nBox | 63,60 | 1 | 19 %\n63,60"))
    assert _lost(_invoice_without_rows("1.00 | Design: of a sample\ninvoice | 7% | 110.00 | 110.00\n"
                                       "400.00 | Balls, various\n| 19% | 0.05 | 20.00\n800.00 | Air | 19% | 0.025 | 20.00"))


def test_dates_above_a_wrapped_row_are_not_part_of_it():
    assert _lost(_invoice_without_rows("0 | Therapy | 6,00 | 10 | 0 %\n60,00\n17.10.2018; 22.10.2018; 30.10.2018\n"
                                       "1 | Visit | 9,00 | 10 | 0 %\n90,00"))


def test_lines_over_two_rows_that_miss_the_total_prove_nothing():
    assert not _lost(_invoice_without_rows("Widget | 43,20 | 2 h | 19 %\n86,40\nBox | 10,00 | 1 | 19 %\n10,00"))


def _receipt_without_items(table: str):
    lines = {"merchant_name": "Corner Cafe", "transaction_date": "2026-03-02", "total_amount": "Total: 7.75 EUR"}
    document = {"merchant_name": "Corner Cafe", "transaction_date": "2026-03-02", "currency": "EUR", "total_amount": 7.75,
                "tax_amount": 1.25, "field_locations": {f: {"page": 1, "quote": q} for f, q in lines.items()}}
    return verify(document, f"Corner Cafe\n2026-03-02\n{table}\nTotal: 7.75 EUR", document_type="receipt")


def test_a_receipts_list_of_names_and_prices_is_seen():
    assert _lost(_receipt_without_items("| Flat white | 4.50 |\n| --- | --- |\n| Croissant | 3.25 |"))


def test_the_price_column_need_not_be_the_last():
    assert _lost(_receipt_without_items("Item | Price | VAT\nFlat white | 4.50 | E\nCroissant | 3.25 | E"))
    assert _lost(_receipt_without_items("Item | Qty | Price | VAT\nFlat white | 1 | 4.50 | 6\nCroissant | 1 | 3.25 | 6"))


def test_prices_after_a_misread_euro_sign_are_numbers():
    assert _lost(_receipt_without_items("1 | Flat white | 9 | e 4.50\n1 | Croissant | 9 | e 3.25"))


def test_priced_rows_may_end_with_the_tax_rate():
    assert _lost(_receipt_without_items("69 | | 3.00 | 1.500 | 4.50 | 23\nPOINTS\n14 | | 2.00 | 1.625 | 3.25 | 23"))


def test_a_price_list_without_columns_is_seen():
    assert _lost(_receipt_without_items("DRINKS\nD 13% Flat white 1T0 4,50\nSaved (1,25)\nFOOD\nE 23% Croissant 3,25\nTOTAL 7,75"))


def test_net_and_tax_are_not_a_list_of_goods():
    assert not _lost(_receipt_without_items("Net | 6.50\nTax | 1.25"))


def test_a_waybill_without_goods_goes_to_review():
    result = _waybill(HEAD)
    assert any(i.field == "items" and i.severity == "error" for i in result.validation_issues)
    assert not [i for i in _waybill(HEAD + TABLE, BOLT, NUT, WASHER).validation_issues if i.field == "items"]
