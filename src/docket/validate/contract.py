"""Business rules for contracts."""
from __future__ import annotations

from ..catalog.models import Contract
from ..catalog.registry import ValidationContext
from ..schemas import ValidationIssue
from .citations import _check_cited_sources
from .dates import _check_date_range, _date_renderings
from .text import _appears_in, _core_name, _normalize


def _check_contract_against_raw_text(
    c: Contract, raw_text: str
) -> list[ValidationIssue]:
    """Require the extracted fields to be findable in the document.

    A contract has none of the internal redundancy that protects an
    invoice: no arithmetic, no totals cross-checking each other. A party
    name the model reworded — or invented — is indistinguishable from a
    correct one by any rule about the extraction alone. So the check asks
    the one question the model doesn't get to answer: is this string
    actually on the page?
    """
    issues: list[ValidationIssue] = []
    normalized_text = _normalize(raw_text)

    named_parties = [
        (f"{field}[{i}]", value)
        for field, names in (("parties_a", c.parties_a), ("parties_b", c.parties_b))
        for i, value in enumerate(names)
    ]
    for field, value in named_parties:
        if not value.strip():
            continue
        if not _normalize(value):
            # Seen on a real CUAD contract: the provider's name is redacted
            # to "[ * * * ]", which the model transcribed faithfully. The
            # extraction isn't wrong, but the field is unusable, and saying
            # "not in the document" would be a lie — it's there five times.
            issues.append(
                ValidationIssue(
                    field=field,
                    message=f"{value!r} carries no usable name — the document appears to redact this party",
                )
            )
        elif not _appears_in(value, normalized_text):
            issues.append(
                ValidationIssue(
                    field=field,
                    message=f"{value!r} does not appear anywhere in the document text",
                )
            )

    for field, stated in (
        ("contract_title", c.contract_title),
        ("governing_law", c.governing_law),
        ("payment_terms", c.payment_terms),
        ("liability_cap", c.liability_cap),
    ):
        if stated and stated.strip() and not _appears_in(stated, normalized_text):
            issues.append(
                ValidationIssue(
                    field=field,
                    message=f"{stated!r} does not appear in the document text",
                    severity="warning",
                )
            )

    for i, sig in enumerate(c.signatories):
        if sig and sig.strip() and not _appears_in(sig, normalized_text):
            issues.append(
                ValidationIssue(
                    field=f"signatories[{i}]",
                    message=f"{sig!r} does not appear in the document text",
                    severity="warning",
                )
            )

    for field, when in (
        ("effective_date", c.effective_date),
        ("expiration_date", c.expiration_date),
    ):
        if when is None:
            continue
        if any(_appears_in(r, normalized_text) for r in _date_renderings(when)):
            continue
        issues.append(
            ValidationIssue(
                field=field,
                message=(
                    f"{when.isoformat()} could not be found in the document text in any common "
                    f"date format — contracts often spell dates out, so this is worth a look "
                    f"rather than proof of an error"
                ),
                severity="warning",
            )
        )

    return issues


def assess_contract_risks(c: Contract) -> list[str]:
    """Identifies business and legal risk factors deterministically from contract terms."""
    risks: list[str] = []

    # 1. High value with unlimited liability
    if c.contract_value is not None and c.contract_value > 0 and not c.liability_cap:
        risks.append(
            "unlimited liability: high-value contract has no liability cap specified"
        )

    # 2. Auto-renewal trap: agreement auto-renews without unilateral termination for convenience
    if c.auto_renewal and not c.termination_for_convenience:
        risks.append(
            "auto-renewal trap: agreement auto-renews without unilateral termination for convenience"
        )

    # 3. Short notice period: notice period is under 14 days
    if c.notice_period_days is not None and c.notice_period_days < 14:
        risks.append(
            f"short notice period: notice period ({c.notice_period_days} days) is under 14 days"
        )

    # 4. Long cure period: grace period to fix breaches exceeds 60 days
    if c.cure_period_days is not None and c.cure_period_days > 60:
        risks.append(
            f"long cure period: breach cure period ({c.cure_period_days} days) exceeds 60 days"
        )

    return risks


def validate_contract(c: Contract, ctx: ValidationContext) -> list[ValidationIssue]:
    raw_text = ctx.raw_text
    issues: list[ValidationIssue] = []
    if raw_text is not None and c.contract_value:
        issues.extend(_check_cited_sources(c, raw_text, {"contract_value": c.contract_value}, rows=False))

    for field, names in (("parties_a", c.parties_a), ("parties_b", c.parties_b)):
        if not [n for n in names if n.strip()]:
            issues.append(
                ValidationIssue(field=field, message="no party named on this side")
            )

    # An entity can't contract with itself. Comparing raw strings misses the
    # common case, because "Acme Corp" and "Acme Corporation" are one
    # company wearing two spellings.
    for a in c.parties_a:
        for b in c.parties_b:
            core_a, core_b = _core_name(a), _core_name(b)
            if not core_a or not core_b:
                continue
            if core_a == core_b:
                issues.append(
                    ValidationIssue(
                        field="parties_b",
                        message=f"{a!r} and {b!r} are the same entity on both sides",
                    )
                )
            elif core_a in core_b or core_b in core_a:
                issues.append(
                    ValidationIssue(
                        field="parties_b",
                        message=(
                            f"{a!r} and {b!r} share a name — possibly one entity written two "
                            f"ways, possibly a parent and its subsidiary"
                        ),
                        severity="warning",
                    )
                )

    if c.expiration_date and c.expiration_date < c.effective_date:
        issues.append(
            ValidationIssue(
                field="expiration_date",
                message="expiration_date is before effective_date",
            )
        )

    # Contracts can be signed ahead of time and can run for decades (leases,
    # licences), so both windows are wider than an invoice's.
    issues.extend(
        _check_date_range("effective_date", c.effective_date, max_years_ahead=10)
    )
    issues.extend(
        _check_date_range("expiration_date", c.expiration_date, max_years_ahead=100)
    )

    if c.contract_value is not None:
        if c.contract_value < 0:
            issues.append(
                ValidationIssue(
                    field="contract_value",
                    message="contract_value cannot be negative",
                )
            )
        elif c.contract_value > 0 and not c.currency:
            issues.append(
                ValidationIssue(
                    field="currency",
                    message="currency is missing when contract_value is specified",
                    severity="warning",
                )
            )

    if c.currency is not None and c.contract_value is None:
        issues.append(
            ValidationIssue(
                field="contract_value",
                message="currency is specified without a contract_value",
                severity="warning",
            )
        )

    if c.notice_period_days is not None:
        if c.notice_period_days < 0:
            issues.append(
                ValidationIssue(
                    field="notice_period_days",
                    message="notice_period_days cannot be negative",
                )
            )
        elif c.notice_period_days > 365:
            issues.append(
                ValidationIssue(
                    field="notice_period_days",
                    message=f"notice_period_days ({c.notice_period_days}) exceeds 365 days",
                    severity="warning",
                )
            )

    if c.cure_period_days is not None:
        if c.cure_period_days < 0:
            issues.append(
                ValidationIssue(
                    field="cure_period_days",
                    message="cure_period_days cannot be negative",
                )
            )
        elif c.cure_period_days > 180:
            issues.append(
                ValidationIssue(
                    field="cure_period_days",
                    message=f"cure_period_days ({c.cure_period_days}) exceeds 180 days",
                    severity="warning",
                )
            )

    # Assess and record contract risk factors
    risks = assess_contract_risks(c)
    for risk in risks:
        if risk not in c.risk_factors:
            c.risk_factors.append(risk)
        issues.append(
            ValidationIssue(
                field="risk_factors",
                message=risk,
                severity="warning",
            )
        )

    if not c.key_obligations:
        issues.append(
            ValidationIssue(
                field="key_obligations",
                message="no obligations extracted",
                severity="warning",
            )
        )

    if raw_text is not None:
        issues.extend(_check_contract_against_raw_text(c, raw_text))

    return issues
