"""Business-rule validation layer.

Pydantic already rejects malformed types (bad dates, missing required
fields) before an object gets here — this module checks things a schema
can't express: totals that don't add up, dates in the wrong order, IDs
that don't look like IDs. Classic NLP/rules territory, deliberately kept
free of any LLM call.
"""
from __future__ import annotations

from ..catalog.registry import SchemaSpec, ValidationContext
from ..layout.models import PageLayout
from ..page_evidence import (
    check_currency,
    check_finite_numbers,
    check_identifiers_on_page,
)
from ..schemas import ValidationIssue
from .bank_statement import validate_bank_statement
from .billing import validate_billing
from .citations import (
    _check_cited_identifiers,
    _check_cited_names,
    _check_material_locations,
    _check_name_legibility,
)
from .columns import check_party_columns
from .contract import assess_contract_risks, validate_contract
from .dates import _check_cited_dates
from .purchase_order import validate_purchase_order
from .receipt import validate_receipt
from .roles import check_roles
from .rows import check_lost_rows
from .support import check_support
from .waybill import validate_waybill
from .witness import check_second_reading


def validate(
    document,
    raw_text: str | None = None,
    *,
    pages: list[str] | None = None,
    page_layouts: list[PageLayout] | None = None,
    witness_pages: list[str | None] | None = None,
    second_readings: list[str | None] | None = None,
    vlm_unconfirmed: bool = False,
    spec: SchemaSpec | None = None,
) -> list[ValidationIssue]:
    """Every deterministic check for one extracted document.

    `spec` is the schema the document was extracted with; when omitted it is
    looked up by the document's model. Citation checks run for the spec's
    cited fields, then each of its validators. `page_layouts` adds the checks
    that need to know where on the page a value stands.
    """
    from ..catalog import for_model

    spec = spec or for_model(type(document))
    if spec is None:
        raise TypeError(f"{type(document).__name__} is not a registered schema; pass spec=")
    # Page identity comes from acquisition, never from whether OCR happened
    # to include a synthetic marker. Serialize the same 1-based page contract
    # used by extraction for every input format, including single images.
    if pages is not None:
        raw_text = "\n".join(f"[PAGE {number}]\n{text}" for number, text in enumerate(pages, 1))
    if second_readings and witness_pages:  # one page is compared one way
        witness_pages = [None if second else witness
                         for witness, second in zip(witness_pages, second_readings, strict=True)]
    ctx = ValidationContext(
        raw_text=raw_text,
        pages=pages,
        witness_pages=witness_pages,
        second_readings=second_readings,
        vlm_unconfirmed=vlm_unconfirmed,
    )
    issues: list[ValidationIssue] = []
    if raw_text and spec.required_citations:
        issues.extend(_check_material_locations(document, raw_text, spec.required_citations))
    if raw_text:
        issues.extend(_check_cited_dates(document, raw_text))
        issues.extend(_check_cited_identifiers(document, raw_text))
        issues.extend(_check_cited_names(document, raw_text))
    issues.extend(check_finite_numbers(document))
    issues.extend(check_currency(document, raw_text))
    issues.extend(_check_name_legibility(document))
    for validator in spec.validators:
        issues.extend(validator(document, ctx) or [])
    if raw_text:
        issues.extend(check_identifiers_on_page(document, raw_text))
        issues.extend(check_roles(document, raw_text))
        issues.extend(check_party_columns(document, page_layouts or []))
        issues.extend(check_lost_rows(document, spec.line_items, raw_text))
        if second_readings:
            issues.extend(check_second_reading(document, raw_text, second_readings))
        reported = {i.field for i in issues if i.severity == "error"}
        issues.extend(i for i in check_support(document, raw_text) if i.field not in reported)
    return issues


__all__ = [
    "assess_contract_risks",
    "validate",
    "validate_bank_statement",
    "validate_billing",
    "validate_contract",
    "validate_purchase_order",
    "validate_receipt",
    "validate_waybill",
]
