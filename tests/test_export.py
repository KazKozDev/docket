"""Tests for accounting and e-Invoicing export modules."""

import xml.etree.ElementTree as ET
from datetime import date

import pytest

from docket.catalog import BankStatement, BankStatementTransaction, Invoice, LineItem
from docket.export import ExportError, export_document, export_to_facturae_xml
from tests.factories import flat_invoice


def sample_invoice() -> Invoice:
    return flat_invoice(
        invoice_number="INV-2026-001",
        issue_date=date(2026, 9, 15),
        due_date=date(2026, 10, 15),
        vendor_name="Acme Solutions SL",
        vendor_vat_number="ESB12345674",
        vendor_iban="ES9121000418450200051332",
        vendor_bic="CAIXESBBXXX",
        vendor_address="Paseo de la Castellana 45, Madrid",
        customer_name="Global Logistics SA",
        customer_tax_id="ESA87654323",
        customer_address="Avenida Diagonal 120, Barcelona",
        purchase_order_number="PO-9988",
        payment_reference="REF-INV-001",
        currency="EUR",
        line_items=[
            LineItem(
                description="Consulting Services",
                quantity=10.0,
                unit_price=100.0,
                total=1000.0,
                unit_of_measure="HUR",
            ),
            LineItem(
                description="Software License",
                quantity=1.0,
                unit_price=500.0,
                total=500.0,
                unit_of_measure="C62",
            ),
        ],
        subtotal=1500.0,
        tax_rate_percent=21.0,
        tax_amount=315.0,
        discount_amount=50.0,
        shipping_amount=0.0,
        total_amount=1765.0,
    )


def sample_bank_statement() -> BankStatement:
    return BankStatement(
        bank_name="Banco Santander",
        account_holder="Iberia Tech Services SL",
        account_iban="ES9121000418450200051332",
        statement_period_start=date(2026, 9, 1),
        statement_period_end=date(2026, 9, 30),
        currency="EUR",
        opening_balance=10000.0,
        closing_balance=12500.0,
        total_deposits=5000.0,
        total_withdrawals=2500.0,
        transactions=[
            BankStatementTransaction(
                transaction_date=date(2026, 9, 5),
                description="Client Payment Project Alpha",
                amount=5000.0,
                balance_after=15000.0,
                counterparty_name="Client Corp",
                counterparty_iban="ES7921000813420123456789",
                reference="TX-001",
            ),
            BankStatementTransaction(
                transaction_date=date(2026, 9, 10),
                description="Office Rent Sept",
                amount=-2500.0,
                balance_after=12500.0,
                counterparty_name="Realty Madrid",
                reference="TX-002",
            ),
        ],
    )


# ==========================================
# Facturae (EN 16931 formats are covered by tests/test_einvoice.py)
# ==========================================


def test_facturae_xml_export():
    inv = sample_invoice()
    xml_str = export_to_facturae_xml(inv)

    root = ET.fromstring(xml_str)
    assert root.tag == "{http://www.facturae.es/Facturae/2014/v3.2.2/Facturae}Facturae"

    ns = {"fe": "http://www.facturae.es/Facturae/2014/v3.2.2/Facturae"}

    schema_ver = root.find("fe:FileHeader/fe:SchemaVersion", ns)
    assert schema_ver.text == "3.2.2"

    seller_nif = root.find(
        "fe:Parties/fe:SellerParty/fe:TaxIdentification/fe:TaxIdentificationNumber",
        ns,
    )
    assert seller_nif.text == "ESB12345674"

    inv_num = root.find("fe:Invoices/fe:Invoice/fe:InvoiceHeader/fe:InvoiceNumber", ns)
    assert inv_num.text == "INV-2026-001"

    total = root.find("fe:Invoices/fe:Invoice/fe:InvoiceTotals/fe:InvoiceTotal", ns)
    assert total.text == "1765.00"

    items = root.findall("fe:Invoices/fe:Invoice/fe:Items/fe:InvoiceLine", ns)
    assert len(items) == 2
    assert items[0].find("fe:ItemDescription", ns).text == "Consulting Services"


# ---- EN 16931 exporter: nothing invented, nothing dropped -------------------------------------


def exportable_invoice() -> Invoice:
    return sample_invoice().model_copy(update={"discount_amount": 0.0, "total_amount": 1815.0}, deep=True)


def test_a_vat_number_labelled_tax_id_is_exported_as_the_seller_vat_id():
    """Models label a printed "USt-IdNr." `tax_id` as often as `vat`; the
    number's own EU VAT format decides, or BR-CO-26 fails for want of one."""
    from docket.catalog.common import TaxIdentifier

    invoice = exportable_invoice()
    invoice.seller.tax_ids = [TaxIdentifier(value="DE136695976", scheme="tax_id")]
    xml = export_document(invoice, "ubl").content

    assert "<cbc:CompanyID>DE136695976</cbc:CompanyID>" in xml
    assert "<cbc:ID>VAT</cbc:ID>" in xml
    assert "<cbc:ID>FC</cbc:ID>" not in xml  # not also sent as a tax registration


def test_without_an_account_the_payment_means_is_not_a_transfer():
    """A transfer code (30/58) needs an account (BR-61); a document that
    names none gets 1, instrument not defined, rather than an invented one."""
    invoice = exportable_invoice()
    invoice.payment_account = None
    xml = export_document(invoice, "ubl").content

    assert "<cbc:PaymentMeansCode>1</cbc:PaymentMeansCode>" in xml
    assert "PayeeFinancialAccount" not in xml


def test_a_party_without_an_address_gets_no_empty_address_element():
    invoice = exportable_invoice()
    invoice.buyer.address = None
    xml = export_document(invoice, "ubl").content
    customer = xml.split("<cac:AccountingCustomerParty>")[1].split("</cac:AccountingCustomerParty>")[0]

    assert "PostalAddress" not in customer


def test_cii_writes_no_region_without_a_country():
    invoice = exportable_invoice()
    invoice.buyer.address = invoice.buyer.address.model_copy(update={"country_code": None, "region": "Martinique"})
    xml = export_document(invoice, "factur-x-basic").content

    assert "CountrySubDivisionName" not in xml


# ---- unit price precision, and nothing invented in Facturae --------------------------------


def test_a_unit_price_keeps_its_decimals():
    invoice = exportable_invoice().model_copy(update={
        "line_items": [LineItem(description="Screws", quantity=12000, unit_price=0.125, total=1500.0)]})
    for name, tag in (("ubl", "PriceAmount"), ("factur-x-en16931", "ChargeAmount")):
        root = ET.fromstring(export_document(invoice, name).content)
        assert [e.text for e in root.iter() if e.tag.endswith("}" + tag)] == ["0.125"]


def _facturae_texts(invoice: Invoice) -> dict[str, list[str]]:
    texts: dict[str, list[str]] = {}
    for element in ET.fromstring(export_to_facturae_xml(invoice)).iter():
        if element.text and element.text.strip():
            texts.setdefault(element.tag.split("}")[1], []).append(element.text)
    return texts


def test_facturae_leaves_out_what_the_invoice_does_not_state():
    data = sample_invoice().model_dump()
    data["seller"].update(address=None, tax_ids=[])
    data["buyer"].update(address=None, tax_ids=[])
    texts = _facturae_texts(Invoice.model_validate(data))
    for tag in ("PostCode", "Town", "Province", "TaxIdentificationNumber", "Address"):
        assert tag not in texts


def test_facturae_uses_the_stated_address():
    data = sample_invoice().model_dump()
    data["seller"]["address"] = {"street": "Calle Mayor 1", "postal_code": "46001", "city": "Valencia",
                                 "region": "Valencia", "country_code": "ES"}
    texts = _facturae_texts(Invoice.model_validate(data))
    assert (texts["PostCode"], texts["Town"]) == (["46001"], ["Valencia"])


def test_facturae_derives_the_vat_rate_from_the_amounts():
    data = sample_invoice().model_dump()
    data.update(tax_rate_percent=None, tax_amount=150.0, discount_amount=0.0, total_amount=1650.0)
    assert _facturae_texts(Invoice.model_validate(data))["TaxRate"] == ["10.00"]


def test_facturae_refuses_a_party_outside_spain():
    data = sample_invoice().model_dump()
    data["buyer"]["address"] = {"street": "Speicherstraße 8", "city": "Bremen", "country_code": "DE"}
    with pytest.raises(ExportError, match="outside Spain"):
        export_document(Invoice.model_validate(data), "facturae")


def test_facturae_totals_add_up_with_a_discount_and_shipping():
    data = sample_invoice().model_dump()
    data.update(shipping_amount=20.0, total_amount=1785.0)
    texts = _facturae_texts(Invoice.model_validate(data))
    assert texts["TotalGeneralDiscounts"] == ["50.00"]
    assert texts["TotalGeneralSurcharges"] == ["20.00"]
    assert texts["TotalGrossAmountBeforeTaxes"] == ["1470.00"]  # 1500 - 50 + 20
    assert texts["InvoiceTotal"] == ["1785.00"]  # 1470 + 315


def test_facturae_keeps_the_decimals_of_price_and_quantity():
    invoice = exportable_invoice().model_copy(update={
        "line_items": [LineItem(description="Cable", quantity=1000.125, unit_price=1.4998, total=1500.0)]})
    texts = _facturae_texts(invoice)
    assert (texts["Quantity"], texts["UnitPriceWithoutTax"]) == (["1000.125"], ["1.4998"])


def test_facturae_taxes_the_discounted_amount_when_the_tax_was_computed_on_it():
    data = sample_invoice().model_dump()
    data.update(tax_amount=304.5, total_amount=1754.5)  # 21 % of 1500 - 50
    root = ET.fromstring(export_to_facturae_xml(Invoice.model_validate(data)))
    assert next(e for e in root.iter() if e.tag.endswith("}TaxableBase"))[0].text == "1450.00"


def test_facturae_refuses_an_invoice_without_lines():
    with pytest.raises(ExportError, match="no line items"):
        export_document(sample_invoice().model_copy(update={"line_items": []}), "facturae")
