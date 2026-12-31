"""Values that look right on their own must also be on the page.

A check digit proves an IBAN or a VAT number is well formed, not that it is
this document's; a currency has a default. Neither is caught by arithmetic,
so both are compared with the page text here. No model calls, nothing is
repaired: a value the page does not support is reported.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterator

from pydantic import BaseModel

from .schemas import ValidationIssue

# Fields the schemas mark as bank or tax identifiers (`pii` in the JSON Schema).
_IDENTIFIER_KINDS = frozenset({"bank_account", "tax_id"})

# ISO 4217 codes in use, plus HRK, BGN and ANG, which older documents still carry.
ISO_4217 = frozenset(
    """AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
    CAD CDF CHF CLF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD
    GNF GTQ GYD HKD HNL HRK HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT
    LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD
    OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC
    SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VED VES VND VUV WST XAF XCD XCG XOF XPF
    YER ZAR ZMW ZWG""".split()  # noqa: SIM905 - a table of codes reads better than 180 quoted ones
)

_DOLLARS = frozenset(
    """USD AUD BBD BMD BND BSD BZD CAD FJD GYD HKD JMD KYD LRD NAD NZD SBD SGD SRD TTD TWD XCD
    ARS CLP COP CUP DOP MXN UYU CVE NIO BRL TOP MOP""".split()  # noqa: SIM905
)
# What each printed sign can stand for.
_SIGNS: dict[str, frozenset[str]] = {
    "$": _DOLLARS,
    "€": frozenset({"EUR"}),
    "£": frozenset({"GBP", "EGP", "FKP", "GIP", "SHP", "LBP", "SYP", "SDG", "SSP"}),
    "¥": frozenset({"JPY", "CNY"}),
    "￥": frozenset({"JPY", "CNY"}),
    "₹": frozenset({"INR"}),
    "₽": frozenset({"RUB"}),
    "₴": frozenset({"UAH"}),
    "₺": frozenset({"TRY"}),
    "₩": frozenset({"KRW", "KPW"}),
    "₪": frozenset({"ILS"}),
    "zł": frozenset({"PLN"}),
    "Kč": frozenset({"CZK"}),
    "RM": frozenset({"MYR"}),
}
# A code or sign at an amount ("EUR 12.50", "1.250,00 €"), or a code alone in
# brackets ("Total (EUR)"). Anything looser takes the words ALL, TOP or TRY for
# a currency, and the "$" OCR reads in "24, $8" for dollars.
_MARK = r"[A-Z]{3}|" + "|".join(re.escape(sign) for sign in _SIGNS)
_MARK_AT_AMOUNT_RE = re.compile(
    rf"(?<![^\W\d_])({_MARK})\s?\d[\d.,' ]{{0,20}}[.,]\d{{2,3}}(?!\d)"
    rf"|[.,]\d{{2,3}}\s?({_MARK})(?![^\W\d_])"
    r"|\(([A-Z]{3})\)"
)


def _values(value: object, path: str = "", kind: str | None = None) -> Iterator[tuple[str, object, str | None]]:
    """(path, value, `pii` mark) of every single value the document was given;
    a schema's own default is not a reading of the page."""
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from _values(item, f"{path}[{index}]", kind)
    elif isinstance(value, BaseModel):
        for name, field in type(value).model_fields.items():
            if name == "field_locations" or name not in value.model_fields_set:
                continue
            extra = field.json_schema_extra
            mark = extra.get("pii") if isinstance(extra, dict) else None
            yield from _values(getattr(value, name, None), f"{path}.{name}" if path else name,
                               mark if isinstance(mark, str) else None)
    else:
        yield path, value, kind


def _identifiers(document: BaseModel) -> Iterator[tuple[str, str]]:
    """(path, value) of every bank or tax identifier in the document."""
    for path, value, kind in _values(document):
        if isinstance(value, str) and kind in _IDENTIFIER_KINDS:
            # A tax number is addressed by its list entry, as in the checksum checks.
            yield path.removesuffix(".value"), value


def check_finite_numbers(document: BaseModel) -> list[ValidationIssue]:
    """NaN and infinity are accepted as JSON numbers and compare as neither
    equal nor different, so a sum holding one proves nothing."""
    return [
        ValidationIssue(field=path, message=f"{value} is not a number a document can state")
        for path, value, _ in _values(document)
        if isinstance(value, float) and not math.isfinite(value)
    ]


def _printed(identifier: str, text: str) -> bool:
    """Whether `text` prints the identifier, spacing and punctuation aside,
    and not merely as part of a longer number."""
    body = r"[\W_]*".join(re.escape(ch) for ch in identifier)
    before = r"(?<!\d)" if identifier[0].isdigit() else ""
    after = r"(?!\d)" if identifier[-1].isdigit() else ""
    return re.search(before + body + after, text) is not None


def check_identifiers_on_page(document: BaseModel, raw_text: str) -> list[ValidationIssue]:
    """Every IBAN, account number and tax number must be printed in the text.

    The whole text is searched, not the cited line: a model often cites the
    label above the number. A country prefix the page leaves out
    ("USt-IdNr. 136695976" for DE136695976) is allowed.
    """
    text = raw_text.casefold()
    issues: list[ValidationIssue] = []
    for path, value in _identifiers(document):
        compact = "".join(ch for ch in value.casefold() if ch.isalnum())
        if not compact:
            continue
        forms = [compact]
        if compact[:2].isalpha() and len(compact) > 2 and compact[2:].isdigit():
            forms.append(compact[2:])
        if not any(_printed(form, text) for form in forms):
            issues.append(ValidationIssue(field=path, message=f"{value!r} is not printed anywhere in the document"))
    return issues


def _allows(raw_text: str, code: str) -> bool:
    """Whether the page prints the code, or a sign that can stand for it."""
    if re.search(rf"(?<![^\W\d_]){code}(?![^\W\d_])", raw_text):
        return True
    return any(code in currencies and sign in raw_text for sign, currencies in _SIGNS.items())


def _marks_at_amounts(raw_text: str) -> list[str]:
    """The currency codes and signs printed at amounts, in page order."""
    marks = (mark for groups in _MARK_AT_AMOUNT_RE.findall(raw_text) for mark in groups)
    return list(dict.fromkeys(mark for mark in marks if mark in ISO_4217 or mark in _SIGNS))


def check_currency(document: BaseModel, raw_text: str | None) -> list[ValidationIssue]:
    """The currency must be a real one, and one the page allows.

    A page that shows no currency leaves a stated one alone (the model may
    know it from the country), but not the schema's default.
    """
    currency = getattr(document, "currency", None)
    if not isinstance(currency, str):
        return []
    code = currency.upper()
    if code not in ISO_4217:
        return [ValidationIssue(field="currency", message=f"{currency!r} is not an ISO 4217 currency code")]
    if not raw_text or _allows(raw_text, code):
        return []
    if "currency" not in document.model_fields_set:
        return [ValidationIssue(
            field="currency", message=f"no currency was extracted, and the page does not show the default {code}",
        )]
    marks = _marks_at_amounts(raw_text)
    if marks:
        return [ValidationIssue(
            field="currency", message=f"{code} is not on the page, whose amounts are in {', '.join(marks[:5])}",
        )]
    return []


__all__ = ["ISO_4217", "check_currency", "check_finite_numbers", "check_identifiers_on_page"]
