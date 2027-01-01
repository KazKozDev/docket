"""Business rules for receipts."""
from __future__ import annotations

from .. import checksums
from ..catalog.models import Receipt
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .dates import _check_date_convention, _check_date_range
from .numbers import _isclose
from .receipt_numbers import check_merchant_number
from .receipt_page import check_cut_name, check_document_number, check_tax_table
from .tax_ids import _TAX_ID_RE, _bare_tax_number_ok, _tax_country
from .witness import _check_witness_contradicts, _unconfirmed_vlm_issue

# Cash rounding (to 0.05 in MY, CH, ...) between the total and what was paid.
_CASH_ROUNDING = 0.05


def _error(field: str, message: str) -> ValidationIssue:
    return ValidationIssue(field=field, message=message)


def _check_merchant_tax_id(rec: Receipt, raw_text: str | None) -> list[ValidationIssue]:
    value, field = rec.merchant_tax_id, "merchant_tax_id"
    if not value:
        return []
    country = _tax_country(value, rec.merchant_country, raw_text)
    bare_verdict = _bare_tax_number_ok(value, country)
    if bare_verdict is False:
        return [_error(field, f"{value!r} fails the {country} tax number checksum or format")]
    if bare_verdict:
        return []
    if checksums.is_vat_shaped(value):
        vat_ok = checksums.validate_vat(value)
        if vat_ok is False:
            return [_error(field, f"{value!r} fails its country's VAT checksum")]
        if vat_ok is None:
            return [ValidationIssue(
                field=field,
                message=(
                    f"{value!r} — format looks plausible but no checksum "
                    "algorithm is implemented for this country, so it isn't verified"
                ),
                severity="warning",
            )]
        return []
    tax_ok, scheme = checksums.validate_tax_id(value)
    if tax_ok is False:
        return [_error(field, f"{value!r} fails the {scheme} checksum or format")]
    if tax_ok is None and not _TAX_ID_RE.match(value):
        return [ValidationIssue(field=field, message=f"{value!r} doesn't look like a tax ID", severity="warning")]
    return []


def _check_line_prices(rec: Receipt) -> list[ValidationIssue]:
    """Quantity times unit price is the line price.

    Receipts in GST/VAT-inclusive countries (MY, SG, AU, most of the EU)
    print item prices with the tax already in, and sometimes a pre-tax unit
    price beside a tax-inclusive line total. The tax rate the receipt states
    lets both layouts be checked instead of flagged.
    """
    pre_tax = rec.subtotal or (rec.total_amount - rec.tax_amount)
    tax_rate = rec.tax_amount / pre_tax if rec.tax_amount > 0 and pre_tax > 0 else 0.0
    issues: list[ValidationIssue] = []
    for idx, item in enumerate(rec.items):
        if item.unit_price is None or not item.quantity > 0:
            continue
        expected = round(item.quantity * item.unit_price, 2)
        with_tax = round(expected * (1 + tax_rate), 2)
        if _isclose(expected, item.price) or (tax_rate and _isclose(with_tax, item.price)):
            continue
        issues.append(_error(
            f"items[{idx}]",
            f"quantity ({item.quantity}) * unit_price ({item.unit_price:.2f}) = "
            f"{expected:.2f}, does not match line price {item.price:.2f}",
        ))
    return issues


def _check_items_sum(rec: Receipt) -> list[ValidationIssue]:
    """The items add up to the amount before tax.

    Line items are pre-tax and pre-tip, after line discounts. Coupons are
    extracted as discount_amount, but receipts print them either above the
    SUBTOTAL (the stated subtotal is then items_sum - discount) or below it
    (the stated subtotal is then items_sum). Either reading is consistent;
    only flag when neither closes.
    """
    if not rec.items:
        return []
    items_sum = sum(i.price for i in rec.items)
    if rec.subtotal > 0:
        base = rec.subtotal
        candidates = [rec.subtotal, rec.subtotal + rec.discount_amount]
    else:
        # No subtotal line: back tax, tip and discount out of the total.
        base = rec.total_amount - rec.tax_amount - rec.tip_amount + rec.discount_amount
        candidates = [base]
    # Tax-inclusive item prices sum to the pre-tax amount plus the tax.
    if rec.tax_amount > 0:
        candidates += [c + rec.tax_amount for c in candidates]
    if any(_isclose(items_sum, c) for c in candidates):
        return []
    with_tax = f" or {base + rec.tax_amount:.2f} with it" if rec.tax_amount > 0 else ""
    return [_error(
        "items",
        f"items sum to {items_sum:.2f}, but the amount they should match is {base:.2f} before tax{with_tax}",
    )]


def _check_total(rec: Receipt) -> list[ValidationIssue]:
    """Subtotal, tax, tip and discount make the total. The stated subtotal
    may already have the discount applied, so either layout is accepted."""
    if not rec.subtotal > 0:
        return []
    without_discount = rec.subtotal + rec.tax_amount + rec.tip_amount
    with_discount = without_discount - rec.discount_amount
    expected = [with_discount, without_discount]
    # "Total incl. GST 38.90 / GST 6% 2.20": the tax is shown but already
    # inside the subtotal, so it is not added on top.
    if rec.tax_amount > 0:
        expected += [with_discount - rec.tax_amount, without_discount - rec.tax_amount]
    if any(_isclose(e, rec.total_amount) for e in expected):
        return []
    return [_error(
        "total_amount",
        f"subtotal + tax + tip - discount = {with_discount:.2f} "
        f"(or, with the discount already in the subtotal, "
        f"{without_discount:.2f}), total_amount says {rec.total_amount:.2f}",
    )]


def _check_payment(rec: Receipt) -> list[ValidationIssue]:
    """Cash handed over minus change returned is what was charged. It catches
    a total whose decimal point the OCR dropped ("170" for 1.70, beside
    "Cash 100.00 / Change 98.30") — self-consistent on its own, but not with
    the payment block."""
    if rec.amount_tendered is None or rec.change_given is None:
        return []
    paid = rec.amount_tendered - rec.change_given
    if _isclose(paid, rec.total_amount, tol=_CASH_ROUNDING):
        return []
    return [_error(
        "total_amount",
        f"amount tendered {rec.amount_tendered:.2f} - change {rec.change_given:.2f} "
        f"= {paid:.2f}, total_amount says {rec.total_amount:.2f}",
    )]


def _check_against_page(
    rec: Receipt, raw_text: str, witness_pages: list[str | None] | None
) -> list[ValidationIssue]:
    """The amounts against the cited lines and a second OCR reading."""
    stated = {
        name: value for name in ("subtotal", "tax_amount", "tip_amount", "discount_amount")
        if (value := getattr(rec, name))
    }
    payment = {name: value for name in ("amount_tendered", "change_given") if (value := getattr(rec, name))}
    issues = _check_cited_sources(rec, raw_text, {"total_amount": rec.total_amount, **payment, **stated})
    # Not the payment block: Tesseract reads "CASH 150.00" on thermal paper
    # as noise often enough that a disagreement proves nothing there, and
    # tender minus change is already checked against the total.
    witness_fields = [
        ("total_amount", rec.total_amount),
        *stated.items(),
        *((f"items[{n}].price", item.price) for n, item in enumerate(rec.items)),
    ]
    return issues + _check_witness_contradicts(rec, witness_pages, witness_fields)


def validate_receipt(rec: Receipt, ctx: ValidationContext) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if ctx.vlm_unconfirmed:
        issues.append(_unconfirmed_vlm_issue())
    if not rec.merchant_name.strip():
        issues.append(_error("merchant_name", "empty merchant name"))
    # A receipt is proof of a purchase that already happened.
    issues.extend(_check_date_range("transaction_date", rec.transaction_date, max_years_ahead=1))
    if ctx.raw_text:
        issues.extend(_check_date_convention([("transaction_date", rec.transaction_date)], ctx.raw_text))
    issues.extend(_check_merchant_tax_id(rec, ctx.raw_text) or check_merchant_number(rec, ctx.raw_text))
    for check in (_check_line_prices, _check_items_sum, _check_total, _check_payment):
        issues.extend(check(rec))
    if ctx.raw_text:
        for page_check in (check_tax_table, check_document_number, check_cut_name):
            issues.extend(page_check(rec, ctx.raw_text))
    if ctx.raw_text is not None:
        issues.extend(_check_against_page(rec, ctx.raw_text, ctx.witness_pages))
    return issues
