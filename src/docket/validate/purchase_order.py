"""Business rules for purchase orders."""
from __future__ import annotations

from ..catalog.models import PurchaseOrder
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .dates import _check_date_range
from .numbers import _isclose
from .tax_ids import _check_party_ids
from .text import _same_entity


def validate_purchase_order(po: PurchaseOrder, ctx: ValidationContext) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if not po.po_number.strip():
        issues.append(
            ValidationIssue(
                field="po_number", message="empty PO number", severity="error"
            )
        )
    if not po.supplier.name.strip():
        issues.append(ValidationIssue(field="supplier.name", message="empty supplier name"))
    if not po.buyer.name.strip():
        issues.append(ValidationIssue(field="buyer.name", message="empty buyer name"))

    if _same_entity(po.supplier.name, po.buyer.name):
        issues.append(
            ValidationIssue(
                field="buyer.name",
                message="supplier and buyer resolve to the same entity",
                severity="error",
            )
        )
    issues.extend(_check_party_ids(po.supplier, "supplier", ctx.raw_text))
    issues.extend(_check_party_ids(po.buyer, "buyer", ctx.raw_text))

    issues.extend(_check_date_range("po_date", po.po_date, max_years_ahead=1))

    if ctx.raw_text is not None:
        amounts_read = {"subtotal": po.subtotal, "total_amount": po.total_amount}
        if po.tax_amount:
            amounts_read["tax_amount"] = po.tax_amount
        issues.extend(_check_cited_sources(po, ctx.raw_text, amounts_read, rows=False))

    expected_total = round(po.subtotal + po.tax_amount, 2)
    if not _isclose(expected_total, po.total_amount):
        issues.append(
            ValidationIssue(
                field="total_amount",
                message=f"subtotal ({po.subtotal:.2f}) + tax ({po.tax_amount:.2f}) = {expected_total:.2f}, total_amount says {po.total_amount:.2f}",
                severity="error",
            )
        )

    if po.line_items:
        for idx, item in enumerate(po.line_items):
            expected_line = round(item.quantity * item.unit_price, 2)
            if not _isclose(expected_line, item.total):
                issues.append(
                    ValidationIssue(
                        field=f"line_items[{idx}]",
                        message=f"quantity ({item.quantity}) * unit_price ({item.unit_price:.2f}) = {expected_line:.2f}, total says {item.total:.2f}",
                        severity="error",
                    )
                )
        items_sum = round(sum(i.total for i in po.line_items), 2)
        if not _isclose(items_sum, po.subtotal):
            issues.append(
                ValidationIssue(
                    field="line_items",
                    message=f"line items sum to {items_sum:.2f}, subtotal is {po.subtotal:.2f}",
                    severity="error",
                )
            )

    return issues
