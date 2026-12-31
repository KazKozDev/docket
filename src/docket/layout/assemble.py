"""Put a page together: tables, columns and lines in reading order, with ids."""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median

from .. import config
from .analysis import (
    BLOCK_LINE_GAP,
    GAP_FACTOR,
    RawWord,
    TableHint,
    _find_aligned_tables,
    _find_gutters,
    _group_rows,
    _Gutter,
    _Line,
    _logical_aligned_cells,
    _Row,
    _segment,
    _segment_text,
)
from .models import (
    BoundingBox,
    Column,
    PageLayout,
    Table,
    TableCell,
    TextBlock,
    TextLine,
    Unit,
    WordToken,
)


def _join_segments(segments: list[list[int]], words: list[RawWord]) -> str:
    return " | ".join(_segment_text(seg, words) for seg in segments)


class _Page:
    """One page while it is being put together: its size, words and rows."""

    def __init__(self, page_number: int, width: float, height: float, words: list[RawWord]):
        self.page_number, self.width, self.height, self.words = page_number, width, height, words
        self.word_height = median(w.height for w in words) or 1.0
        self.gap = GAP_FACTOR * self.word_height
        self.rows = _group_rows(words)
        for row in self.rows:
            row.segments = _segment(row, words, self.gap)
        self.line_height = median(r.height for r in self.rows) or self.word_height

    def box(self, indices: list[int]) -> BoundingBox:
        return BoundingBox.from_absolute(
            min(self.words[i].x0 for i in indices),
            min(self.words[i].y0 for i in indices),
            max(self.words[i].x1 for i in indices),
            max(self.words[i].y1 for i in indices),
            self.width,
            self.height,
        )


@dataclass
class _Tables:
    """The page's tables and what they hold. A found table is a dict with its
    "detection" and either "hint" and "cells" or "run" (rows) and "bands"."""

    found: list[dict] = field(default_factory=list)
    claimed_rows: set[int] = field(default_factory=set)
    of_word: dict[int, int] = field(default_factory=dict)  # word -> index of the ruled table holding it

    def of_row(self) -> dict[int, int]:
        """The aligned table each row belongs to."""
        return {r: index for index, table in enumerate(self.found) for r in table.get("run", ())}


def _hinted_cells(hint: TableHint, inside: set[int], words: list[RawWord]) -> list[tuple]:
    """(cell, its words in reading order, its text) for every cell of the hint."""
    cells = []
    for cell in hint.cells:
        members = sorted(
            (i for i in inside if cell.x0 <= words[i].cx <= cell.x1 and cell.y0 <= words[i].cy <= cell.y1),
            key=lambda i: (words[i].cy, words[i].x0),
        )
        text = cell.text if cell.text is not None else " ".join(words[i].text for i in members)
        cells.append((cell, members, (text or "").strip()))
    return cells


def _find_tables(page: _Page, hints: list[TableHint]) -> _Tables:
    """Ruled and backend tables first: they claim every row whose words sit
    inside. Aligned columns are then looked for in the rows left."""
    words, rows, tables = page.words, page.rows, _Tables()
    for hint in hints:
        inside = {
            i for i, w in enumerate(words) if hint.x0 <= w.cx <= hint.x1 and hint.y0 <= w.cy <= hint.y1
        }
        if not inside:
            continue
        cells = _hinted_cells(hint, inside, words)
        # Words already taken by an earlier hint stay with it.
        inside -= set(tables.of_word)
        tables.of_word.update(dict.fromkeys(inside, len(tables.found)))
        tables.claimed_rows.update(r for r, row in enumerate(rows) if any(i in inside for i in row.words))
        tables.found.append({"hint": hint, "cells": cells, "detection": hint.detection})
    for run, bands in _find_aligned_tables(rows, words, page.line_height, tables.claimed_rows):
        tables.claimed_rows.update(run)
        tables.found.append({"run": run, "bands": bands, "detection": "aligned"})
    return tables


def _column_lines(
    page: _Page, group: list[_Gutter], start: int, end: int, skip: dict[int, int], first_column: int
) -> tuple[list[_Line], list[list[int]]]:
    """The lines of a multi-column region, column by column, and the words of
    each column."""
    words, rows = page.words, page.rows
    edges = [(-float("inf"), group[0].lo)]
    edges += [(a.hi, b.lo) for a, b in pairwise(group)]
    edges += [(group[-1].hi, float("inf"))]
    lines: list[_Line] = []
    columns: list[list[int]] = [[] for _ in edges]
    for c, (lo, hi) in enumerate(edges):
        for r in range(start, end):
            if r in skip:
                continue
            part = [i for i in rows[r].words if lo <= words[i].cx <= hi]
            if not part:
                continue
            segs = [s for s in ([i for i in seg if i in part] for seg in rows[r].segments) if s]
            lines.append(_Line(words=part, text=_join_segments(segs, words), column=first_column + c))
            columns[c].extend(part)
    return lines, columns


def _reading_order(page: _Page, tables: _Tables) -> tuple[list[_Line], list[list[int]]]:
    """The page's lines in reading order, and the words of each column. A
    table's lines come where its first row is."""
    words, rows = page.words, page.rows
    gutters = _find_gutters(rows, words, page.width, page.gap, tables.claimed_rows)
    row_table = tables.of_row()
    lines: list[_Line] = []
    columns: list[list[int]] = []
    emitted: set[int] = set()

    def emit(t_index: int) -> None:
        if t_index not in emitted:
            emitted.add(t_index)
            lines.extend(_table_lines(tables.found[t_index], rows, words, t_index))

    r = 0
    while r < len(rows):
        if r in row_table:
            emit(row_table[r])
            r += 1
            continue
        for t_index in sorted({tables.of_word[i] for i in rows[r].words if i in tables.of_word}):
            emit(t_index)
        region = next((g for g in gutters if g.start <= r < g.end), None)
        if region is None:
            rest = [i for i in rows[r].words if i not in tables.of_word]
            if rest:
                segs = _segment(_Row(words=rest, y0=0, y1=0), words, page.gap)
                lines.append(_Line(words=rest, text=_join_segments(segs, words)))
            r += 1
            continue
        # Gutters of the same rows form one multi-column region.
        group = sorted((g for g in gutters if g.start < region.end and region.start < g.end), key=lambda g: g.lo)
        end = max(g.end for g in group)
        found, members = _column_lines(page, group, min(g.start for g in group), end, row_table, len(columns))
        lines.extend(found)
        columns.extend(members)
        r = end
    return lines, columns


def _line_models(page: _Page, lines: list[_Line], tables: list[Table], word_id: dict[int, str]) -> list[TextLine]:
    return [
        TextLine(
            id=f"p{page.page_number}-l{n}",
            text=line.text,
            bbox=page.box(line.words),
            word_ids=[word_id[i] for i in line.words],
            column=line.column,
            table_id=tables[line.table].id if line.table is not None else None,
        )
        for n, line in enumerate(lines)
    ]


def _contents(page: _Page, hints: list[TableHint]) -> dict[str, list]:
    """Words, lines, blocks, columns and tables of the page, with their ids."""
    words = page.words
    tables = _find_tables(page, hints)
    lines, columns = _reading_order(page, tables)

    order = [i for line in lines for i in line.words]
    placed = set(order)
    order += [i for i in range(len(words)) if i not in placed]
    word_id = {i: f"p{page.page_number}-w{n}" for n, i in enumerate(order)}

    table_models = [
        _table_model(t, index, page.page_number, page.rows, words, word_id, page.width, page.height)
        for index, t in enumerate(tables.found)
    ]
    line_models = _line_models(page, lines, table_models, word_id)
    line_of_word = {i: model.id for model, line in zip(line_models, lines, strict=True) for i in line.words}
    blocks, block_of_line = _blocks(line_models, lines, words, page.page_number, page.height, page.line_height)
    word_models = [
        WordToken(
            id=word_id[i],
            text=words[i].text,
            confidence=words[i].confidence,
            bbox=page.box([i]),
            page=page.page_number,
            block_id=block_of_line[line_of_word[i]] if i in line_of_word else None,
            line_id=line_of_word.get(i),
        )
        for i in order
    ]
    return {
        "words": word_models,
        "lines": line_models,
        "blocks": blocks,
        "columns": [Column(index=c, bbox=page.box(members)) for c, members in enumerate(columns) if members],
        "tables": table_models,
    }


def build_page(
    *,
    page_number: int,
    width: float,
    height: float,
    unit: Unit,
    backend: str,
    words: list[RawWord],
    rotation: int = 0,
    deskew_angle: float = 0.0,
    confidence: float | None = None,
    table_hints: list[TableHint] | None = None,
) -> PageLayout:
    """Turn a backend's words (absolute units) into a normalized PageLayout."""
    from .serialize import serialize_page

    empty = PageLayout(
        page_number=page_number,
        width=width,
        height=height,
        unit=unit,
        rotation=rotation,
        deskew_angle=deskew_angle,
        backend=backend,
        confidence=confidence,
    )
    words = [w for w in words if w.text.strip()]
    if not words:
        return empty
    page = empty.model_copy(update=_contents(_Page(page_number, width, height, words), table_hints or []))
    return page.model_copy(update={"text": serialize_page(page, markers=config.LAYOUT_MARKERS)})


def _table_lines(t: dict, rows: list[_Row], words: list[RawWord], t_index: int) -> list[_Line]:
    if "run" in t:
        by_row: dict[int, list[dict]] = {}
        for cell in _logical_aligned_cells(t, rows, words):
            by_row.setdefault(cell["row"], []).append(cell)
        out = []
        for row_index in sorted(by_row):
            cells = sorted(by_row[row_index], key=lambda cell: cell["column"])
            members = [i for cell in cells for part in cell["parts"] for i in part]
            text = " | ".join(
                "\n".join(_segment_text(part, words) for part in cell["parts"])
                for cell in cells
            )
            out.append(_Line(words=members, text=text, table=t_index))
        return out
    grid_rows: dict[int, list[tuple]] = {}
    for cell, members, text in t["cells"]:
        grid_rows.setdefault(cell.row, []).append((cell.column, members, text))
    out = []
    for row_index in sorted(grid_rows):
        row_cells = sorted(grid_rows[row_index], key=lambda c: c[0])
        members = [i for _, m, _ in row_cells for i in m]
        if not members:
            continue
        out.append(
            _Line(words=members, text=" | ".join(text for _, _, text in row_cells), table=t_index)
        )
    return out


def _table_model(
    t: dict,
    t_index: int,
    page_number: int,
    rows: list[_Row],
    words: list[RawWord],
    word_id: dict[int, str],
    width: float,
    height: float,
) -> Table:
    table_id = f"p{page_number}-t{t_index}"
    cells: list[TableCell] = []
    if "run" in t:
        bands = t["bands"]
        logical = _logical_aligned_cells(t, rows, words)
        for cell in logical:
            members = [i for part in cell["parts"] for i in part]
            cells.append(
                TableCell(
                    text="\n".join(_segment_text(part, words) for part in cell["parts"]),
                    bbox=BoundingBox.from_absolute(
                        min(words[i].x0 for i in members),
                        min(words[i].y0 for i in members),
                        max(words[i].x1 for i in members),
                        max(words[i].y1 for i in members),
                        width,
                        height,
                    ),
                    row=cell["row"],
                    column=cell["column"],
                    word_ids=[word_id[i] for i in members],
                )
            )
        all_words = [i for r in t["run"] for i in rows[r].words]
        bbox = BoundingBox.from_absolute(
            min(words[i].x0 for i in all_words),
            min(words[i].y0 for i in all_words),
            max(words[i].x1 for i in all_words),
            max(words[i].y1 for i in all_words),
            width,
            height,
        )
        return Table(
            id=table_id,
            bbox=bbox,
            rows=max((cell.row for cell in cells), default=0) + 1,
            columns=len(bands),
            cells=cells,
            detection="aligned",
        )
    hint: TableHint = t["hint"]
    for cell, members, text in t["cells"]:
        cells.append(
            TableCell(
                text=text,
                bbox=BoundingBox.from_absolute(cell.x0, cell.y0, cell.x1, cell.y1, width, height),
                row=cell.row,
                column=cell.column,
                row_span=cell.row_span,
                column_span=cell.column_span,
                word_ids=[word_id[i] for i in members],
            )
        )
    return Table(
        id=table_id,
        bbox=BoundingBox.from_absolute(hint.x0, hint.y0, hint.x1, hint.y1, width, height),
        rows=max((c.row + c.row_span for c, _, _ in t["cells"]), default=1),
        columns=max((c.column + c.column_span for c, _, _ in t["cells"]), default=1),
        cells=cells,
        detection="backend" if t["detection"] == "backend" else "ruled",
    )


def _blocks(
    line_models: list[TextLine],
    lines: list[_Line],
    words: list[RawWord],
    page_number: int,
    page_height: float,
    line_height: float,
) -> tuple[list[TextBlock], dict[str, str]]:
    """Consecutive lines in the same column/table with no paragraph gap."""
    groups: list[list[int]] = []
    for n, line in enumerate(lines):
        if groups:
            prev = lines[groups[-1][-1]]
            prev_bottom = max(words[i].y1 for i in prev.words)
            top = min(words[i].y0 for i in line.words)
            same_region = prev.column == line.column and prev.table == line.table
            if same_region and (
                line.table is not None or top - prev_bottom <= BLOCK_LINE_GAP * line_height
            ):
                groups[-1].append(n)
                continue
        groups.append([n])
    blocks, block_of_line = [], {}
    for b, members in enumerate(groups):
        block_id = f"p{page_number}-b{b}"
        for n in members:
            block_of_line[line_models[n].id] = block_id
        blocks.append(
            TextBlock(
                id=block_id,
                bbox=BoundingBox.union(line_models[n].bbox for n in members),
                line_ids=[line_models[n].id for n in members],
                column=lines[members[0]].column,
            )
        )
    return blocks, block_of_line


def text_only_page(
    *, page_number: int, text: str, backend: str, width: float = 1.0, height: float = 1.0,
    unit: Unit = "px", confidence: float | None = None,
) -> PageLayout:
    """A page from a backend that returns text without geometry (the VLM,
    plain-text files). No words, lines or tables — `text` is all there is."""
    return PageLayout(
        page_number=page_number,
        width=width,
        height=height,
        unit=unit,
        backend=backend,
        confidence=confidence,
        text=text,
    )


__all__ = ["build_page", "text_only_page"]
