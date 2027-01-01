"""Business rules for invoices and credit notes."""
from __future__ import annotations

from .. import checksums
from ..catalog.models import CreditNote
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .dates import (
    _check_date_convention,
    _check_date_range,
    _check_due_date_left_out,
    _check_due_date_on_page,
)
from .numbers import _isclose, _line_explained, _percents_on_line
from .tax_ids import _BIC_RE, _check_party_ids
from .text import _same_entity
from .witness import _check_witness_contradicts, _unconfirmed_vlm_issue


def validate_billing(inv, ctx: ValidationContext) -> list[ValidationIssue]:
    """Invoice, tax invoice and credit note: one set of rules, since they
    share their structure (see catalog.models._Billing)."""
    raw_text, witness_pages = ctx.raw_text, ctx.witness_pages
    issues: list[ValidationIssue] = []
    if ctx.vlm_unconfirmed:
        issues.append(_unconfirmed_vlm_issue())

    number_field = "credit_note_number" if isinstance(inv, CreditNote) else "invoice_number"
    if not getattr(inv, number_field).strip():
        issues.append(ValidationIssue(field=number_field, message=f"empty {number_field.replace('_', ' ')}"))

    if inv.due_date and inv.due_date < inv.issue_date:
        issues.append(
            ValidationIssue(field="due_date", message="due_date is before issue_date")
        )

    # An invoice records something already billed, so its issue date can't be
    # meaningfully in the future; payment terms can run a while, so due dates
    # get more room.
    issues.extend(_check_date_range("issue_date", inv.issue_date, max_years_ahead=1))
    issues.extend(_check_date_range("due_date", inv.due_date, max_years_ahead=10))
    if ctx.raw_text:
        issues.extend(_check_due_date_on_page(inv, ctx.raw_text))
        issues.extend(_check_due_date_left_out(inv, ctx.raw_text))

    issues.extend(_check_party_ids(inv.seller, "seller"))
    issues.extend(_check_party_ids(inv.buyer, "buyer"))

    account = inv.payment_account
    if account is not None and account.iban and not checksums.validate_iban(account.iban):
        # Two different findings with two different remedies: a real IBAN
        # with a bad check digit means compare the digits, a string that was
        # never an IBAN means ask the vendor for the number. Reporting the
        # second as the first sends a reviewer looking for a typo that isn't
        # there — seen on a template whose IBAN field still read "[IBAN code]".
        clean_iban = account.iban.replace(" ", "").upper()
        if clean_iban[:2] in checksums._NON_IBAN_COUNTRIES:
            message = (
                f"{account.iban!r} starts with country code {clean_iban[:2]!r}, but the "
                "United States / Canada does not use IBANs (use ABA Routing / Transit number instead)"
            )
        elif checksums.is_iban_shaped(account.iban):
            message = f"{account.iban!r} fails the IBAN mod-97 checksum"
        else:
            message = (
                f"{account.iban!r} is not an IBAN — the document states no usable "
                f"account number for this vendor"
            )
        issues.append(ValidationIssue(field="payment_account.iban", message=message))

    if account is not None and account.bic:
        clean_bic = account.bic.replace(" ", "").upper()
        if not _BIC_RE.match(clean_bic):
            issues.append(
                ValidationIssue(
                    field="payment_account.bic",
                    message=f"{account.bic!r} is not a valid 8- or 11-character SWIFT/BIC code",
                    severity="warning",
                )
            )

    if _same_entity(inv.seller.name, inv.buyer.name):
        issues.append(
            ValidationIssue(
                field="buyer.name",
                message="seller and buyer resolve to the same entity",
                severity="warning",
            )
        )

    if inv.tax_rate_percent is not None:
        if inv.tax_rate_percent < 0 or inv.tax_rate_percent > 100:
            issues.append(
                ValidationIssue(
                    field="tax_rate_percent",
                    message=f"tax_rate_percent ({inv.tax_rate_percent}) is out of reasonable range (0-100%)",
                    severity="warning",
                )
            )
        elif inv.subtotal > 0:
            expected_tax = round(inv.subtotal * (inv.tax_rate_percent / 100.0), 2)
            if abs(inv.tax_amount - expected_tax) > 0.05:
                issues.append(
                    ValidationIssue(
                        field="tax_rate_percent",
                        message=(
                            f"tax_rate_percent ({inv.tax_rate_percent}%) on subtotal ({inv.subtotal:.2f}) "
                            f"yields {expected_tax:.2f}, but tax_amount is {inv.tax_amount:.2f}"
                        ),
                        severity="warning",
                    )
                )

    locations = getattr(inv, "field_locations", None) or {}
    page_rates = _percents_on_line(raw_text) if raw_text else []
    for n, li in enumerate(inv.line_items, start=1):
        # quantity × unit_price must equal the line total. Cheap, always true,
        # and the only check that catches a garbled *price* — a wrong unit
        # price leaves every other total intact, so the invoice-level
        # arithmetic still adds up and nothing else notices.
        row_quotes = " ".join(loc.quote for key, loc in locations.items()
                              if key.startswith(f"line_items[{n - 1}].") and loc.quote)
        rates = [r for r in (li.tax_rate_percent, inv.tax_rate_percent) if r] + page_rates
        if not _line_explained(li.quantity, li.unit_price, li.total, _percents_on_line(row_quotes), rates):
            issues.append(
                ValidationIssue(
                    field=f"line_items[{n - 1}]",
                    message=(
                        f"line {n} ({li.description!r}): {li.quantity:g} × {li.unit_price:.2f} "
                        f"= {li.quantity * li.unit_price:.2f}, but the line total says {li.total:.2f}"
                    ),
                )
            )

    if inv.line_items:
        computed_subtotal = sum(li.total for li in inv.line_items)
        # A credit or correction may print its lines negative and its totals
        # positive; the amounts are the same.
        if not _isclose(computed_subtotal, inv.subtotal) and not (
            all(li.total <= 0 for li in inv.line_items) and _isclose(-computed_subtotal, inv.subtotal)
        ):
            issues.append(
                ValidationIssue(
                    field="subtotal",
                    message=f"line items sum to {computed_subtotal:.2f}, subtotal says {inv.subtotal:.2f}",
                )
            )

    expected_total = (
        inv.subtotal + inv.tax_amount + inv.shipping_amount - inv.discount_amount
    )
    if not _isclose(expected_total, inv.total_amount):
        issues.append(
            ValidationIssue(
                field="total_amount",
                message=(
                    f"subtotal + tax + shipping - discount = {expected_total:.2f}, "
                    f"total_amount says {inv.total_amount:.2f}"
                ),
            )
        )

    if raw_text is not None:
        numeric_fields = {"subtotal": inv.subtotal, "total_amount": inv.total_amount}
        numeric_fields.update(
            {
                field: value
                for field, value in {
                    "tax_amount": inv.tax_amount,
                    "shipping_amount": inv.shipping_amount,
                    "discount_amount": inv.discount_amount,
                }.items()
                if value != 0
            }
        )
        issues.extend(
            _check_cited_sources(
                inv,
                raw_text,
                numeric_fields,
            )
        )
        witness_fields: list[tuple[str, float]] = [
            ("subtotal", inv.subtotal),
            ("total_amount", inv.total_amount),
        ]
        for name in ("tax_amount", "shipping_amount", "discount_amount"):
            if getattr(inv, name) != 0:
                witness_fields.append((name, getattr(inv, name)))
        for n, li in enumerate(inv.line_items):
            witness_fields.extend(
                [
                    (f"line_items[{n}].quantity", li.quantity),
                    (f"line_items[{n}].unit_price", li.unit_price),
                    (f"line_items[{n}].total", li.total),
                ]
            )
        issues.extend(_check_witness_contradicts(inv, witness_pages, witness_fields))
        date_fields = [("issue_date", inv.issue_date)]
        if inv.due_date is not None:
            date_fields.append(("due_date", inv.due_date))
        issues.extend(_check_date_convention(date_fields, raw_text))

    return issues
