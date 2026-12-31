"""Join what a model read in each chunk of a long document into one answer.

Lists are joined here, in page order, with their citations renumbered: asked to
copy forty rows into one object, a model drops some of them. Single values are
taken from the chunk that cites them. Only where two chunks cite different
values is there something to decide, and that is left to the caller.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_EMPTY: tuple[Any, ...] = (None, "", [], {})


@dataclass(frozen=True)
class Joined:
    """The joined values and citations, and the fields the chunks disagree on."""

    values: dict[str, Any]
    lists: dict[str, list]
    citations: dict[str, Any]
    conflicts: list[str] = field(default_factory=list)

    @property
    def document(self) -> dict[str, Any]:
        return {**self.values, **self.lists, "field_locations": self.citations}

    def complete(self, merged: dict[str, Any], candidates: list[dict]) -> dict[str, Any]:
        """A model's answer for the single values, with the joined lists, the
        values a chunk cited and the citations of the rest put back."""
        cited = {_root(path) for path in self.citations}
        values = {name: value for name, value in merged.items() if name not in self.lists and name != "field_locations"}
        values |= {name: value for name, value in self.values.items() if name in cited}
        citations = {path: cite for path, cite in _citations(merged).items() if _root(path) not in self.lists}
        for candidate in reversed(candidates):
            kept = {name for name, value in values.items() if candidate.get(name) == value}
            citations |= {path: cite for path, cite in _citations(candidate).items() if _root(path) in kept}
        return {**values, **self.lists, "field_locations": {**citations, **self.citations}}


def _root(path: str) -> str:
    return re.split(r"[.\[]", path, maxsplit=1)[0]


def _citations(candidate: dict) -> dict[str, Any]:
    found = candidate.get("field_locations")
    return found if isinstance(found, dict) else {}


def list_fields(schema: dict) -> list[str]:
    return [name for name, prop in schema.get("properties", {}).items() if prop.get("type") == "array"]


def _holds_numbers(schema: dict, name: str) -> bool:
    """Whether a list is a table of amounts: two equal rows are two rows. Two
    equal references are the same reference printed on both pages."""
    item = schema["properties"][name].get("items", {})
    if "$ref" in item:
        item = schema.get("$defs", {}).get(item["$ref"].rsplit("/", 1)[-1], {})
    return any(prop.get("type") in ("number", "integer") for prop in item.get("properties", {}).values())


def _join_list(name: str, candidates: list[dict], keep_equal: bool) -> tuple[list, dict[str, Any]]:
    joined: list = []
    citations: dict[str, Any] = {}
    for candidate in candidates:
        entries = candidate.get(name)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if not keep_equal and entry in joined:
                continue
            old, new = f"{name}[{index}]", f"{name}[{len(joined)}]"
            citations |= {new + path[len(old):]: cite for path, cite in _citations(candidate).items()
                          if path == old or path.startswith((f"{old}.", f"{old}["))}
            joined = [*joined, entry]
    return joined, citations


def _fill(value: Any, other: Any) -> Any:
    """Two readings of one value as one, each filling what the other lacks.
    Raises ValueError where they differ."""
    if other in _EMPTY or value == other:
        return value
    if value in _EMPTY:
        return other
    if isinstance(value, dict) and isinstance(other, dict):
        return {key: _fill(value.get(key), other.get(key)) for key in {**value, **other}}
    if isinstance(value, list) and isinstance(other, list):
        return [*value, *(entry for entry in other if entry not in value)]
    raise ValueError("the chunks state different values")


def _join_value(name: str, candidates: list[dict]) -> tuple[Any, dict[str, Any]]:
    """One field's value and citations. An uncited value counts only where no
    chunk cites one: it is a guess, or the schema's default."""
    readings = [(candidate[name], {p: c for p, c in _citations(candidate).items() if _root(p) == name})
                for candidate in candidates if candidate.get(name) not in _EMPTY]
    readings = [r for r in readings if r[1]] or readings
    value: Any = None
    citations: dict[str, Any] = {}
    for reading, cites in readings:
        value = _fill(value, reading)
        citations = {**cites, **citations}
    return value, citations


def join(candidates: list[dict], schema: dict) -> Joined:
    values: dict[str, Any] = {}
    lists: dict[str, list] = {}
    citations: dict[str, Any] = {}
    conflicts: list[str] = []
    listed = list_fields(schema)
    for name in schema.get("properties", {}):
        if name == "field_locations":
            continue
        if name in listed:
            lists[name], cites = _join_list(name, candidates, _holds_numbers(schema, name))
        else:
            try:
                value, cites = _join_value(name, candidates)
            except ValueError:
                conflicts.append(name)
                continue
            if value is None:
                continue
            values[name] = value
        citations |= cites
    return Joined(values, lists, citations, conflicts)


def without_lists(candidate: dict, schema: dict) -> dict:
    """A chunk's answer as the model needs it to settle the single values."""
    listed = set(list_fields(schema))
    kept = {name: value for name, value in candidate.items() if name not in listed and name != "field_locations"}
    return {**kept, "field_locations": {p: c for p, c in _citations(candidate).items() if _root(p) not in listed}}


def schema_without_lists(schema: dict) -> dict:
    listed = set(list_fields(schema))
    return {
        **schema,
        "properties": {name: prop for name, prop in schema.get("properties", {}).items() if name not in listed},
        "required": [name for name in schema.get("required", []) if name not in listed],
    }


__all__ = ["Joined", "join", "list_fields", "schema_without_lists", "without_lists"]
