"""Dates: plausible, printed on the page, and read in the document's own order."""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta

from ..schemas import ValidationIssue
from .text import _normalize

# Business documents don't come from the 1800s, and a document recording
# something that already happened can't be dated years into the future. A
# garbled "1yo12036" that a model resolves to 2036-01-01 is the failure this
# catches — no other rule notices, because one plausible-looking date is as
# self-consistent as another.
_EARLIEST_PLAUSIBLE = date(1990, 1, 1)


def _years_after(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February, and that year has none
        return day.replace(year=day.year + years, day=28)


def _check_date_range(
    field: str, value: date | None, *, max_years_ahead: int, today: date | None = None
) -> list[ValidationIssue]:
    if value is None:
        return []
    today = today or date.today()
    latest = _years_after(today, max_years_ahead)

    if value < _EARLIEST_PLAUSIBLE:
        return [
            ValidationIssue(
                field=field,
                message=f"{value.isoformat()} is before {_EARLIEST_PLAUSIBLE.isoformat()} — implausible for a business document",
            )
        ]
    if value > latest:
        return [
            ValidationIssue(
                field=field,
                message=f"{value.isoformat()} is more than {max_years_ahead} year(s) in the future",
            )
        ]
    return []


def _numeric_date_readings(first: str, second: str, year: str, order: str | None = None) -> set[date]:
    """Every date a printed d/m/y or m/d/y triple can mean; only one of the
    two when the document's `order` ("dmy" / "mdy") is known."""
    y = int(year)
    if len(year) == 2:
        y += 2000 if y < 70 else 1900
    readings = set()
    orders = {"dmy": [(int(first), int(second))], "mdy": [(int(second), int(first))]}.get(
        order or "", [(int(first), int(second)), (int(second), int(first))]
    )
    for day, month in orders:
        try:
            readings.add(date(y, month, day))
        except ValueError:
            pass
    return readings


_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            "january jan januar janvier enero ene",
            "february feb februar fevrier février febrero",
            "march mar märz maerz marz mars marzo",
            "april apr avril abril",
            "may mai mayo",
            "june jun juni juin junio",
            "july jul juli juillet julio",
            "august aug aout août agosto ago",
            "september sep sept septembre septiembre",
            "october oct oktober okt octobre octubre",
            "november nov novembre noviembre",
            "december dec dezember dez decembre décembre diciembre dic",
        ),
        1,
    )
    for name in names.split()
}


# Anchored at the start of the word: tried from every letter of one, a long run
# of letters takes quadratic time.
_WORD = r"(?<![^\W\d_])([^\W\d_]+)"


_DAY_MONTH_YEAR_RE = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\.?\s+(?:de\s+)?" + _WORD + r"\.?,?\s+(?:de\s+)?(\d{4})(?!\d)")


_MONTH_DAY_YEAR_RE = re.compile(_WORD + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)")


def _named_month_dates(text: str) -> set[date]:
    """Dates written with a month name: "2 June 2026", "June 2, 2026",
    "2. Juni 2026", "2 de junio de 2026", "2 juin 2026"."""
    found = set()
    lowered = text.lower()
    for day, word, year in _DAY_MONTH_YEAR_RE.findall(lowered):
        found.add((int(day), word, int(year)))
    for word, day, year in _MONTH_DAY_YEAR_RE.findall(lowered):
        found.add((int(day), word, int(year)))
    dates = set()
    for day, word, year in found:
        month = _MONTHS.get(word)
        if month is None:
            continue
        try:
            dates.add(date(year, month, day))
        except ValueError:
            pass
    return dates


def _dates_in(text: str, order: str | None) -> set[date] | None:
    """Every date the text prints, under each reading it allows; None when
    it prints nothing shaped like a date."""
    printed = _NUMERIC_DATE_RE.findall(text) + _ISO_DATE_RE.findall(text) + _CJK_DATE_RE.findall(text)
    readings = _named_month_dates(text)
    if not printed and not readings:
        return None
    for first, second, third in printed:
        if len(first) == 4:  # yyyy-mm-dd
            try:
                readings.add(date(int(first), int(second), int(third)))
            except ValueError:
                pass
        else:
            readings |= _numeric_date_readings(first, second, third, order=order)
    return readings


def _loosely_printed(day: date, raw_text: str) -> bool:
    """Whether the page may print the day in a form `_dates_in` does not
    read: "17-Apr-26", "20260417", "2026 04 17" or "17 04-2026" as OCR
    spaces them, or a month name in another language. A month name that is
    known and different is not a match."""
    if day.strftime("%Y%m%d") in raw_text or day.strftime("%d%m%Y") in raw_text:
        return True
    gap, year, month, number = r"[ .\-/]{1,3}", str(day.year), f"0?{day.month}", f"0?{day.day}"
    orders = ((year, month, number), (number, month, year), (month, number, year))
    if any(re.search(rf"(?<!\d){gap.join(order)}(?!\d)", raw_text) for order in orders):
        return True
    pattern = rf"(?<!\d)0?{day.day}[\s.\-/]+([^\W\d_]+)[\s.\-/]+(?:de\s+)?(?:{day.year}|{day.year % 100:02d})(?!\d)"
    words = re.findall(pattern, raw_text.lower())
    return any(_MONTHS.get(word, day.month) == day.month for word in words)


# Payment terms on an invoice; a longer one is some other number on the page.
_LONGEST_TERM_DAYS = 365


def _follows_from_terms(due: date, issued: date, raw_text: str) -> bool:
    """Whether a number of days printed on the page leads from the issue date
    to the due date, counted to the day or to the end of that month."""
    terms = {int(n) for n in re.findall(r"(?<![\d.,])\d{1,3}(?![\d.,]*\d)", raw_text)}
    for days in (n for n in terms if 0 < n <= _LONGEST_TERM_DAYS):
        end = issued + timedelta(days=days)
        if due in (end, end.replace(day=monthrange(end.year, end.month)[1])):
            return True
    return False


def _term_ends(issued: date, terms: str) -> set[date]:
    """The days on which the number of days in the payment terms runs out,
    counted to the day or to the end of that month."""
    days = {int(n) for n in re.findall(r"(?<![\d.,])\d{1,3}(?![\d.,]*[\d%])", terms)}
    ends = {issued + timedelta(days=n) for n in days if 0 < n <= _LONGEST_TERM_DAYS}
    return ends | {end.replace(day=monthrange(end.year, end.month)[1]) for end in ends}


def _check_due_date_left_out(inv, raw_text: str) -> list[ValidationIssue]:
    """No due date, though the page prints the day the payment terms lead to."""
    if inv.due_date is not None or not inv.payment_terms:
        return []
    printed = _dates_in(raw_text, _convention_from_dates(raw_text)) or set()
    found = sorted((printed & _term_ends(inv.issue_date, inv.payment_terms)) - {inv.issue_date})
    return [ValidationIssue(field="due_date", message=(
        f"left out, but the page prints {found[0].isoformat()}, where the payment terms end"))] if found else []


def _check_due_date_on_page(inv, raw_text: str) -> list[ValidationIssue]:
    """A due date must be printed, or follow from the printed payment terms.

    It is optional and in no sum, so an invented one passed every check. One
    citing a line with another date is reported by `_check_cited_dates`.
    """
    due = inv.due_date
    if due is None:
        return []
    order = _convention_from_dates(raw_text)
    location = inv.field_locations.get("due_date")
    if location is not None and _dates_in(location.quote, order) is not None:
        return []
    if due in (_dates_in(raw_text, order) or set()) or _loosely_printed(due, raw_text):
        return []
    if _follows_from_terms(due, inv.issue_date, raw_text):
        return [ValidationIssue(
            field="due_date", severity="warning",
            message=f"{due.isoformat()} is not printed — it was worked out from the payment terms",
        )]
    return [ValidationIssue(
        field="due_date",
        message=f"{due.isoformat()} is not printed in the document and does not follow from its payment terms",
    )]


def _check_cited_dates(document, raw_text: str) -> list[ValidationIssue]:
    """A date must be read from the line it cites.

    The model sometimes invents a date it could not read (2020-01-01,
    2024-01-01 on thermal receipts) and cites any line on the page, the
    merchant name or a TAX INVOICE header. The quote exists, so the location
    check passes; the value was never on it. Only two cases are errors, both
    certain without knowing the language: a cited line with no digit at all,
    and a cited line whose dates all mean something else. A numeric date
    that could be day- or month-first is read the way the document's own
    unambiguous dates are written ("01.06.2026" next to a "30.06.2026" is
    the first of June); a date spelled with a month name has one reading.
    """
    order = _convention_from_dates(raw_text)
    locations = getattr(document, "field_locations", None) or {}
    issues: list[ValidationIssue] = []
    for field in type(document).model_fields:
        value = getattr(document, field, None)
        location = locations.get(field)
        if not isinstance(value, date) or location is None or not (location.quote or "").strip():
            continue
        quote = location.quote
        short = quote if len(quote) <= 60 else quote[:57] + "..."
        if isinstance(value, datetime):  # a datetime is a date too; compare the day
            value = value.date()
        if not re.search(r"\d", quote):
            issues.append(ValidationIssue(
                field=field,
                message=f"{value.isoformat()} cites {short!r}, which holds no date — the value was not read there",
            ))
            continue
        readings = _dates_in(quote, order)
        if readings is not None and value not in readings:
            issues.append(ValidationIssue(
                field=field,
                message=f"{value.isoformat()} cites {short!r}, whose printed date cannot be read as that day",
            ))
    return issues


def _date_renderings(d: date) -> list[str]:
    """The ways a document might print one date. A model returns ISO; the
    page it read almost certainly didn't.
    """
    months = [
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ]
    month, abbr = months[d.month - 1], months[d.month - 1][:3]
    return [
        d.isoformat(),
        f"{d.day:02d} {d.month:02d} {d.year}",
        f"{d.month:02d} {d.day:02d} {d.year}",
        f"{d.day} {month} {d.year}",
        f"{month} {d.day} {d.year}",
        f"{d.day} {abbr} {d.year}",
        f"{abbr} {d.day} {d.year}",
        f"{d.year} {d.month:02d} {d.day:02d}",
    ]


# Numeric dates with one part above 12 can only be read one way. No locale
# is assumed — the document's own unambiguous dates set the convention, and
# every extracted date must be readable under it. "11/02/2019" alone is
# ambiguous, but next to a "26/02/2019" the document has declared day-first.
_NUMERIC_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})(?!\d)")


_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})(?!\d)")


_CJK_DATE_RE = re.compile(r"(?<!\d)(\d{4})\s?[年년]\s?(\d{1,2})\s?[月월]\s?(\d{1,2})\s?[日일]")


# "404,00" / "1.278,00": a decimal comma. "1,800.00" / "12.50": a decimal point.
_DECIMAL_COMMA_RE = re.compile(r"\d,\d{2}(?!\d)")


_DECIMAL_POINT_RE = re.compile(r"\d\.\d{2}(?!\d)")


# A bare dollar sign on an amount. Currency prefixes are excluded one letter
# back: AU$/US$/S$/HK$/C$ countries write day-first, and guessing month-first
# for them would be a misread, not an abstention.
_DOLLAR_RE = re.compile(r"(?<![A-Z])\$\s?\d")


# Currencies of countries that write the day first: ringgit (RM / MYR, often
# only as a column header "Amount (RM)"),
# Singapore dollar (S$ / SGD), pound, euro, rupee. Weaker than a date that
# can only be read one way, so the check it feeds only flags a date the page
# shows written the other way round.
_DAY_FIRST_CURRENCY_RE = re.compile(r"\b(?:RM|MYR|SGD|GBP|EUR|INR)\b|S\$\s?\d|[£€₹]\s?\d|\d\s?[€£]")


def _document_date_convention(raw_text: str) -> str | None:
    """"dmy", "mdy" or None, from the document's own evidence.

    First choice: a numeric date with a part above 12 fixes the order. When
    every date is ambiguous (03/09/2026), a bare dollar sign marks a
    month-first document (US-style invoices can print decimal commas too —
    the donut corpus does). Amounts written only with a decimal comma mark a
    continental-European document, where dates are day-first; month-first
    countries write a decimal point. English documents with a decimal point
    and no currency sign stay undecided (US and UK disagree)."""
    return (
        _convention_from_dates(raw_text)
        or _convention_from_currency(raw_text)
        or _convention_from_amounts(raw_text)
    )


_DOTTED_DATE_RE = re.compile(r"(?<![\d.])\d{1,2}\.(\d{1,2})\.(?:\d{4}|\d{2})(?![\d.])")


def _convention_from_dates(raw_text: str) -> str | None:
    day_first = month_first = False
    for first, second, _ in _NUMERIC_DATE_RE.findall(raw_text):
        if int(second) > 12:
            month_first = True
        elif int(first) > 12:
            day_first = True
    # Dates written with dots (06.12.2018) are day-first wherever they are
    # used; month-first countries write slashes.
    if any(int(month) <= 12 for month in _DOTTED_DATE_RE.findall(raw_text)):
        day_first = True
    if day_first and not month_first:
        return "dmy"
    if month_first and not day_first:
        return "mdy"
    return None


def _convention_from_amounts(raw_text: str) -> str | None:
    if _DECIMAL_COMMA_RE.search(raw_text) and not _DECIMAL_POINT_RE.search(raw_text):
        return "dmy"
    return None


def _convention_from_currency(raw_text: str) -> str | None:
    """The dollar sign outranks the decimal comma when both appear: US-style
    documents that print comma amounts (the donut invoices, and US vendors
    pandering to European eyes) still write month-first dates."""
    if _DOLLAR_RE.search(raw_text):
        return "mdy"
    return "dmy" if _DAY_FIRST_CURRENCY_RE.search(raw_text) else None


def _check_date_convention(
    fields: list[tuple[str, date]], raw_text: str
) -> list[ValidationIssue]:
    """Flag extracted dates that contradict the document's own convention.

    With unambiguous dates (a part above 12) pointing one way, a date with
    no matching rendering under that convention was read the other way —
    the Nov-2/Feb-24 mix-up. With only the weaker decimal-comma cue, a date
    is flagged only when the text shows it written the other way round
    (9 March extracted, "03/09/2026" printed), never merely for being absent.
    """
    from_dates = _convention_from_dates(raw_text)
    convention = (
        from_dates or _convention_from_currency(raw_text) or _convention_from_amounts(raw_text)
    )
    if convention is None:
        return []
    normalized = _normalize(raw_text)

    def renderings(value: date, order: str) -> list[str]:
        short_year = value.year % 100
        first, second = (value.day, value.month) if order == "dmy" else (value.month, value.day)
        return [
            f"{first:02d} {second:02d} {value.year}",
            f"{first} {second:02d} {value.year}",
            f"{first:02d} {second:02d} {short_year:02d}",
        ]

    other = "mdy" if convention == "dmy" else "dmy"
    # A date printed with a month name or year-first has one reading under
    # either convention, so it is found, not contradicted.
    unambiguous = _named_month_dates(raw_text)
    issues: list[ValidationIssue] = []
    for field, value in fields:
        if any(r in normalized for r in renderings(value, convention)):
            continue
        if value in unambiguous or f"{value.year} {value.month:02d} {value.day:02d}" in normalized:
            continue
        if from_dates is None and (
            value.day == value.month or not any(r in normalized for r in renderings(value, other))
        ):
            continue
        issues.append(
            ValidationIssue(
                field=field,
                message=(
                    f"{value.isoformat()} does not appear in the document under "
                    f"its {convention} convention — the date may have been read "
                    f"with a mixed convention; check against the original page"
                ),
            )
        )
    return issues
