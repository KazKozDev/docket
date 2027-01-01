"""A receipt compared with what its own page prints elsewhere.

A till slip repeats itself: a table of VAT rates beside the total, the company
name again in the footer. These checks use the repetition, and the format
Portuguese law gives a document number.
"""
from __future__ import annotations

import re
import unicodedata

from ..catalog.models import Receipt
from ..schemas import ValidationIssue
from .numbers import _amounts_on_line, _isclose
from .tax_ids import is_portuguese_page
from .text import _alnum, _normalize

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
# Each rate's tax is rounded to the cent on its own.
_TAX_TOLERANCE = 0.02
# "FT 101/13": a type, a series, one slash and a number. InvoiceNo in the
# Portuguese tax authority's SAF-T schema is `[^ ]+ [^/^ ]+/[0-9]+`.
_DOCUMENT_TYPE_RE = re.compile(r"[A-Z]{2,3} \S+")
# An invoice's own types: FT, FS, FR, and a shop's variant such as FTR.
_INVOICE_NUMBER_RE = re.compile(r"(?<![\w/])F[TSR][A-Z]? [\w.-]+/\d+(?![\w/])")
# The name part of "www.shop.pt" or "info@shop.pt".
_SITE_RE = re.compile(r"(?:www\.|@|//)([a-z0-9-]+)\.[a-z]{2,}", re.IGNORECASE)
_MIN_SITE_NAME = 6


def _rate_line(line: str) -> tuple[float, float] | None:
    """(tax, gross) where the line prints a rate, net, tax and gross that
    agree with each other, in any order of net and tax."""
    amounts = [a for a in _amounts_on_line(line) if a > 0]
    rates = [float(n.replace(",", ".")) for n in _NUMBER_RE.findall(line)]
    for gross in amounts:
        for net in amounts:
            tax = round(gross - net, 2)
            if 0 < tax < net and any(_isclose(tax, a, tol=0) for a in amounts) \
                    and any(0 < r < 100 and _isclose(net * r / 100, tax) for r in rates):
                return tax, gross
    return None


def check_tax_table(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    """The tax is the sum over the rates, where the table covers the total."""
    rows = [row for line in raw_text.splitlines() if (row := _rate_line(line))]
    tax = round(sum(tax for tax, _ in rows), 2)
    if not rows or not _isclose(sum(gross for _, gross in rows), receipt.total_amount) \
            or _isclose(tax, receipt.tax_amount, tol=_TAX_TOLERANCE):
        return []
    return [ValidationIssue(field="tax_amount", message=(
        f"the receipt's table of tax rates adds up to {tax:.2f}, tax_amount says {receipt.tax_amount:.2f}"))]


def check_document_number(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    number = (receipt.receipt_number or "").strip()
    if number.count("/") < 2 or not _DOCUMENT_TYPE_RE.fullmatch(number) or not is_portuguese_page(raw_text):
        return []
    return [ValidationIssue(field="receipt_number", message=(
        f"{number!r} has {number.count('/')} slashes, a Portuguese document number has one"))]


def check_invoice_number(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    """A number without a document type, though the slip prints one that has
    the type of an invoice: an order or a customer number was taken."""
    number = (receipt.receipt_number or "").strip()
    if not number or _DOCUMENT_TYPE_RE.match(number) or not is_portuguese_page(raw_text):
        return []
    printed = [m[0] for m in _INVOICE_NUMBER_RE.finditer(raw_text) if _alnum(number) not in _alnum(m[0])]
    return [ValidationIssue(field="receipt_number", message=(
        f"{number!r} has no document type, and the receipt also prints {printed[0]!r}"))] if printed else []


def _letters(text: str) -> str:
    """Letters and digits without accents, as a web address has them."""
    return _alnum("".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)))


def check_name_on_site(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    """A name one character away from the shop's own web address is misread."""
    name = _letters(receipt.merchant_name)
    if len(name) < _MIN_SITE_NAME:
        return []
    for site in map(_letters, _SITE_RE.findall(raw_text)):
        windows = [site[n:n + len(name)] for n in range(len(site) - len(name) + 1)]
        if name not in site and any(sum(a != b for a, b in zip(name, w, strict=True)) == 1 for w in windows):
            return [ValidationIssue(field="merchant_name", message=(
                f"{receipt.merchant_name!r} differs in one letter from the web address on the receipt, {site!r}"))]
    return []


def check_cut_name(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    """A name that stops inside a word the page prints whole elsewhere. One
    word alone is no sign: "Galp" is a name beside "GALPGESTE"."""
    name = _normalize(receipt.merchant_name)
    if len(name.split()) < 2:
        return []
    whole = re.search(rf"(?<!\w){re.escape(name)}[^\W\d_]+", _normalize(raw_text))
    if whole is None:
        return []
    return [ValidationIssue(field="merchant_name", message=(
        f"{receipt.merchant_name!r} looks cut short, the page also prints {whole.group(0)!r}"))]


def check_receipt_page(receipt: Receipt, raw_text: str) -> list[ValidationIssue]:
    checks = (check_tax_table, check_document_number, check_invoice_number, check_cut_name, check_name_on_site)
    return [issue for check in checks for issue in check(receipt, raw_text)]
