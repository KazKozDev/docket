"""Each value against the line the model says it came from."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..schemas import ValidationIssue
from .numbers import _QUANTITY_RE, _amounts_on_line, _isclose, _percents_on_line
from .text import _alnum, _appears_in, _core_name, _normalize, value_at


def _item_numeric_fields(document) -> dict[str, float]:
    """Every numeric value of every repeated-list row, keyed by its schema
    path (spec.line_items knows where each schema keeps them). Line items are
    where a model fabricates least visibly — a made-up row that balances the
    totals — so their grounding is checked like any top-level amount."""
    from ..catalog import for_model

    spec = for_model(type(document))
    spec_items = spec.line_items if spec is not None else None
    if spec_items is None:
        return {}
    out: dict[str, float] = {}
    for i, _item in enumerate(value_at(document, spec_items.path) or []):
        for attr in dict.fromkeys(spec_items.columns.values()):
            value = value_at(document, f"{spec_items.path}[{i}].{attr}")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[f"{spec_items.path}[{i}].{attr}"] = float(value)
    return out


def _check_cited_sources(
    document, raw_text: str, numeric_fields: dict[str, float], *, rows: bool = True
) -> list[ValidationIssue]:
    """Verify each field against the line the model says it came from.

    This replaced a keyword search — "find a line mentioning tax, read the
    amount near it" — that had to be told every place a keyword appears
    without being that field's amount. That list turned out to be endless:
    a tax ID, a table column header, "Total excluding VAT", a "GST #" in the
    footer's legal text, the word "discount" inside a product name. Each fix
    was one more entry in a blacklist, and the list of places a word can
    appear has no end. The mirror problem was just as bad: the search had
    never heard of "HST", so on a Canadian invoice it sailed past the real
    tax line and objected to the registration number in the footer.

    The label is the thing we kept guessing at — and the model has just read
    it. So it cites the line, and the checking left to do is exact: does
    that line exist in the document, and does it contain the number claimed?
    Both are string and arithmetic operations, which is what a machine can
    be trusted with. No keywords, in any language.

    What it cannot do is notice an omission: a model that dropped the tax
    line will not cite it either. That's covered separately, by requiring
    every amount in the document's totals block to find a home.
    """
    issues: list[ValidationIssue] = []
    locations = getattr(document, "field_locations", None) or {}
    normalized_text = _normalize(raw_text)
    item_fields = _item_numeric_fields(document) if rows else {}
    numeric_fields = {**item_fields, **numeric_fields}

    for field, value in numeric_fields.items():
        source_text = normalized_text
        location = locations.get(field)
        cited = location.quote if location is not None else None
        if not cited or not cited.strip():
            # Line items get no per-field warning: an uncited row is reported
            # once, below, rather than as dozens of warnings.
            if "[PAGE " in raw_text and field not in item_fields:
                # No citation means the value was computed, not read. Real
                # invoices do this: one printed "Total excl. VAT 372.00" and
                # "Total incl. VAT 450.12" and no VAT line at all, so the tax
                # could only be derived. That's a different epistemic status,
                # worth recording — but an absence of evidence is not an
                # error, and shouldn't queue a correct extraction for review.
                issues.append(
                    ValidationIssue(
                        field=field,
                        message=(
                            f"{field}={value:.2f} is not stated on any line — it was derived "
                            f"rather than read, so nothing independent confirms it"
                        ),
                        severity="warning",
                    )
                )
            continue

        # Narrow the search to the cited page when the text is paginated. Text
        # handed in without page markers is one page by definition, so a
        # citation to page 1 is checked against all of it — the validator has
        # no business demanding a marker its caller never added.
        if location is not None and "[PAGE " in raw_text:
            marker = f"[PAGE {location.page}]"
            if marker not in raw_text:
                issues.append(
                    ValidationIssue(
                        field=field,
                        message=f"source citation refers to absent page {location.page}",
                    )
                )
                continue
            start = raw_text.index(marker) + len(marker)
            end = raw_text.find("[PAGE ", start)
            source_text = _normalize(raw_text[start : end if end >= 0 else None])

        # Garbled OCR lines are evidence of a bad transcript, not reading
        # material — quote them truncated so review output stays legible.
        short_cited = cited if len(cited) <= 80 else cited[:77] + "..."
        if not _appears_in(cited, source_text):
            issues.append(
                ValidationIssue(
                    field=field,
                    message=(
                        f"cited source {short_cited!r} does not appear in the document — "
                        f"the value {value:.2f} is not grounded in anything on the page"
                    ),
                )
            )
            continue

        if field.endswith("tax_rate_percent"):
            # A rate is printed as a percentage, which the amount reading
            # skips on purpose ("19 %" is not an amount).
            rates = _percents_on_line(cited)
            if rates and not any(_isclose(r, value, tol=0.01) for r in rates):
                issues.append(ValidationIssue(
                    field=field,
                    message=f"cited line {short_cited!r} states {', '.join(f'{r:g} %' for r in rates)}, "
                            f"but {field}={value:g}",
                ))
            continue
        if field.endswith(".quantity"):
            # A quantity is a plain count, often glued to its unit ("5Unit(s)",
            # "10Stk"), which the amount reading does not take for a number.
            stated = [float(n.replace(",", ".")) for n in _QUANTITY_RE.findall(cited)]
        else:
            stated = _amounts_on_line(cited)
        if stated and not any(_isclose(s, value, tol=0.02) for s in stated):
            # Not printed — but the row can still ground the value: a derived
            # unit price (4.98 / 2 = 2.49), a line total (2 x 58.50 = 117.00).
            # Only pairs of numbers actually on the cited line count, so an
            # invented amount never derives from a real row.
            derived = any(
                (_isclose(a / b, value, tol=0.02) if b else False)
                or _isclose(a * b, value, tol=0.02)
                for a in stated
                for b in stated
                if a != b
            )
            # A quantity of 1 is the implicit single item: receipts print one
            # price per row and never a "1" — quantity 1 is the schema default
            # and the multiplicative identity, not a fabricated amount.
            implicit_one = value == 1 and field.endswith(".quantity")
            if not derived and not implicit_one:
                issues.append(
                    ValidationIssue(
                        field=field,
                        message=(
                            f"cited line {short_cited!r} states "
                            f"{', '.join(f'{s:.2f}' for s in stated)}, but {field}={value:.2f}"
                        ),
                    )
                )

    if "[PAGE " in raw_text and rows:
        issues.extend(_uncited_rows(document, item_fields, locations))
    return issues


def _uncited_rows(document, item_fields: dict[str, float], locations) -> list[ValidationIssue]:
    """A line-item row none of whose values cites a line is an error.

    Rows go into the export — an XRechnung or Peppol invoice carries every
    line — so a row with no source line is data nothing on the page stands
    behind. One issue for all such rows keeps the review readable.
    """
    rows = sorted({field.split("].", 1)[0] + "]" for field in item_fields})
    uncited = [row for row in rows if not any(key.startswith(f"{row}.") for key in locations)]
    if not uncited:
        return []
    path = uncited[0].split("[", 1)[0]
    return [ValidationIssue(
        field=path,
        message=f"{len(uncited)} of {len(rows)} row(s) cite no source line ({', '.join(uncited[:5])}"
                + (", …" if len(uncited) > 5 else "") + ") — nothing on the page confirms them",
    )]


def _citations_of(document) -> dict[str, str]:
    """The line the extraction says each field came from, whichever of the
    two citation shapes the schema uses.
    """
    locations = getattr(document, "field_locations", None) or {}
    return {f: loc.quote for f, loc in locations.items() if getattr(loc, "quote", None)}


def _check_material_locations(
    document, raw_text: str, fields: tuple[str, ...]
) -> list[ValidationIssue]:
    """Require a page and exact quote for key fields in page-aware pipeline input."""
    if "[PAGE " not in raw_text:
        return []
    issues: list[ValidationIssue] = []
    locations = getattr(document, "field_locations", None) or {}
    for field in fields:
        value = value_at(document, field)
        if value is None or value == "" or value == []:
            continue
        location = locations.get(field)
        if location is None:
            # A list field is properly cited element-wise: 'parties_a[0]' is
            # the citation for the whole 'parties_a' requirement.
            location = next((loc for key, loc in locations.items() if key.startswith(f"{field}[")), None)
        if location is None:
            issues.append(
                ValidationIssue(
                    field=field, message="missing page and source-region citation"
                )
            )
            continue
        marker = f"[PAGE {location.page}]"
        start = raw_text.find(marker)
        if start < 0:
            issues.append(
                ValidationIssue(
                    field=field,
                    message=f"source citation refers to absent page {location.page}",
                )
            )
            continue
        next_page = raw_text.find("[PAGE ", start + len(marker))
        page_text = raw_text[start : next_page if next_page >= 0 else None]
        if not _appears_in(location.quote, _normalize(page_text)):
            issues.append(
                ValidationIssue(
                    field=field,
                    message=f"cited source region does not appear on page {location.page}",
                )
            )
    return issues


def _check_cited_identifiers(document, raw_text: str) -> list[ValidationIssue]:
    """A document number must be printed on the line it cites.

    The location check only proves the quote is on the page; an amount is
    then checked against the numbers on it, a date against its dates. A
    number like "INV-2026-001" had no such check, so a model that read
    one number and wrote another — or cited the header and invented the
    rest — passed. Spacing and punctuation are ignored ("INV 2026/001"
    prints the same identifier); anything else is a different number.
    """
    locations = getattr(document, "field_locations", None) or {}
    issues: list[ValidationIssue] = []
    for field in type(document).model_fields:
        value = getattr(document, field, None)
        location = locations.get(field)
        if not field.endswith("_number") or not isinstance(value, str) or not value.strip():
            continue
        if not _alnum(value):
            issues.append(ValidationIssue(
                field=field, message=f"{value!r} holds no letter or digit — it is not a document number",
            ))
            continue
        if location is None or not (location.quote or "").strip():
            continue
        if _alnum(value) not in _alnum(location.quote):
            quote = location.quote if len(location.quote) <= 60 else location.quote[:57] + "..."
            issues.append(ValidationIssue(
                field=field,
                message=f"{value!r} cites {quote!r}, which does not print it — the value was not read there",
            ))
    return issues


# Party names only: a contact person or a bank's branch is not who the
# document is between, and a label-line citation there is no reason to review.
_NAME_PATH_RE = re.compile(r"(?:^|[._])(?:name|account_holder|parties_[ab]\[\d+\])$")


_NOT_A_PARTY_RE = re.compile(r"contact_name$")


_NAME_MATCH = 0.8


def _name_printed(name: str, quote: str) -> bool:
    """Whether `quote` prints `name`, legal form aside, allowing the few
    characters OCR gets wrong in a name the model then spelled correctly
    ("Acrne Supply" for "Acme Supply")."""
    core, text = _core_name(name), _normalize(quote)
    if not core or core in text:
        return True
    # Japanese and Chinese forms space a name out letter by letter.
    if not core.isascii() and core.replace(" ", "") in text.replace(" ", ""):
        return True
    words, width = text.split(), len(core.split())
    windows = {" ".join(words[i : i + n]) for n in (width - 1, width, width + 1) if n > 0
               for i in range(max(len(words) - n + 1, 1))}
    return any(SequenceMatcher(None, core, w).ratio() >= _NAME_MATCH for w in windows)


def _check_cited_names(document, raw_text: str) -> list[ValidationIssue]:
    """A party name must be printed on the line it cites.

    Names have no arithmetic and no check digit, so without this a model
    that cited the seller line and wrote another company passed every
    check.
    """
    locations = getattr(document, "field_locations", None) or {}
    issues: list[ValidationIssue] = []
    for field, location in locations.items():
        if not _NAME_PATH_RE.search(field) or _NOT_A_PARTY_RE.search(field) or not (location.quote or "").strip():
            continue
        value = value_at(document, field)
        if not isinstance(value, str) or not value.strip():
            continue
        if not _name_printed(value, location.quote):
            quote = location.quote if len(location.quote) <= 60 else location.quote[:57] + "..."
            issues.append(ValidationIssue(
                field=field,
                message=f"{value!r} cites {quote!r}, which does not print it — the name was not read there",
            ))
    return issues


_PARTY_NAME_PATHS = ("merchant_name", "seller.name", "buyer.name", "supplier.name", "shipper_name",
                     "consignee_name", "carrier_name", "bank_name", "account_holder")


# Characters no company name is written with, or a colon inside a word run:
# what a misread photo leaves in a name ("Brisa »concessáo Rodovi: lária").
_ILLEGIBLE_NAME_RE = re.compile(r"[»«¦|~^`¬°{}\[\]<>@#*=\\]|[^\W\d_]:\s*[^\W\d_]")
# A legal form with zeros for letters: "Sp. z 0.0." for "Sp. z o.o.", "s.r.0.".
_ZERO_FOR_O_RE = re.compile(r"(?<![\w.])(?:(?:[a-z]\.\s?)+0\.|0\.\s?0\.?(?!\d))", re.IGNORECASE)


def _check_name_legibility(document) -> list[ValidationIssue]:
    """A party name carrying OCR debris. The name citation cannot see it —
    the quote holds the same misreading — so the name itself is checked."""
    issues: list[ValidationIssue] = []
    for path in _PARTY_NAME_PATHS:
        value = value_at(document, path)
        if isinstance(value, str) and (_ILLEGIBLE_NAME_RE.search(value) or _ZERO_FOR_O_RE.search(value)):
            issues.append(ValidationIssue(
                field=path, message=f"{value!r} holds characters no name is written with — likely misread",
            ))
    return issues
