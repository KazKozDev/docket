"""Facturae 3.2.2 XML (Spanish Ministry of Finance, FACe).

Not validated against the official Facturae XSD or signed (XAdES); the
EN 16931 formats live in en16931.py and are validated by docket.einvoice.
What the invoice doesn't state — a tax number, a postcode, a town — is left
out rather than filled in, though the XSD requires it: complete it before
submitting to FACe.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal

from ..catalog.common import Party
from ..catalog.models import Invoice
from ._parties import address_line, iban, tax_number, vat_number
from .en16931 import EN16931Error, _fmt_price, _qty, implied_rate, money

# Facturae 3.2.2 Namespaces
FACTURAE_NS = "http://www.facturae.es/Facturae/2014/v3.2.2/Facturae"
XMLDSIG_NS = "http://www.w3.org/2000/09/xmldsig#"


def _taxable_base(invoice: Invoice, before_taxes: Decimal, rate: Decimal) -> Decimal:
    """The amount the stated tax was computed on: after discount and shipping
    when that reproduces the tax, else the plain subtotal."""
    if money(before_taxes * rate / 100) == money(invoice.tax_amount):
        return before_taxes
    return money(invoice.subtotal)


def export_to_facturae_xml(invoice: Invoice) -> str:
    """Export an Invoice to Spanish Facturae 3.2.2 XML standard.

    Args:
        invoice: Validated Invoice.

    Returns:
        Formatted Facturae 3.2.2 XML string.
    """
    if not invoice.line_items:
        raise EN16931Error("the invoice has no line items, and Facturae requires at least one")
    ET.register_namespace("fe", FACTURAE_NS)
    ET.register_namespace("ds", XMLDSIG_NS)

    root = ET.Element(f"{{{FACTURAE_NS}}}Facturae")

    def fe(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
        elem = ET.SubElement(parent, f"{{{FACTURAE_NS}}}{tag}")
        if text is not None:
            elem.text = text
        return elem

    # FileHeader
    header = fe(root, "FileHeader")
    fe(header, "SchemaVersion", "3.2.2")
    fe(header, "Modality", "I")  # Individual
    fe(header, "InvoiceIssuerType", "EM")  # Emisor (Vendor)

    batch = fe(header, "Batch")
    fe(batch, "BatchIdentifier", f"{invoice.invoice_number}-BATCH")
    fe(batch, "InvoicesCount", "1")
    total_invoices_amt = fe(batch, "TotalInvoicesAmount")
    fe(total_invoices_amt, "TotalAmount", f"{invoice.total_amount:.2f}")
    total_out_amt = fe(batch, "TotalOutstandingAmount")
    fe(total_out_amt, "TotalAmount", f"{invoice.total_amount:.2f}")
    total_exec_amt = fe(batch, "TotalExecutableAmount")
    fe(total_exec_amt, "TotalAmount", f"{invoice.total_amount:.2f}")
    fe(batch, "InvoiceCurrencyCode", invoice.currency)

    # Parties
    parties = fe(root, "Parties")

    def party(tag: str, stated: Party, number: str | None) -> None:
        if stated.address and stated.address.country_code not in (None, "ES"):
            # Would need OverseasAddress and another residence type.
            raise EN16931Error(f"{stated.name!r} is outside Spain; this export only covers Spanish parties")
        node = fe(parties, tag)
        tax_id = fe(node, "TaxIdentification")
        fe(tax_id, "PersonTypeCode", "J")  # Legal Entity
        fe(tax_id, "ResidenceTypeCode", "R")  # Resident
        if number:
            fe(tax_id, "TaxIdentificationNumber", number)
        legal = fe(node, "LegalEntity")
        fe(legal, "CorporateName", stated.name)
        address = stated.address
        if address is None:
            return
        block = fe(legal, "AddressInSpain")
        for name, value in (
            ("Address", address.street or address_line(address)),
            ("PostCode", address.postal_code),
            ("Town", address.city),
            ("Province", address.region),
            ("CountryCode", "ESP" if address.country_code == "ES" else None),
        ):
            if value:
                fe(block, name, value)

    party("SellerParty", invoice.seller, vat_number(invoice.seller))
    party("BuyerParty", invoice.buyer, tax_number(invoice.buyer))

    # Invoices
    invoices = fe(root, "Invoices")
    inv = fe(invoices, "Invoice")

    inv_header = fe(inv, "InvoiceHeader")
    fe(inv_header, "InvoiceNumber", invoice.invoice_number)
    fe(inv_header, "InvoiceDocumentType", "FC")  # Factura Completa
    fe(inv_header, "InvoiceClass", "OO")  # Original

    inv_issue = fe(inv, "InvoiceIssueData")
    fe(inv_issue, "IssueDate", invoice.issue_date.isoformat())
    fe(inv_issue, "InvoiceCurrencyCode", invoice.currency)
    fe(inv_issue, "TaxCurrencyCode", invoice.currency)

    # TaxesOutputs
    taxes_out = fe(inv, "TaxesOutputs")
    tax_elem = fe(taxes_out, "Tax")
    fe(tax_elem, "TaxTypeCode", "01")  # IVA
    rate = implied_rate(invoice)
    if rate is None:
        raise EN16931Error("the invoice states no VAT rate and none follows from its amounts")
    before_taxes = money(invoice.subtotal) - money(invoice.discount_amount) + money(invoice.shipping_amount)
    fe(tax_elem, "TaxRate", f"{rate:.2f}")
    taxable_base = fe(tax_elem, "TaxableBase")
    fe(taxable_base, "TotalAmount", f"{_taxable_base(invoice, before_taxes, rate):.2f}")
    tax_amt = fe(tax_elem, "TaxAmount")
    fe(tax_amt, "TotalAmount", f"{invoice.tax_amount:.2f}")

    # InvoiceTotals
    inv_totals = fe(inv, "InvoiceTotals")
    fe(inv_totals, "TotalGrossAmount", f"{invoice.subtotal:.2f}")
    if invoice.discount_amount > 0:
        fe(inv_totals, "TotalGeneralDiscounts", f"{invoice.discount_amount:.2f}")
    if invoice.shipping_amount > 0:
        fe(inv_totals, "TotalGeneralSurcharges", f"{invoice.shipping_amount:.2f}")
    fe(inv_totals, "TotalGrossAmountBeforeTaxes", f"{before_taxes:.2f}")
    fe(inv_totals, "TotalTaxOutputs", f"{invoice.tax_amount:.2f}")
    fe(inv_totals, "TotalTaxesWithheld", "0.00")
    fe(inv_totals, "InvoiceTotal", f"{invoice.total_amount:.2f}")
    fe(inv_totals, "TotalOutstandingAmount", f"{invoice.total_amount:.2f}")
    fe(inv_totals, "TotalExecutableAmount", f"{invoice.total_amount:.2f}")

    # Items
    items_elem = fe(inv, "Items")
    for item in invoice.line_items:
        line = fe(items_elem, "InvoiceLine")
        fe(line, "ItemDescription", item.description)
        fe(line, "Quantity", _qty(item.quantity))
        fe(line, "UnitPriceWithoutTax", _fmt_price(Decimal(str(item.unit_price))))
        fe(line, "TotalCost", f"{item.total:.2f}")
        fe(line, "GrossAmount", f"{item.total:.2f}")

    # PaymentDetails
    if iban(invoice):
        payment_details = fe(inv, "PaymentDetails")
        installment = fe(payment_details, "Installment")
        fe(
            installment,
            "InstallmentDueDate",
            (invoice.due_date or invoice.issue_date).isoformat(),
        )
        fe(installment, "InstallmentAmount", f"{invoice.total_amount:.2f}")
        fe(installment, "PaymentMeans", "04")  # Transferencia
        fe(installment, "AccountToBeCredited", iban(invoice))

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    )
