"""Tax and bank identifiers: format and check digits."""
from __future__ import annotations

import re

from .. import checksums
from ..catalog.common import Party
from ..schemas import ValidationIssue

_TAX_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-\.]{4,20}$", re.IGNORECASE)


_BIC_RE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


# Countries whose national tax number is the VAT number without its prefix.
# Elsewhere they differ (a German Steuernummer is not the USt-IdNr), and a
# bare number says nothing about the VAT format.
_TAX_NUMBER_IS_VAT = frozenset({"PT", "BE", "DK", "ES", "IT", "PL"})


_ONE_TAX_NUMBER_FORMAT = frozenset({"PT", "BE", "DK", "ES"})


# The word printed before the number, which models copy along with it.
_TAX_LABEL_RE = re.compile(r"^\s*(?:nif|nipc|contribuinte)\W*", re.IGNORECASE)


def _bare_tax_number_ok(value: str, country: str | None) -> bool | None:
    """A tax number printed without its country prefix ("NIF: 503513709"),
    checked as the VAT number it is with the prefix where the two are one
    number. None when that can't be decided: no such country, or not a bare
    number."""
    bare = re.sub(r"[\s.\-/]", "", _TAX_LABEL_RE.sub("", value))
    if not country or country.upper() not in _TAX_NUMBER_IS_VAT or not bare.isalnum():
        return None
    prefixed = bare.upper() if bare.upper().startswith(country.upper()) else country.upper() + bare
    if not checksums.vat_format_ok(prefixed):
        # Only where one number format serves companies and people alike is
        # another shape wrong; an Italian codice fiscale or a Polish PESEL is
        # a valid tax number that is not a VAT number.
        return False if country.upper() in _ONE_TAX_NUMBER_FORMAT else None
    return checksums.validate_vat(prefixed)


# "1200-636 Lisboa": no other country writes a postal code as four and three
# digits before a town.
_PT_POSTAL_CODE_RE = re.compile(r"(?<![\d-])\d{4}\s?-\s?\d{3}(?![\d-])\s*[^\W\d_]")
_PT_TAX_WORD_RE = re.compile(r"\b(?:nif|nipc|contribuinte|iva)\b", re.IGNORECASE)


# The Portuguese VAT code, cited on till slips that print no address. Angola
# and Mozambique have a CIVA too, but not the euro.
_PT_VAT_CODE_RE = re.compile(r"\bCIVA\b")
_EURO_RE = re.compile(r"€|\bEUR", re.IGNORECASE)


def is_portuguese_page(raw_text: str) -> bool:
    return bool(_PT_POSTAL_CODE_RE.search(raw_text) and _PT_TAX_WORD_RE.search(raw_text)
                or _PT_VAT_CODE_RE.search(raw_text) and _EURO_RE.search(raw_text))


def _tax_country(value: str, country: str | None, raw_text: str | None) -> str | None:
    """The country a bare number is checked for: the stated one, or Portugal
    where the page or the label of the number shows it. Without a country no
    check digit applies, and a misread number passed."""
    number = _TAX_LABEL_RE.sub("", value).strip()
    if country or not raw_text or not re.fullmatch(r"[\d\s.]+", number):
        return country
    if re.search(rf"\bnipc\W*{re.escape(number)}", f"{value}\n{raw_text}", re.IGNORECASE):
        return "PT"  # no other country has a NIPC
    return "PT" if is_portuguese_page(raw_text) else None


def _printed_address(party: Party) -> str:
    """The party's own address and tax label: the page also holds the other's."""
    address = party.address
    if address is None:
        return ""
    if address.country_code not in (None, "PT"):
        return ""
    return f"{address.text or ''}\n{address.postal_code or ''} {address.city or ''}\nNIF"


def _check_party_ids(party: Party | None, prefix: str) -> list[ValidationIssue]:
    """Checksums and formats of every tax identifier a party carries."""
    issues: list[ValidationIssue] = []
    if party is None:
        return issues
    for n, tax in enumerate(party.tax_ids):
        field = f"{prefix}.tax_ids[{n}]"
        value = tax.value
        # The scheme is the extraction model's reading of the label, not
        # something the document asserts: a "Tax ID: GB-771-4402" gets filed
        # as VAT for its GB prefix, though GB VAT numbers have 9 or 12 digits.
        # Only a value with its country's VAT format is held to the VAT
        # checksum; anything else is checked as a plain tax number.
        if tax.scheme == "vat" and checksums.vat_format_ok(value) is not False:
            vat_ok = checksums.validate_vat(value)
            if vat_ok is False:
                issues.append(ValidationIssue(field=field, message=f"{value!r} fails its country's VAT checksum"))
            elif vat_ok is None:
                issues.append(
                    ValidationIssue(
                        field=field,
                        message=(
                            f"{value!r} — format looks plausible but no checksum algorithm is "
                            "implemented for this country, so it isn't verified"
                        ),
                        severity="warning",
                    )
                )
            continue
        registered = tax.scheme in ("company_registration", "other")
        country = tax.country_code if registered else _tax_country(value, tax.country_code, _printed_address(party))
        verdict = _bare_tax_number_ok(value, country)
        if verdict is not None:
            assert country is not None  # a verdict needs a country
            if verdict is False:
                issues.append(ValidationIssue(
                    field=field, message=f"{value!r} fails the {country.upper()} tax number checksum"))
            continue
        tax_ok, scheme = checksums.validate_tax_id(value)
        if tax_ok is False:
            issues.append(
                ValidationIssue(field=field, message=f"{value!r} fails the {scheme} checksum or format")
            )
        elif tax_ok is None and not _TAX_ID_RE.match(value):
            issues.append(
                ValidationIssue(field=field, message=f"{value!r} doesn't look like a tax ID", severity="warning")
            )
    return issues
