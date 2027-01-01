"""Table rows the page prints and the extraction left out.

A missing row normally shows in the totals. A waybill without totals, or an
invoice whose rows were all lost, has no sum to break, so the page's own table
is compared with the rows extracted from it. Only the shape of the lines is
used — the number of cells and which of them hold numbers — no column names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property

from pydantic import BaseModel

from ..catalog.models import BankStatement, Receipt
from ..catalog.registry import LineItems
from ..page_evidence import _values
from ..schemas import ValidationIssue
from .citations import _citations_of
from .numbers import (
    _PERCENT_RE,
    _QUANTITY_RE,
    _amounts_on_line,
    _isclose,
    _percents_on_line,
)
from .text import _normalize, value_at

_CELL_GAP_RE = re.compile(r"\s*\|\s*|\t+|\s{3,}")
_NUMBER_RE = re.compile(r"[^\w]*[\d][\d.,' ]*")
_DECIMALS_RE = re.compile(r"\d[.,]\d{2,4}(?!\d)")
_WORD_RE = re.compile(r"[^\W\d_]{3,}")
_ENDS_WITH_PRICE_RE = re.compile(r"\d[.,]\d{2}\s*(?:€|EUR)?$")
# "e 3.00": the euro sign as a vision model reads it on a till slip.
_EURO_AS_E_RE = re.compile(r"^e\s+(?=\d)")
# The tax rate after the line total: "| 7.80 | 23 |".
_RATE_CELL_RE = re.compile(r"\|\s*\d{1,2}\s*\|?\s*$")
_MIN_CELLS = 3
_MIN_ROWS = 2
# Lines a wrapped description may take between two rows of one table.
_WRAPPED_LINES = 2


def _number(text: str) -> float | None:
    """The number a cell starts with: "40", "40 pcs", "1.250,00 EUR"."""
    text = _EURO_AS_E_RE.sub("", text)
    if not (match := _NUMBER_RE.match(text)):
        return None
    amounts = _amounts_on_line(text)
    if amounts:
        return amounts[0]
    digits = match.group(0).strip(" .,'").replace(" ", "").replace(",", ".")
    try:
        return float(digits)
    except ValueError:
        return None


@dataclass(frozen=True)
class _Line:
    text: str

    @cached_property
    def cells(self) -> list[str]:
        return [cell for cell in _CELL_GAP_RE.split(self.text.strip()) if cell]

    @cached_property
    def numbers(self) -> list[float | None]:
        return [_number(cell) for cell in self.cells]

    @cached_property
    def shape(self) -> tuple[bool, ...]:
        return tuple(n is not None for n in self.numbers)

    @property
    def is_row(self) -> bool:
        """Has a description and a number, in at least three cells."""
        return len(self.cells) >= _MIN_CELLS and any(self.shape) and bool(_WORD_RE.search(self.text))

    @property
    def is_tax_summary(self) -> bool:
        """Net + tax = gross, or a rate of one number that is another."""
        values = [n for n in self.numbers if n]
        sums = any(_isclose(a + b, c) for a in values for b in values for c in values if a != b)
        rates = any(_isclose(a * rate / 100, b) for rate in _percents_on_line(self.text) for a in values for b in values)
        return sums or rates


def _tables(raw_text: str) -> list[list[_Line]]:
    """Runs of lines with one shape, a wrapped description aside."""
    tables: list[list[_Line]] = []
    wrapped = 0
    for text in raw_text.splitlines():
        line = _Line(text)
        if line.is_row:
            if tables and wrapped <= _WRAPPED_LINES and tables[-1][-1].shape == line.shape:
                tables[-1].append(line)
            else:
                tables.append([line])
            wrapped = 0
        elif len(line.cells) == 1 and not re.search(r"\d\s*$|:", text) and not text.startswith("["):
            wrapped += 1
        else:
            wrapped = _WRAPPED_LINES + 1
    return tables


def _column_total(line: _Line, others: list[_Line]) -> bool:
    """Whether some number on the line is the sum of its column."""
    if len(others) < _MIN_ROWS:
        return False
    columns = zip(line.numbers, *(other.numbers for other in others), strict=True)
    return any(total and _isclose(total, sum(n or 0 for n in rest)) for total, *rest in columns)


def _confirmed_by_total(document: BaseModel, items: LineItems, rows: list, raw_text: str, cited: list[str]) -> bool:
    """Whether the extracted rows add up to a total printed outside them."""
    outside = "\n".join(line for line in raw_text.splitlines() if _normalize(line) not in cited)
    printed = [n for line in outside.splitlines() for cell in re.split(r"[|:\s]+", line) if (n := _number(cell)) is not None]
    printed += [n for line in outside.splitlines() for n in _amounts_on_line(line)]
    stated = [v for path, v, _ in _values(document)
              if isinstance(v, (int, float)) and not isinstance(v, bool) and v and "[" not in path and "." not in path]
    for column in dict.fromkeys(items.columns.values()):
        values = [value_at(row, column) for row in rows]
        if not all(isinstance(v, (int, float)) for v in values):
            continue
        total = sum(values)
        if isinstance(document, BankStatement) and _isclose(document.opening_balance + total, document.closing_balance):
            return True
        if any(_isclose(total, s) for s in stated) and any(_isclose(total, n) for n in printed):
            return True
    return False


def _shown(lines: list[_Line]) -> str:
    text = lines[0].text.strip()
    return repr(text if len(text) <= 60 else text[:57] + "...")


def _missing_rows(document: BaseModel, items: LineItems, rows: list, raw_text: str) -> list[_Line]:
    quotes = [_normalize(quote) for path, quote in _citations_of(document).items() if path.startswith(f"{items.path}[")]
    cited = [quote for quote in quotes if quote]
    if not cited or _confirmed_by_total(document, items, rows, raw_text, cited):
        return []

    def extracted(line: _Line) -> bool:
        text = _normalize(line.text)
        return any(text in quote or (quote in text and len(quote) > len(text) / 2) for quote in cited)

    missing: list[_Line] = []
    for table in _tables(raw_text):
        known = [line for line in table if extracted(line)]
        if known:
            missing += [line for line in table if line not in known
                        and not _column_total(line, [other for other in table if other is not line])]
    return missing


def _adds_up(document: BaseModel, amount: float) -> bool:
    totals = [getattr(document, name, None) for name in ("subtotal", "total_amount")]
    return any(total and _isclose(amount, total) for total in totals)


def _goods_table(document: BaseModel, raw_text: str) -> list[_Line]:
    """A table with a column that adds up to the document's subtotal or total.
    Not always the last one: a receipt may print the tax rate after the price."""
    for table in _tables(raw_text):
        if len(table) < _MIN_ROWS or any(line.is_tax_summary for line in table):
            continue
        columns = zip(*(line.numbers for line in table), strict=True)
        if any(None not in column and _adds_up(document, sum(n or 0 for n in column)) for column in columns):
            return table
    return []


def _line_product(text: str) -> float | None:
    """The line total where the line prints quantity x price = total, a tax
    rate after it aside."""
    return _product(text) or _product(_RATE_CELL_RE.sub("", text))


def _product(text: str) -> float | None:
    percent_free = _PERCENT_RE.sub(" ", text)
    quantities = [float(n.replace(",", ".")) for n in _QUANTITY_RE.findall(percent_free)]
    amounts = _amounts_on_line(percent_free)
    if len(amounts) < 2 or len(_DECIMALS_RE.findall(percent_free)) < 2:  # a price and a total, not dates and codes
        return None
    *prices, total = amounts
    return total if total and any(_isclose(q * p, total) for q in quantities for p in prices) else None


def _priced_lines(document: BaseModel, raw_text: str) -> list[_Line]:
    """Lines that print quantity x price = total: several, or one that is the
    whole amount."""
    priced = [(_Line(text), total) for text in raw_text.splitlines() if (total := _line_product(text)) is not None]
    enough = len(priced) >= _MIN_ROWS or (priced and _adds_up(document, priced[0][1]))
    return [line for line, _ in priced] if enough else []


def _wrapped_product(text: str, below: str) -> float | None:
    """The total of a row over two lines; the second one ends with it."""
    if _line_product(below) is not None:
        return None  # a row of its own
    total, last = _line_product(f"{text} | {below}"), _Line(below).numbers[-1:]
    return total if total and last and last[0] and _isclose(last[0], total) else None


def _wrapped_rows(document: BaseModel, raw_text: str) -> list[_Line]:
    """Rows printed over two lines, the line total under the price or the
    price under the description. Two lines can agree by chance, so all rows
    together must make the subtotal or the total."""
    lines = raw_text.splitlines()
    rows: list[_Line] = []
    amount, n = 0.0, 0
    while n < len(lines):
        total, used = _line_product(lines[n]), 1
        if total is None and n + 1 < len(lines):
            total, used = _wrapped_product(lines[n], lines[n + 1]), 2
        if total is not None:
            rows.append(_Line(lines[n]))
            amount += total
        n += used if total is not None else 1
    return rows if rows and _adds_up(document, amount) else []


def _list_price(text: str) -> float | None:
    """The price of a line with a name and one amount, at its end."""
    bare = _PERCENT_RE.sub(" ", text).strip(" |")
    if len(_DECIMALS_RE.findall(bare)) != 1 or not _WORD_RE.search(bare) or not _ENDS_WITH_PRICE_RE.search(bare):
        return None
    amounts = _amounts_on_line(bare)
    return amounts[-1] if amounts else None


def _price_list(document: BaseModel, raw_text: str) -> list[_Line]:
    """Neighbouring lines of a receipt with a name and a price only, which add
    up to the total. So do net and tax, which are not goods."""
    if not isinstance(document, Receipt):
        return []
    tax = document.tax_amount
    summary = [amount for amount in (document.subtotal, tax, document.total_amount - tax) if amount]
    priced = [(n, _Line(text), price) for n, text in enumerate(raw_text.splitlines())
              if (price := _list_price(text)) and not any(_isclose(price, s) for s in summary)]
    for start, (at, _, amount) in enumerate(priced):
        for end, (n, _, price) in enumerate(priced[start + 1:], start + 2):
            if n - at > _WRAPPED_LINES + 1:
                break
            at, amount = n, amount + price
            if _adds_up(document, amount):
                return [line for _, line, _ in priced[start:end]]
    return []


def _rows_on_page(document: BaseModel, raw_text: str) -> list[_Line]:
    return next((rows for find in (_goods_table, _priced_lines, _wrapped_rows, _price_list)
                 if (rows := find(document, raw_text))), [])


def check_lost_rows(document: BaseModel, items: LineItems | None, raw_text: str) -> list[ValidationIssue]:
    """An error when the page's table holds rows the extraction does not."""
    if items is None:
        return []
    rows = value_at(document, items.path) or []
    missing = _missing_rows(document, items, rows, raw_text) if rows else _rows_on_page(document, raw_text)
    if not missing:
        return []
    return [ValidationIssue(
        field=items.path,
        message=f"{len(missing)} row(s) of the page's table were left out, the first is {_shown(missing)}",
    )]
