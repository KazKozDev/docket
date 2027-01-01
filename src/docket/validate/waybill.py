"""Business rules for waybills."""
from __future__ import annotations

from ..catalog.models import Waybill
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .dates import _check_date_range
from .numbers import _isclose
from .text import _same_entity


def validate_waybill(wb: Waybill, ctx: ValidationContext) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    if not wb.waybill_number.strip():
        issues.append(
            ValidationIssue(
                field="waybill_number", message="empty waybill number", severity="error"
            )
        )
    if not wb.shipper_name.strip():
        issues.append(
            ValidationIssue(
                field="shipper_name", message="empty shipper name", severity="error"
            )
        )
    if not wb.consignee_name.strip():
        issues.append(
            ValidationIssue(
                field="consignee_name", message="empty consignee name", severity="error"
            )
        )

    if _same_entity(wb.shipper_name, wb.consignee_name):
        issues.append(
            ValidationIssue(
                field="consignee_name",
                message="shipper and consignee resolve to the same entity",
                severity="error",
            )
        )

    issues.extend(_check_date_range("waybill_date", wb.waybill_date, max_years_ahead=1))

    if not wb.items:
        issues.append(ValidationIssue(field="items", message="no goods, and a waybill lists what is carried"))

    if wb.items:
        # Check quantities
        calc_qty = sum(item.quantity for item in wb.items)
        if wb.total_quantity is not None and not _isclose(calc_qty, wb.total_quantity):
            issues.append(
                ValidationIssue(
                    field="total_quantity",
                    message=f"sum of item quantities ({calc_qty}) does not match total_quantity ({wb.total_quantity})",
                    severity="error",
                )
            )

        # Check weights if provided
        items_with_weight = [
            i.gross_weight_kg for i in wb.items if i.gross_weight_kg is not None
        ]
        if items_with_weight and wb.total_gross_weight_kg is not None:
            sum_weight = sum(items_with_weight)
            if not _isclose(sum_weight, wb.total_gross_weight_kg):
                issues.append(
                    ValidationIssue(
                        field="total_gross_weight_kg",
                        message=f"sum of item gross weights ({sum_weight:.2f} kg) does not match total_gross_weight_kg ({wb.total_gross_weight_kg:.2f} kg)",
                        severity="error",
                    )
                )

        # Check pricing if provided
        for idx, item in enumerate(wb.items):
            if item.unit_price is not None and item.total_price is not None:
                expected_p = round(item.quantity * item.unit_price, 2)
                if not _isclose(expected_p, item.total_price):
                    issues.append(
                        ValidationIssue(
                            field=f"items[{idx}].total_price",
                            message=f"quantity ({item.quantity}) * unit_price ({item.unit_price:.2f}) = {expected_p:.2f}, does not match total_price {item.total_price:.2f}",
                            severity="error",
                        )
                    )

        if wb.total_amount is not None:
            items_prices = [
                i.total_price for i in wb.items if i.total_price is not None
            ]
            if items_prices:
                calc_total = round(sum(items_prices), 2)
                if not _isclose(calc_total, wb.total_amount):
                    issues.append(
                        ValidationIssue(
                            field="total_amount",
                            message=f"sum of item prices ({calc_total:.2f}) does not match total_amount ({wb.total_amount:.2f})",
                            severity="error",
                        )
                    )

    if ctx.raw_text is not None:
        totals = ("total_quantity", "total_gross_weight_kg", "total_net_weight_kg", "total_amount")
        stated = {name: value for name in totals if (value := getattr(wb, name))}
        issues.extend(_check_cited_sources(wb, ctx.raw_text, stated))
    return issues
