"""Business rules for bank statements."""
from __future__ import annotations

from .. import checksums
from ..catalog.models import BankStatement
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .numbers import _isclose


def validate_bank_statement(stmt: BankStatement, ctx: ValidationContext) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    if not stmt.bank_name.strip():
        issues.append(
            ValidationIssue(
                field="bank_name", message="empty bank name", severity="error"
            )
        )
    if not stmt.account_holder.strip():
        issues.append(
            ValidationIssue(
                field="account_holder",
                message="empty account holder name",
                severity="error",
            )
        )

    if stmt.statement_period_start > stmt.statement_period_end:
        issues.append(
            ValidationIssue(
                field="statement_period_start",
                message=f"statement period start ({stmt.statement_period_start}) is after end ({stmt.statement_period_end})",
                severity="error",
            )
        )

    # IBAN validation
    if stmt.account_iban and not checksums.validate_iban(stmt.account_iban):
        issues.append(
            ValidationIssue(
                field="account_iban",
                message=f"{stmt.account_iban!r} fails IBAN checksum or format",
                severity="error",
            )
        )

    if ctx.raw_text is not None:
        issues.extend(_check_cited_sources(stmt, ctx.raw_text, {
            name: getattr(stmt, name)
            for name in ("opening_balance", "closing_balance", "total_deposits", "total_withdrawals")
            if getattr(stmt, name)
        }, rows=False))

    # Balance reconciliation formula:
    # opening_balance + total_deposits - total_withdrawals == closing_balance
    expected_closing = round(
        stmt.opening_balance + stmt.total_deposits - stmt.total_withdrawals, 2
    )
    if not _isclose(expected_closing, stmt.closing_balance):
        diff = round(abs(expected_closing - stmt.closing_balance), 2)
        issues.append(
            ValidationIssue(
                field="closing_balance",
                message=(
                    f"opening_balance ({stmt.opening_balance:.2f}) + deposits ({stmt.total_deposits:.2f}) - "
                    f"withdrawals ({stmt.total_withdrawals:.2f}) = {expected_closing:.2f}, "
                    f"does not match closing_balance {stmt.closing_balance:.2f} (diff: {diff:.2f})"
                ),
                severity="error",
            )
        )

    if not stmt.transactions and not _isclose(stmt.opening_balance, stmt.closing_balance):
        issues.append(ValidationIssue(field="transactions", message=(
            f"no transactions, but the balance went from {stmt.opening_balance:.2f} to {stmt.closing_balance:.2f}")))

    # If transactions are listed, verify sum of deposits and withdrawals
    if stmt.transactions:
        calc_deposits = round(
            sum(tx.amount for tx in stmt.transactions if tx.amount > 0), 2
        )
        calc_withdrawals = round(
            sum(abs(tx.amount) for tx in stmt.transactions if tx.amount < 0), 2
        )

        if stmt.total_deposits > 0 and not _isclose(calc_deposits, stmt.total_deposits):
            issues.append(
                ValidationIssue(
                    field="total_deposits",
                    message=f"sum of deposit transactions ({calc_deposits:.2f}) does not match total_deposits ({stmt.total_deposits:.2f})",
                    severity="error",
                )
            )
        if stmt.total_withdrawals > 0 and not _isclose(
            calc_withdrawals, stmt.total_withdrawals
        ):
            issues.append(
                ValidationIssue(
                    field="total_withdrawals",
                    message=f"sum of withdrawal transactions ({calc_withdrawals:.2f}) does not match total_withdrawals ({stmt.total_withdrawals:.2f})",
                    severity="error",
                )
            )

        # Continuity check if balance_after is provided
        running_balance = stmt.opening_balance
        for idx, tx in enumerate(stmt.transactions):
            running_balance = round(running_balance + tx.amount, 2)
            if tx.balance_after is not None and not _isclose(
                running_balance, tx.balance_after
            ):
                issues.append(
                    ValidationIssue(
                        field=f"transactions[{idx}].balance_after",
                        message=(
                            f"transaction {idx} balance_after says {tx.balance_after:.2f}, "
                            f"but running balance calculates to {running_balance:.2f}"
                        ),
                        severity="error",
                    )
                )

    return issues
