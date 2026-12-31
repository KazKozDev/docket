"""Rebuild lines, blocks, columns, tables and reading order from word boxes.

Every backend that reports word geometry (PDF text layer, Tesseract,
PaddleOCR) funnels through `build_page` (assemble.py), so the same page read by two engines
gets the same structure rules. The rules are pure geometry — no keywords, no
vendor templates — and deliberately conservative:

- **Rows**: words whose boxes overlap vertically by at least 40 % of the
  smaller height share a row.
- **Segments**: a horizontal gap wider than `GAP_FACTOR` × the page's median
  word height splits a row. Serialized, that gap becomes ` | `, which keeps
  quantities from sliding into neighbouring columns.
- **Aligned tables**: aligned runs with at least three columns, plus conservative
  two-column numeric tables. A partial physical row is joined to the logical
  cell above, preserving wrapped text with a newline.
- **Ruled tables**: supplied by the backend (e.g. pdfplumber's cell borders);
  they win over aligned detection for the rows they cover.
- **Text columns**: a vertical gutter free of ink across ≥4 consecutive rows,
  with substantial text (median ≥12 characters, ≥20 % of the page width) on
  both sides. The text-heavy requirement is what keeps a label/value block
  ("Invoice no:    123") from being read as two columns of labels and values.
  Within such a region the reading order is column-major.

Known limits are recorded in docs/ARCHITECTURE.md ("Layout analysis").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median

# Segment gap, in multiples of the page's median word height. Ordinary word
# spacing is ~0.3 h; a column gap in an invoice table is several h.
GAP_FACTOR = 1.5
ROW_OVERLAP = 0.4
MIN_TABLE_COLUMNS = 3
MIN_TABLE_ROWS = 2
MIN_TWO_COLUMN_ROWS = 3
MIN_COLUMN_ROWS = 4
MIN_COLUMN_TEXT_CHARS = 12
MIN_COLUMN_WIDTH_SHARE = 0.20
# Rows further apart than this many median line heights break a table run.
TABLE_ROW_GAP = 2.5
BLOCK_LINE_GAP = 1.0


@dataclass
class RawWord:
    """A word as a backend read it, in the page's absolute units."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    confidence: float | None = None
    # Backend's own line identity (e.g. Tesseract block/paragraph/line).
    line_key: object | None = None

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class CellHint:
    row: int
    column: int
    x0: float
    y0: float
    x1: float
    y1: float
    row_span: int = 1
    column_span: int = 1
    text: str | None = None  # None: take the words whose centers fall inside


@dataclass
class TableHint:
    """A table the backend found itself (ruled PDF table, engine structure)."""

    x0: float
    y0: float
    x1: float
    y1: float
    cells: list[CellHint]
    detection: str = "ruled"


def _cluster(values: list[float], tolerance: float) -> list[float]:
    """Representative positions of values that lie within `tolerance` of
    their neighbour (sorted); each cluster is represented by its mean."""
    clusters: list[list[float]] = []
    for v in sorted(values):
        if clusters and v - clusters[-1][-1] <= tolerance:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def cells_from_boxes(
    boxes: list[tuple[float, float, float, float]], tolerance: float
) -> list[CellHint]:
    """Grid positions and spans for table cells known only by their boxes.

    Cell edges closer than `tolerance` are one grid line; a cell spans the
    grid lines between its edges. Rows and columns are numbered densely by
    the cells that start there.
    """
    if not boxes:
        return []
    xs = _cluster([v for b in boxes for v in (b[0], b[2])], tolerance)
    ys = _cluster([v for b in boxes for v in (b[1], b[3])], tolerance)

    def nearest(lines: list[float], v: float) -> int:
        return min(range(len(lines)), key=lambda k: abs(lines[k] - v))

    cells = []
    for x0, y0, x1, y1 in boxes:
        c0, c1 = nearest(xs, x0), nearest(xs, x1)
        r0, r1 = nearest(ys, y0), nearest(ys, y1)
        cells.append(
            CellHint(
                row=r0, column=c0,
                row_span=max(1, r1 - r0), column_span=max(1, c1 - c0),
                x0=x0, y0=y0, x1=x1, y1=y1,
            )
        )
    rows = sorted({c.row for c in cells})
    cols = sorted({c.column for c in cells})
    for cell in cells:
        cell.row, cell.column = rows.index(cell.row), cols.index(cell.column)
    return cells


@dataclass
class _Row:
    words: list[int]  # indices into the page's word list, left to right
    y0: float
    y1: float
    segments: list[list[int]] = field(default_factory=list)

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class _Line:
    words: list[int]
    text: str
    column: int | None = None
    table: int | None = None  # index into the page's table list


def _group_rows(words: list[RawWord]) -> list[_Row]:
    """Rows from vertical overlap, respecting the backend's own line grouping.

    Words sharing a `line_key` stay together: an engine that tracked a
    skewed line knows better than a straight horizontal band does. Line
    units then merge into rows only when their median bands overlap and
    their x-ranges don't, so side-by-side cells join a row while two skewed
    lines that brush against each other never interleave.
    """
    units: dict[object, list[int]] = {}
    for i, w in enumerate(words):
        units.setdefault(w.line_key if w.line_key is not None else ("word", i), []).append(i)

    def band(indices: list[int]) -> tuple[float, float]:
        return median(words[i].y0 for i in indices), median(words[i].y1 for i in indices)

    ordered = sorted(units.values(), key=lambda u: (sum(band(u)) / 2, min(words[i].x0 for i in u)))
    rows: list[_Row] = []
    for unit in ordered:
        y0, y1 = band(unit)
        lo, hi = _extent(unit, words)
        placed = False
        for row in reversed(rows[-3:]):
            overlap = min(row.y1, y1) - max(row.y0, y0)
            if overlap < ROW_OVERLAP * min(row.height or (y1 - y0), (y1 - y0) or row.height):
                continue
            if any(words[i].x0 < hi and lo < words[i].x1 for i in row.words):
                continue
            row.words.extend(unit)
            row.y0, row.y1 = band(row.words)
            placed = True
            break
        if not placed:
            rows.append(_Row(words=list(unit), y0=y0, y1=y1))
    for row in rows:
        row.words.sort(key=lambda i: words[i].x0)
    rows.sort(key=lambda r: (r.y0 + r.y1) / 2)
    return rows


def _segment(row: _Row, words: list[RawWord], gap: float) -> list[list[int]]:
    segments: list[list[int]] = []
    for i in row.words:
        if segments and words[i].x0 - words[segments[-1][-1]].x1 <= gap:
            segments[-1].append(i)
        else:
            segments.append([i])
    return segments


def _extent(indices: list[int], words: list[RawWord]) -> tuple[float, float]:
    return min(words[i].x0 for i in indices), max(words[i].x1 for i in indices)


def _segment_text(indices: list[int], words: list[RawWord]) -> str:
    return " ".join(words[i].text for i in indices)


def _merge_bands(bands: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[list[float]] = []
    for lo, hi in sorted(bands):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


def _aligned_columns(
    rows: list[_Row], words: list[RawWord]
) -> list[tuple[float, float]] | None:
    """Column bands shared by these rows, or None if any row puts two of its
    segments into one band (the rows don't really line up)."""
    bands = _merge_bands(
        [_extent(seg, words) for row in rows for seg in row.segments]
    )
    for row in rows:
        seen: set[int] = set()
        for seg in row.segments:
            lo, hi = _extent(seg, words)
            band = next(k for k, (blo, bhi) in enumerate(bands) if blo <= lo and hi <= bhi)
            if band in seen:
                return None
            seen.add(band)
    return bands


def _find_aligned_tables(
    rows: list[_Row], words: list[RawWord], line_height: float, claimed: set[int]
) -> list[tuple[list[int], list[tuple[float, float]]]]:
    """Runs of row indices that form a table, with their column bands."""
    tables = []
    k = 0
    while k < len(rows):
        if k in claimed or len(rows[k].segments) < 2:
            k += 1
            continue
        run = [k]
        bands = _aligned_columns([rows[k]], words)
        j = k + 1
        while j < len(rows) and j not in claimed:
            if rows[j].y0 - rows[run[-1]].y1 > TABLE_ROW_GAP * line_height:
                break
            if len(rows[j].segments) < len(bands or ()):
                centers = [sum(_extent(seg, words)) / 2 for seg in rows[j].segments]
                if not all(any(lo <= center <= hi for lo, hi in (bands or ())) for center in centers):
                    break
            candidate = _aligned_columns([rows[r] for r in run] + [rows[j]], words)
            if candidate is None or len(candidate) != len(bands or ()):
                break
            run.append(j)
            bands = candidate
            j += 1
        full_rows = sum(1 for r in run if len(rows[r].segments) >= len(bands or ()))
        regular = bands is not None and len(bands) >= MIN_TABLE_COLUMNS and full_rows >= MIN_TABLE_ROWS
        two_column = bands is not None and len(bands) == 2 and _is_two_column_table(run, rows, words)
        if len(run) >= MIN_TABLE_ROWS and bands is not None and (regular or two_column):
            tables.append((run, bands))
            k = j
        else:
            k += 1
    return tables


_NUMBER = re.compile(r"^[\s$€£¥+-]*(?:\d[\d.,' ]*|\d+(?:[.,]\d+)?\s*%)[\sA-Z]{0,4}$")


def _is_two_column_table(run: list[int], rows: list[_Row], words: list[RawWord]) -> bool:
    """Admit common item/amount tables without swallowing form field/value lists."""
    full = [rows[r] for r in run if len(rows[r].segments) == 2]
    if len(full) < MIN_TWO_COLUMN_ROWS:
        return False
    left = [_segment_text(row.segments[0], words).strip() for row in full]
    right = [_segment_text(row.segments[1], words).strip() for row in full]
    if sum(text.endswith((':', '?')) for text in left) >= len(left) * 0.6:
        return False
    return max(
        sum(bool(_NUMBER.fullmatch(text)) for text in left),
        sum(bool(_NUMBER.fullmatch(text)) for text in right),
    ) >= 2


def _logical_aligned_cells(t: dict, rows: list[_Row], words: list[RawWord]) -> list[dict]:
    cached = t.get("logical_cells")
    if cached is not None:
        return cached
    bands = t["bands"]
    logical: list[dict] = []
    logical_row = -1
    for r in t["run"]:
        placed = []
        for seg in rows[r].segments:
            lo, hi = _extent(seg, words)
            column = min(
                range(len(bands)),
                key=lambda k: abs(((lo + hi) / 2) - ((bands[k][0] + bands[k][1]) / 2)),
            )
            placed.append((column, seg))
        is_continuation = logical_row >= 0 and len(placed) < len(bands)
        if not is_continuation:
            logical_row += 1
        for column, seg in placed:
            target = next(
                (cell for cell in reversed(logical) if is_continuation and cell["row"] == logical_row and cell["column"] == column),
                None,
            )
            if target is None:
                logical.append({"row": logical_row, "column": column, "parts": [seg]})
            else:
                target["parts"].append(seg)
    t["logical_cells"] = logical
    return logical


@dataclass
class _Gutter:
    lo: float
    hi: float
    start: int
    end: int  # exclusive


def _free_interval(row: _Row, words: list[RawWord], lo: float, hi: float) -> tuple[float, float] | None:
    """Shrink [lo, hi] to the ink-free part of this row around it."""
    for i in row.words:
        w = words[i]
        if w.x1 <= lo or w.x0 >= hi:
            continue
        # A word inside the band: keep the wider free side of it.
        left, right = (lo, w.x0), (w.x1, hi)
        lo, hi = left if left[1] - left[0] >= right[1] - right[0] else right
        if hi <= lo:
            return None
    return lo, hi


def _find_gutters(
    rows: list[_Row],
    words: list[RawWord],
    page_width: float,
    min_gutter: float,
    skip: set[int],
) -> list[_Gutter]:
    accepted: list[_Gutter] = []
    active: list[_Gutter] = []

    def close(g: _Gutter) -> None:
        span = [r for r in range(g.start, g.end) if r not in skip]
        if len(span) < MIN_COLUMN_ROWS:
            return
        if not (0.1 * page_width < (g.lo + g.hi) / 2 < 0.9 * page_width):
            return
        left_parts, right_parts = [], []
        both = 0
        for r in span:
            left = [i for i in rows[r].words if words[i].x1 <= g.lo]
            right = [i for i in rows[r].words if words[i].x0 >= g.hi]
            if left:
                left_parts.append(left)
            if right:
                right_parts.append(right)
            both += bool(left and right)
        if both < 0.5 * len(span) or not left_parts or not right_parts:
            return
        for parts in (left_parts, right_parts):
            if median(len(_segment_text(p, words)) for p in parts) < MIN_COLUMN_TEXT_CHARS:
                return
            lo = min(words[i].x0 for p in parts for i in p)
            hi = max(words[i].x1 for p in parts for i in p)
            if hi - lo < MIN_COLUMN_WIDTH_SHARE * page_width:
                return
        accepted.append(g)

    for r, row in enumerate(rows):
        if r in skip:
            for g in active:
                g.end = r
                close(g)
            active = []
            continue
        still: list[_Gutter] = []
        for g in active:
            free = _free_interval(row, words, g.lo, g.hi)
            if free and free[1] - free[0] >= min_gutter:
                g.lo, g.hi, g.end = free[0], free[1], r + 1
                still.append(g)
            else:
                close(g)
        # New candidates: this row's internal gaps not already tracked.
        for a, b in zip(row.words, row.words[1:]):
            lo, hi = words[a].x1, words[b].x0
            if hi - lo < min_gutter:
                continue
            if any(g.lo < hi and lo < g.hi for g in still):
                continue
            still.append(_Gutter(lo=lo, hi=hi, start=r, end=r + 1))
        active = still
    for g in active:
        close(g)
    return accepted


__all__ = ["CellHint", "RawWord", "TableHint", "cells_from_boxes"]
