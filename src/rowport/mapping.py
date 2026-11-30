"""Guess which source column feeds which field, and say how sure the guess is.

Two kinds of evidence are combined: the column's name against the field's key, label and aliases,
and the column's content against the field's type (a column of e-mail addresses is probably the
e-mail field, whatever it is called).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass

import polars as pl

from .engine import S, V, _plan, normalise
from .reader import ROW, RawTable
from .schema import Field, Schema

_SAMPLE_ROWS = 300
_ACCEPT = 0.55


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A proposed source column for a field. ``column`` is ``None`` when nothing fits."""

    field: str
    column: int | None
    confidence: float
    reason: str  # "name" | "content" | "name+content" | "none"

    def to_dict(self) -> dict[str, object]:
        return {"field": self.field, "column": self.column, "confidence": self.confidence, "reason": self.reason}


def suggest_mapping(table: RawTable, schema: Schema) -> list[Suggestion]:
    """One suggestion per field, in schema order. No source column is suggested twice."""
    sample = table.data.head(_SAMPLE_ROWS)
    scored: list[tuple[float, float, float, str, int]] = []
    for f in schema.fields:
        for index, header in enumerate(table.headers):
            name = _name_score(header, f)
            content = _content_score(sample, index, f) if name >= 0.3 or _distinctive(f) else 0.0
            if name >= 0.999:
                total = 1.0
            elif name >= 0.5:
                total = 0.7 * name + 0.3 * content
            elif _distinctive(f) and content >= 0.9:
                total = 0.6
            else:
                total = 0.5 * name
            scored.append((total, name, content, f.key, index))

    taken_fields: dict[str, Suggestion] = {}
    taken_columns: set[int] = set()
    for total, name, content, key, index in sorted(scored, key=lambda s: (-s[0], s[4])):
        if total < _ACCEPT or key in taken_fields or index in taken_columns:
            continue
        reason = "name+content" if name >= 0.5 and content >= 0.5 else "name" if name >= 0.5 else "content"
        taken_fields[key] = Suggestion(key, index, round(total, 3), reason)
        taken_columns.add(index)
    return [taken_fields.get(f.key, Suggestion(f.key, None, 0.0, "none")) for f in schema.fields]


def as_mapping(suggestions: list[Suggestion]) -> dict[str, int | None]:
    return {s.field: s.column for s in suggestions}


def _distinctive(f: Field) -> bool:
    """Types whose values can be recognised without any help from the column name."""
    return f.type in ("email", "url", "choice")


def _name_score(header: str, f: Field) -> float:
    wanted = normalise(header)
    if not wanted:
        return 0.0
    best = 0.0
    for name in (f.key, f.label, *f.aliases):
        if not name:
            continue
        candidate = normalise(name)
        if candidate == wanted:
            return 1.0
        tokens_a, tokens_b = set(wanted.split()), set(candidate.split())
        if tokens_a == tokens_b:
            return 1.0
        overlap = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
        ratio = difflib.SequenceMatcher(None, wanted, candidate).ratio()
        contained = 0.8 if tokens_b <= tokens_a or tokens_a <= tokens_b else 0.0
        best = max(best, overlap, ratio * 0.95, contained)
    return best


def _content_score(sample: pl.DataFrame, index: int, f: Field) -> float:
    """The share of the column's sampled values that are valid for the field's type."""
    column = f"c{index}"
    if column not in sample.columns or f.type == "string":
        return 0.0
    text = sample.get_column(column).cast(pl.String).str.strip_chars()
    text = text.filter(text.is_not_null() & (text != ""))
    if text.is_empty():
        return 0.0
    frame = pl.DataFrame({ROW: range(text.len()), S + f.key: text})
    plan = _plan(frame.get_column(S + f.key), f, [])
    values = frame.select(plan.value.alias(V + f.key)).get_column(V + f.key)
    return int(values.is_not_null().sum()) / values.len()
