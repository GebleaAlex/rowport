"""rowport: take a messy spreadsheet, hand back clean typed rows, and say what was wrong with the rest."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .engine import Note, Result, stage, validate
from .mapping import Suggestion, as_mapping, suggest_mapping
from .messages import describe
from .reader import RawTable, ReadError, read_table
from .schema import Choice, Field, Rule, Schema, SchemaError
from .session import ImportSession

__version__ = "0.1.0"

__all__ = [
    "Choice",
    "Field",
    "ImportSession",
    "Note",
    "RawTable",
    "ReadError",
    "Result",
    "Rule",
    "Schema",
    "SchemaError",
    "Suggestion",
    "as_mapping",
    "check",
    "describe",
    "read_table",
    "stage",
    "suggest_mapping",
    "validate",
]


def check(
    source: str | Path | bytes,
    schema: Schema,
    *,
    mapping: dict[str, int | str | None] | None = None,
    filename: str | None = None,
    sheet: str | int | None = None,
    header_row: int | str | None = "auto",
    **read_options: Any,
) -> Result:
    """Read a file, map its columns and validate it, in one call.

    ``mapping`` overrides the automatic column matching for the fields it names. A value is the
    source column's header text or its 0-based position, or ``None`` to leave the field empty.
    Anything else (``encoding``, ``delimiter``, the ``max_*`` limits) goes to :func:`read_table`.
    """
    table = read_table(source, filename=filename, sheet=sheet, header_row=header_row, **read_options)
    resolved = as_mapping(suggest_mapping(table, schema))
    chosen: dict[str, int | None] = {}
    for key, column in (mapping or {}).items():
        if key not in schema:
            raise SchemaError(f"mapping: there is no field {key!r}")
        if isinstance(column, str):
            if column not in table.headers:
                raise ReadError(f"mapping: the file has no column {column!r}; it has {', '.join(table.headers)}")
            column = table.headers.index(column)
        elif column is not None and not 0 <= column < len(table.headers):
            raise ReadError(f"mapping: the file has no column number {column}; it has {len(table.headers)}")
        if column is not None and column in chosen.values():
            other = next(k for k, c in chosen.items() if c == column)
            raise ReadError(f"mapping: column {table.headers[column]!r} is given to both {other!r} and {key!r}")
        chosen[key] = column
    # a column named explicitly is taken from whichever field the automatic matching had given it to
    taken = {column for column in chosen.values() if column is not None}
    resolved = {key: (None if column in taken else column) for key, column in resolved.items()}
    resolved.update(chosen)
    result = validate(stage(table.data, schema, resolved), schema)
    result.first_row_number = table.first_row_number
    return result
