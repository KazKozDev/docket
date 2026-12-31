"""Amounts, percentages and quantities as printed on a line."""
from __future__ import annotations

import re

from .. import amounts

_AMOUNT_TOLERANCE = 0.01


# A number that is a rate, not an amount. Not a keyword heuristic — it's the
# difference between "IVA 21% 259,26" meaning a tax of 21 and a tax of 259.26.
# Parentheses are optional: English invoices write "Tax (21%)", Spanish ones
# "IVA 21%", and reading the 21 as money is wrong in both.
_PERCENT_RE = re.compile(r"\d+(?:[.,]\d+)?\s*%")


def _isclose(a: float, b: float, tol: float = _AMOUNT_TOLERANCE) -> bool:
    """Equal to within an absolute tolerance, in currency units.

    Absolute, not relative: EN 16931 totals must agree to the cent, and a
    1 % relative tolerance let a total of 1,100.00 differ from its components
    by 10.00 unnoticed. The epsilon absorbs binary floating-point error.
    """
    return abs(a - b) <= tol + 1e-9


def _amounts_on_line(line: str) -> list[float]:
    """Every money amount readable on one line, ignoring the number inside a
    "(21%)" aside.

    Both the US and European conventions are parsed — see amounts.py. A
    written-out zero counts as readable: knowing the document says "nothing"
    is different from not being able to read it.
    """
    values: list[float] = []
    percent_spans = [m.span() for m in _PERCENT_RE.finditer(line)]
    for offset, value in amounts.amount_readings(line):
        if not any(start <= offset < end for start, end in percent_spans):
            values.append(value)
    return values


_QUANTITY_RE = re.compile(r"(?<![\d.,])-?\d+(?:[.,]\d+)?(?![\d])")


def _percents_on_line(line: str) -> list[float]:
    """Every percentage printed on one line ("19 %", "7,5%")."""
    return [float(m.group(0).rstrip("% ").replace(",", ".")) for m in _PERCENT_RE.finditer(line)]


def _line_explained(quantity: float, unit_price: float, total: float,
                    discounts: list[float], rates: list[float]) -> bool:
    """Whether quantity × unit price accounts for a line total as printed.

    Besides the plain product: a credit line printed negative, a discount
    percentage printed on the row, a gross line total over a net price (the
    document's own tax rates), and a unit price rounded to the cent on the
    page ("2,77" for 2.773 — at most half a cent per unit)."""
    base, target = abs(quantity * unit_price), abs(total)
    if _isclose(base, target) or abs(base - target) <= abs(quantity) * 0.005 + 1e-9:
        return True
    if any(_isclose(base * (1 - d / 100), target) for d in discounts if 0 < d < 100):
        return True
    return any(_isclose(base * (1 + r / 100), target) for r in rates if r > 0)
