"""Turn staged text into typed values, and say exactly which cells could not be turned.

Everything here runs column by column inside Polars, so a million rows cost about the same as a
few thousand. The only per-value Python work is on a bounded number of *distinct* values.

Conventions that differ between files (is ``1,234`` a thousand or a fraction? is ``03/04`` in March
or April?) are read from the column as a whole, never per cell, and reported as notes so the user
can see what was assumed. The evidence is every distinct value of the column, in file order, so
the same file always gives the same answer.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import polars as pl

from .reader import ROW
from .schema import Field, Rule, Schema

S = "__s_"  # the staged text of a field, trimmed, empty as null
V = "__v_"  # its typed value, null where the text is empty or invalid
E = "__e_"  # its error code, null where the cell is fine
D = "__d_"  # a detail for the error (a suggestion, the row of the first duplicate)

_EVIDENCE = 200_000  # distinct values of a column looked at to learn its conventions
_SUGGESTION_BUDGET = 200_000  # string comparisons spent on "did you mean" per choice column
_LONGEST_NUMBER = 400  # characters; nothing people import as a number is longer
_LARGEST_EXPONENT = 40  # 1e40 is a number; 1e999999999 is an attempt to fill the memory
# spaces people use to group digits: space, no-break, narrow no-break, thin; and apostrophes
_SPACES = "[\\s\\u00a0\\u202f\\u2009'\\u2019]"
_INVISIBLE = "[\\u200b\\u200c\\u200d\\u2060\\ufeff]"  # zero-width characters that ride along in pasted text
_MINUS = "\\u2212"  # the typographic minus sign
_CURRENCY = r"(?i)[€$£¥]|^(?:RON|LEI|EUR|USD|GBP|CHF)|(?:RON|LEI|EUR|USD|GBP|CHF)$"
# [0-9], not \d: in Polars' regex engine \d also matches digits of other scripts
_NUMBER = r"^-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]{1,3})?$"
_PLAIN_DECIMAL = r"^-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)$"
_INTEGER = r"^-?[0-9]+(?:\.0*)?$"
_ZERO = r"^-?[0.]*(?:[eE][-+]?[0-9]+)?$"
_GROUP = "\x1f"  # stands in for whatever groups the digits, while the grouping is checked
# digits in groups: 1,234,567 or 12,34,567, never 1,2,3 or 12,5 (which is a decimal in the other convention)
_GROUPED = (
    rf"^-?(?:[0-9]*|[0-9]{{1,3}}(?:{_GROUP}[0-9]{{2,3}})*{_GROUP}[0-9]{{3}})"
    r"(?:\.[0-9]*)?(?:[eE][-+]?[0-9]{1,3})?$"
)
# one mark, one to three digits before it and exactly three after: a thousand, or a fraction?
_LONE = r"^[-+(]*(?:[€$£¥]|[A-Za-z]{3})?[-+(]*[1-9][0-9]{0,2}%s[0-9]{3}[^0-9]*$"
_SERIAL = r"^[0-9]{5}(?:\.[0-9]+)?$"
# a time of day followed by Z or a UTC offset; the time is required so 31-12-2024 is not mistaken for one
_OFFSET = r"^(.*[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?)\s?(Z|[+-][0-9]{2}:?[0-9]{2})$"
_DECIMAL = pl.Decimal(38, 18)  # what exact comparisons are made in
_EMAIL = (
    r"^[\p{L}\p{N}_%+\-'][\p{L}\p{N}._%+\-']*@"
    r"(?:[\p{L}\p{N}](?:[\p{L}\p{N}\-]*[\p{L}\p{N}])?\.)+\p{L}{2,}$"
)
_URL = r"^(?i)https?://[^\s/$.?#][^\s]*$"
_TRUE = ("true", "t", "yes", "y", "1", "x", "da", "oui", "si", "sí", "ja", "on", "adevărat", "adevarat")
_FALSE = ("false", "f", "no", "n", "0", "nu", "non", "nein", "off", "fals")

_ISO_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S%.f",
    "%Y-%m-%d %H:%M:%S%.f",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
)
_DAY_FIRST = (
    "%d/%m/%y",
    "%d.%m.%y",
    "%d-%m-%y",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
)
_MONTH_FIRST = (
    "%m/%d/%y",
    "%m-%d-%y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%Y %I:%M %p",
    "%m-%d-%Y %H:%M",
    "%m/%d/%Y",
    "%m-%d-%Y",
)
_NAMED_MONTH = ("%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y")


@dataclass(slots=True)
class Note:
    """Something rowport assumed about a whole column, worth showing before the import is trusted."""

    field: str
    # "decimal_separator" | "ambiguous_numbers" | "date_order" | "ambiguous_dates" | "serial_dates" | "utc"
    code: str
    assumed: str

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "code": self.code, "assumed": self.assumed}


@dataclass(slots=True)
class Result:
    """The outcome of validating staged data against a schema.

    ``clean`` has ``__row__`` and one typed column per field; a cell with an issue is null there.
    ``issues`` has one row per failed cell: ``row``, ``field``, ``code``, ``value`` (the text as it
    was), ``detail``.

    Types in ``clean``: ``integer`` is Int64, ``number`` Float64, ``boolean`` Boolean, ``date`` Date,
    ``datetime`` Datetime, everything else String. A ``decimal`` is String on purpose: its exact
    digits, which :meth:`rows` turns into ``decimal.Decimal``.
    """

    schema: Schema
    clean: pl.DataFrame
    issues: pl.DataFrame
    notes: list[Note] = field(default_factory=list)
    first_row_number: int = 2  # the file line of row 0, for messages

    @property
    def row_count(self) -> int:
        return self.clean.height

    @property
    def invalid_row_count(self) -> int:
        return self.issues.get_column("row").n_unique() if self.issues.height else 0

    @property
    def valid_row_count(self) -> int:
        return self.row_count - self.invalid_row_count

    @property
    def is_valid(self) -> bool:
        return self.issues.height == 0

    def valid(self) -> pl.DataFrame:
        """The rows with no issue at all, typed, without the bookkeeping column."""
        frame = self.clean
        if self.issues.height:
            bad = self.issues.select(pl.col("row").unique().alias(ROW))
            frame = frame.join(bad, on=ROW, how="anti")
        return frame.sort(ROW).drop(ROW)

    def invalid_rows(self) -> pl.Series:
        return self.issues.get_column("row").unique().sort()

    def rows(self, *, decimals: str = "decimal") -> Iterator[dict[str, Any]]:
        """The valid rows as dicts. ``decimals="string"`` keeps decimal fields as exact text."""
        frame = self.valid()
        decimal_keys = [f.key for f in self.schema.fields if f.type == "decimal"] if decimals == "decimal" else []
        for chunk in frame.iter_slices(50_000):
            for row in chunk.iter_rows(named=True):
                for key in decimal_keys:
                    if row[key] is not None:
                        row[key] = Decimal(row[key])
                yield row

    def summary(self) -> list[dict[str, Any]]:
        """Issue counts per field and code, most frequent first."""
        if not self.issues.height:
            return []
        grouped = self.issues.group_by("field", "code").agg(pl.len().alias("count"))
        return grouped.sort("count", "field", "code", descending=[True, False, False]).to_dicts()

    def write(self, path: str | Path, *, format: str | None = None) -> None:
        """Write the valid rows as ``csv``, ``jsonl`` or ``parquet`` (taken from the suffix by default)."""
        target = Path(path)
        kind = format or target.suffix.lstrip(".").lower()
        if kind not in ("csv", "jsonl", "ndjson", "parquet"):
            raise ValueError(f"cannot write {kind!r}; use csv, jsonl or parquet")
        frame = self.valid()
        if kind == "csv":
            iso_timestamps(frame).write_csv(target)
        elif kind == "parquet":
            frame.write_parquet(target)
        else:
            iso_timestamps(frame).write_ndjson(target)


def iso_timestamps(frame: pl.DataFrame) -> pl.DataFrame:
    """Timestamps as ISO 8601 text, ``2024-05-01T08:00:00``, for formats without a timestamp type.

    Left to Polars, JSON Lines says ``2024-05-01 08:00:00`` and CSV ``2024-05-01T08:00:00.000000``;
    whoever receives the rows should not have to care which file they asked for.
    """
    stamps = [name for name, dtype in frame.schema.items() if isinstance(dtype, pl.Datetime)]
    return frame.with_columns(pl.col(stamps).dt.strftime("%Y-%m-%dT%H:%M:%S%.f")) if stamps else frame


def stage(data: pl.DataFrame, schema: Schema, mapping: dict[str, int | None]) -> pl.DataFrame:
    """Rename source columns to field keys. Fields with no source column become empty columns."""
    columns: list[pl.Expr] = [pl.col(ROW)]
    available = set(data.columns)
    for f in schema.fields:
        source = mapping.get(f.key)
        name = f"c{source}" if source is not None else None
        if name is not None and name in available:
            columns.append(pl.col(name).cast(pl.String).alias(f.key))
        else:
            columns.append(pl.lit(None, dtype=pl.String).alias(f.key))
    return data.select(columns)


def validate(staged: pl.DataFrame, schema: Schema) -> Result:
    """Validate staged text (one string column per field, plus ``__row__``) against ``schema``."""
    keys = schema.keys
    tidied = [_tidy(pl.col(f.key).cast(pl.String), f).alias(S + f.key) for f in schema.fields]
    frame = staged.lazy().select(pl.col(ROW), *tidied).collect()
    notes: list[Note] = []
    values: list[pl.Expr] = []
    plans: dict[str, _Plan] = {}
    for f in schema.fields:
        plan = _plan(frame.get_column(S + f.key), f, notes)
        plans[f.key] = plan
        values.append(plan.value.alias(V + f.key))
    frame = _add(frame, values)

    errors: list[pl.Expr] = []
    details: list[pl.Expr] = []
    for f in schema.fields:
        error, detail = _cell_errors(f, plans[f.key])
        errors.append(error.alias(E + f.key))
        details.append(detail.alias(D + f.key))
    frame = _add(_add(frame, errors), details)
    frame = _drop_failed_values(frame, keys)
    for f in schema.fields:
        if f.unique:
            frame = _mark_duplicates(frame, [f.key], f.key, schema)
    for rule in schema.rules:
        frame = _apply_rule(frame, rule, schema)
    frame = _drop_failed_values(frame, keys)

    clean = frame.select(pl.col(ROW), *[pl.col(V + k).alias(k) for k in keys])
    parts = [
        frame.filter(pl.col(E + k).is_not_null()).select(
            pl.col(ROW).alias("row"),
            pl.lit(k).alias("field"),
            pl.col(E + k).alias("code"),
            pl.col(S + k).alias("value"),
            pl.col(D + k).cast(pl.String).alias("detail"),
        )
        for k in keys
    ]
    issues = pl.concat(parts).sort("row", "field") if parts else _no_issues()
    return Result(schema=schema, clean=clean, issues=issues, notes=notes)


def parse_one(f: Field, text: str) -> Any:
    """What a single piece of text means for field ``f``, or ``None`` when it is not valid for it."""
    frame = pl.DataFrame({ROW: [0], f.key: [text]}, schema={ROW: pl.UInt32, f.key: pl.String})
    frame = frame.select(pl.col(ROW), _tidy(pl.col(f.key), f).alias(S + f.key))
    plan = _plan(frame.get_column(S + f.key), f, [])
    return frame.select(plan.value.alias("value")).item()


def _add(frame: pl.DataFrame, columns: list[pl.Expr]) -> pl.DataFrame:
    """``with_columns``, with every shared piece of an expression computed once.

    A reading uses the same cleaned text many times over. Evaluated directly, Polars cleans it
    again at each use, which made a column of numbers ten times slower; its query planner
    notices the repetition.
    """
    return frame.lazy().with_columns(columns).collect()


def _no_issues() -> pl.DataFrame:
    return pl.DataFrame(
        schema={"row": pl.UInt32, "field": pl.String, "code": pl.String, "value": pl.String, "detail": pl.String}
    )


def _drop_failed_values(frame: pl.DataFrame, keys: list[str]) -> pl.DataFrame:
    """A cell with an issue has no value: nothing downstream may use what could not be trusted."""
    return frame.with_columns(
        [pl.when(pl.col(E + k).is_null()).then(pl.col(V + k)).otherwise(None).alias(V + k) for k in keys]
    )


# -- per field ---------------------------------------------------------------------------------


@dataclass(slots=True)
class _Plan:
    value: pl.Expr  # typed value from the staged text, null when it cannot be read
    invalid_code: str  # the code for "has text but no value"
    detail: pl.Expr | None = None  # per-cell detail for invalid cells
    checks: list[tuple[pl.Expr, str]] = field(default_factory=list)  # (failed, code), in order


def _tidy(text: pl.Expr, f: Field) -> pl.Expr:
    """Trim, drop invisible characters, and undo the apostrophe that guards a cell against formulas.

    rowport's own "rows with issues" file writes ``'=SUM(A1)`` so a spreadsheet shows the text
    instead of running it. Reading that file back must give the original text.
    """
    trimmed = text.str.replace_all(_INVISIBLE, "").str.strip_chars().str.replace(r"^'([=+\-@])", "$1")
    filled = pl.when(trimmed == "").then(None).otherwise(trimmed)
    return filled.fill_null(f.default) if f.default else filled


def _distinct(column: pl.Series) -> pl.Series:
    """The values a column's conventions are read from: all its distinct ones, in file order."""
    return column.drop_nulls().unique(maintain_order=True).head(_EVIDENCE)


def _plan(column: pl.Series, f: Field, notes: list[Note]) -> _Plan:
    text = pl.col(S + f.key)
    value = pl.col(V + f.key)
    if f.type == "string":
        cased = text.str.to_uppercase() if f.case == "upper" else text.str.to_lowercase() if f.case == "lower" else text
        plan = _Plan(cased, "invalid")
        if f.min_length is not None:
            plan.checks.append((value.str.len_chars() < f.min_length, "too_short"))
        if f.max_length is not None:
            plan.checks.append((value.str.len_chars() > f.max_length, "too_long"))
    elif f.type in ("integer", "number", "decimal"):
        plan = _plan_number(column, f, notes)
    elif f.type in ("date", "datetime"):
        plan = _plan_date(column, f, notes)
    elif f.type == "boolean":
        lowered = text.str.to_lowercase()
        plan = _Plan(
            pl.when(lowered.is_in(_TRUE)).then(True).when(lowered.is_in(_FALSE)).then(False).otherwise(None),
            "not_a_boolean",
        )
    elif f.type == "email":
        lowered = text.str.to_lowercase()
        shaped = lowered.str.contains(_EMAIL) & ~lowered.str.contains(r"\.\.|\.@")
        plan = _Plan(pl.when(shaped).then(lowered).otherwise(None), "not_an_email")
    elif f.type == "url":
        plan = _Plan(pl.when(text.str.contains(_URL)).then(text).otherwise(None), "not_a_url")
    else:
        plan = _plan_choice(column, f)
    if f.pattern is not None:
        plan.checks.append((~_full_match(value.cast(pl.String), f.pattern), "pattern"))
    return plan


def _cell_errors(f: Field, plan: _Plan) -> tuple[pl.Expr, pl.Expr]:
    text = pl.col(S + f.key)
    value = pl.col(V + f.key)
    error: Any = pl.when(text.is_null()).then(pl.lit("required" if f.required else None, dtype=pl.String))
    error = error.when(value.is_null()).then(pl.lit(plan.invalid_code))
    for failed, code in plan.checks:
        error = error.when(failed).then(pl.lit(code))
    error = error.otherwise(None)
    if plan.detail is None:
        detail = pl.lit(None, dtype=pl.String)
    else:
        detail = pl.when(pl.col(E + f.key) == plan.invalid_code).then(plan.detail).otherwise(None)
    return error, detail


# -- numbers -----------------------------------------------------------------------------------


def _plan_number(column: pl.Series, f: Field, notes: list[Note]) -> _Plan:
    text = pl.col(S + f.key)
    separator = f.decimal_separator or _decimal_separator(column, f, notes)
    # the sign and the unit first: (1.000 lei), 5-, + 5, € 2.000,00, and the price tag 12,-
    t = text.str.replace_all(_MINUS, "-").str.replace(r"^\((.*)\)$", "-$1")
    t = t.str.replace_all(_CURRENCY, "").str.strip_chars().str.replace(r"([0-9])[.,]-$", "$1")
    t = t.str.replace(r"^(.*[^eE\-])\s*-$", "-$1").str.replace(r"^\+\s*", "").str.replace(r"^-\s+", "-")
    is_percent = t.str.ends_with("%") if f.percent else pl.lit(False)
    if f.percent:
        t = t.str.replace(r"\s*%$", "")
    # then the digits: whatever groups them must group them properly, or 12,5 in a column of
    # 1,234.50 would silently become 125
    t = t.str.replace_all(_SPACES, _GROUP)
    if separator == ",":
        t = t.str.replace_all(".", _GROUP, literal=True).str.replace(",", ".", literal=True)
    else:
        t = t.str.replace_all(",", _GROUP, literal=True)
    sane = t.str.contains(_GROUPED) & (t.str.len_chars() <= _LONGEST_NUMBER)
    t = pl.when(sane).then(t.str.replace_all(_GROUP, "", literal=True)).otherwise(None)
    well_formed = t.str.contains(_NUMBER)

    if f.type == "integer":
        whole = pl.when(t.str.contains(_INTEGER)).then(t.str.replace(r"\..*$", "")).otherwise(None)
        plan = _Plan(whole.cast(pl.Int64, strict=False), "not_an_integer")
        low, high = _whole(f.minimum, up=True), _whole(f.maximum, up=False)
        if low is not None:
            plan.checks.append((pl.col(V + f.key) < low, "below_minimum"))
        if high is not None:
            plan.checks.append((pl.col(V + f.key) > high, "above_maximum"))
        return plan
    if f.type == "number":
        number = pl.when(well_formed).then(t).otherwise(None).cast(pl.Float64, strict=False)
        # too large for a float is infinity, too small is zero: neither is the number that was written
        vanished = (number == 0) & ~t.str.contains(_ZERO)
        number = pl.when(number.is_finite() & ~vanished).then(number).otherwise(None)
        plan = _Plan(pl.when(is_percent).then(number / 100).otherwise(number), "not_a_number")
        if f.minimum is not None:
            plan.checks.append((pl.col(V + f.key) < float(f.minimum), "below_minimum"))
        if f.maximum is not None:
            plan.checks.append((pl.col(V + f.key) > float(f.maximum), "above_maximum"))
        return plan
    plan = _Plan(_exact_decimal(column, f, t, is_percent, well_formed), "not_a_number")
    if f.scale is not None:
        digits = pl.col(V + f.key).str.extract(r"\.([0-9]+)$", 1).str.len_chars().fill_null(0)
        plan.checks.append((digits > f.scale, "too_many_decimals"))
    if f.minimum is not None:
        plan.checks.append((_decimal_compare(pl.col(V + f.key), "<", f.minimum), "below_minimum"))
    if f.maximum is not None:
        plan.checks.append((_decimal_compare(pl.col(V + f.key), ">", f.maximum), "above_maximum"))
    return plan


def _whole(bound: Any, *, up: bool) -> int | None:
    """An integer bound as an integer, so 9007199254740993 is not rounded on its way through a float."""
    if bound is None:
        return None
    exact = Decimal(str(bound))
    return int(exact.to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR))


def _decimal_compare(value: pl.Expr, op: str, other: Any) -> pl.Expr:
    """``value op other`` for decimal text, exact to 18 decimal places.

    Numbers too large for that (more than 20 digits before the point) fall back to floats
    rather than escaping the check.
    """
    exact = value.cast(_DECIMAL, strict=False)
    approximate = value.cast(pl.Float64, strict=False)
    if isinstance(other, pl.Expr):
        exact_other, approximate_other = other.cast(_DECIMAL, strict=False), other.cast(pl.Float64, strict=False)
    else:
        exact_other = pl.lit(str(Decimal(str(other)))).cast(_DECIMAL, strict=False)
        approximate_other = pl.lit(float(other))
    usable = exact.is_not_null() & exact_other.is_not_null()
    return (
        pl.when(usable).then(_compare(exact, op, exact_other)).otherwise(_compare(approximate, op, approximate_other))
    )


def _compare(left: pl.Expr, op: str, right: pl.Expr) -> pl.Expr:
    return {
        "<": left < right,
        "<=": left <= right,
        ">": left > right,
        ">=": left >= right,
        "==": left == right,
        "!=": left != right,
    }[op]


def _exact_decimal(column: pl.Series, f: Field, t: pl.Expr, is_percent: pl.Expr, well_formed: pl.Expr) -> pl.Expr:
    """A decimal as canonical text, never through a float: ``1.10`` stays ``1.10``.

    Plain digits are normalised inside Polars. The rare values with an exponent, and percentages,
    need exact arithmetic, done once per distinct value.
    """
    plain = t.str.contains(_PLAIN_DECIMAL) & ~is_percent
    tidy = t.str.replace(r"^(-?)\.", "${1}0.").str.replace(r"\.$", "").str.replace(r"^(-?)0+([0-9])", "${1}${2}")
    tidy = pl.when(tidy.str.contains(r"^-0*(?:\.0*)?$")).then(tidy.str.replace("-", "", literal=True)).otherwise(tidy)
    if not _any(column, r"[eE%]"):
        return pl.when(plain).then(tidy).otherwise(None)
    distinct = pl.DataFrame({S + f.key: column.unique(maintain_order=True)})
    odd = _add(distinct, [t.alias("t"), is_percent.alias("p"), (well_formed & ~plain).alias("odd")])
    table: dict[str, str] = {}
    for raw, cleaned, percent, is_odd in odd.iter_rows():
        if not is_odd or cleaned is None:
            continue
        try:
            number = Decimal(cleaned)
        except InvalidOperation:
            continue
        if number and abs(number.adjusted()) > _LARGEST_EXPONENT:
            continue  # written out in full it would be thousands, or billions, of digits
        if percent:
            # exact: dividing, or scaleb, would round to the context's 28 digits
            sign, digits, exponent = number.as_tuple()
            number = Decimal((sign, digits, int(exponent) - 2))
        table[raw] = format(number, "f")
    looked_up = pl.col(S + f.key).replace_strict(table, default=None, return_dtype=pl.String)
    return pl.when(plain).then(tidy).otherwise(looked_up)


def _decimal_separator(column: pl.Series, f: Field, notes: list[Note]) -> str:
    """Read from the column whether the comma or the dot marks the fraction.

    ``1.234,5``, ``12,5``, ``0,125`` and ``1234,567`` say comma; ``1,234.5`` and ``12.5`` say dot.
    ``1,234`` and ``1.234`` say nothing on their own, so they follow the rest of the column, and a
    note is left when the whole column is that ambiguous.
    """
    values = pl.DataFrame({"t": _distinct(column)}).select(pl.col("t").str.replace_all(_SPACES, ""))
    t = pl.col("t")
    commas, dots = t.str.count_matches(",", literal=True), t.str.count_matches(".", literal=True)
    comma_last = t.str.contains(r",[^.,]*$")
    lone_comma = (commas == 1) & (dots == 0)
    lone_dot = (dots == 1) & (commas == 0)
    unsure_comma = lone_comma & t.str.contains(_LONE % ",")
    unsure_dot = lone_dot & t.str.contains(_LONE % r"\.")
    both = (commas > 0) & (dots > 0)
    counts = values.select(
        # several dots and no comma can only be grouping, so the comma is the decimal mark; and so on
        ((both & comma_last) | ((dots > 1) & (commas == 0)) | (lone_comma & ~unsure_comma)).sum().alias("comma"),
        ((both & ~comma_last) | ((commas > 1) & (dots == 0)) | (lone_dot & ~unsure_dot)).sum().alias("dot"),
        unsure_comma.sum().alias("unsure_comma"),
        unsure_dot.sum().alias("unsure_dot"),
    ).row(0)
    comma, dot, unsure_comma_count, unsure_dot_count = (int(c or 0) for c in counts)
    if comma > dot:
        chosen = ","
    elif dot > comma or not (unsure_comma_count or unsure_dot_count):
        chosen = "."
    elif f.type == "integer":
        # in a column of whole numbers 1.234 can only be grouped digits, so the mark is the other one
        chosen = "," if unsure_dot_count >= unsure_comma_count else "."
    else:
        chosen = "."
        notes.append(Note(f.key, "ambiguous_numbers", "."))
    if comma and dot:
        notes.append(Note(f.key, "decimal_separator", chosen))
    return chosen


# -- dates -------------------------------------------------------------------------------------


def _plan_date(column: pl.Series, f: Field, notes: list[Note]) -> _Plan:
    text = pl.col(S + f.key)
    evidence = _distinct(column)
    day_first = f.day_first if f.day_first is not None else _day_first(evidence, f, notes)
    formats = [*f.formats, *_ISO_FORMATS, *(_DAY_FIRST if day_first else _MONTH_FIRST), *_NAMED_MONTH]
    # which formats occur at all, so the full column is parsed with a handful instead of thirty
    used = [fmt for fmt in dict.fromkeys(formats) if _parses(evidence, fmt).any()]
    used_any = bool(used)  # false when no written date was recognised, e.g. a column of bare numbers
    used = used or list(f.formats) or [_ISO_FORMATS[6]]
    candidates = [_strptime(text, fmt) for fmt in used]
    if _any(evidence, _OFFSET):
        candidates.append(_with_offset(text, as_utc=f.type == "datetime"))
        if f.type == "datetime":
            notes.append(Note(f.key, "utc", "utc"))
    serial = text.str.contains(_SERIAL) & text.cast(pl.Float64, strict=False).is_between(20000, 80000)
    from_serial = pl.datetime(1899, 12, 30) + pl.duration(
        milliseconds=(text.cast(pl.Float64, strict=False) * 86_400_000).round()
    )
    candidates.append(pl.when(serial).then(from_serial).otherwise(None))
    if _any(evidence, _SERIAL) and not used_any:
        notes.append(Note(f.key, "serial_dates", "excel"))
    moment = pl.coalesce(candidates)
    if f.type == "date":
        plan = _Plan(moment.cast(pl.Date), "not_a_date")
        low, high = _as_date(f.minimum), _as_date(f.maximum)
    else:
        plan = _Plan(moment, "not_a_date")
        low, high = _as_datetime(f.minimum), _as_datetime(f.maximum)
    if low is not None:
        plan.checks.append((pl.col(V + f.key) < low, "below_minimum"))
    if high is not None:
        plan.checks.append((pl.col(V + f.key) > high, "above_maximum"))
    return plan


def _with_offset(text: pl.Expr, *, as_utc: bool) -> pl.Expr:
    """ISO timestamps that end in ``Z`` or ``+02:00``.

    For a datetime field the moment is converted to UTC; for a date field the date is taken as
    written, since shifting it could move it to the day before. The arithmetic is done by hand
    so no time zone database is needed.
    """
    local_text = text.str.extract(_OFFSET, 1).str.replace("T", " ", literal=True)
    offset = text.str.extract(_OFFSET, 2).str.replace("Z", "+00:00", literal=True).str.replace(":", "", literal=True)
    local = pl.coalesce(
        local_text.str.strptime(pl.Datetime("us"), "%Y-%m-%d %H:%M:%S%.f", strict=False),
        local_text.str.strptime(pl.Datetime("us"), "%Y-%m-%d %H:%M:%S", strict=False),
        local_text.str.strptime(pl.Datetime("us"), "%Y-%m-%d %H:%M", strict=False),
    )
    hours = offset.str.slice(1, 2).cast(pl.Int64, strict=False)
    minutes = offset.str.slice(3, 2).cast(pl.Int64, strict=False)
    valid = (hours <= 14) & (minutes <= 59) & local.dt.year().is_between(1000, 9999)
    if not as_utc:
        return pl.when(valid).then(local).otherwise(None)
    sign = pl.when(offset.str.starts_with("-")).then(-1).otherwise(1)
    return pl.when(valid).then(local - pl.duration(minutes=sign * (hours * 60 + minutes))).otherwise(None)


def _strptime(text: Any, fmt: str) -> Any:
    """``text`` read with one format, or null: wrong shape, impossible date, or a year like 0012.

    The year check belongs here, per format. ``12-11-10`` fits ``%Y-%m-%d`` as the year 12; were it
    kept, it would shadow the format that reads it correctly as a date in 2010.
    """
    if any(part in fmt for part in ("%H", "%I", "%M", "%S")):
        moment = text.str.strptime(pl.Datetime("us"), fmt, strict=False)
    else:
        moment = text.str.strptime(pl.Date, fmt, strict=False).cast(pl.Datetime("us"))
    if "%y" in fmt:
        # two digits of year: a date more than ten years ahead was meant a century earlier
        # (a birth date written 15/02/69 is 1969, not 2069)
        far = moment.dt.year() > date.today().year + 10
        if isinstance(moment, pl.Series):
            moment = moment.zip_with(~far.fill_null(False), moment.dt.offset_by("-100y"))
        else:
            moment = pl.when(far).then(moment.dt.offset_by("-100y")).otherwise(moment)
    plausible = moment.dt.year().is_between(1000, 9999)
    if isinstance(moment, pl.Series):
        return moment.zip_with(plausible.fill_null(False), pl.Series([None] * moment.len(), dtype=moment.dtype))
    return pl.when(plausible).then(moment).otherwise(None)


def _parses(evidence: pl.Series, fmt: str) -> pl.Series:
    try:
        parsed: pl.Series = _strptime(evidence, fmt)
    except Exception:
        return pl.Series([False] * evidence.len(), dtype=pl.Boolean)
    return parsed.is_not_null()


def _day_first(evidence: pl.Series, f: Field, notes: list[Note]) -> bool:
    """Whether ``03/04/2024`` in this column is the 3rd of April. A value like ``25/04`` settles it."""
    if evidence.is_empty():
        return True
    day = pl.Series([False] * evidence.len(), dtype=pl.Boolean)
    month = pl.Series([False] * evidence.len(), dtype=pl.Boolean)
    for fmt in _DAY_FIRST:
        day = day | _parses(evidence, fmt)
    for fmt in _MONTH_FIRST:
        month = month | _parses(evidence, fmt)
    only_day, only_month = (day & ~month).sum(), (month & ~day).sum()
    if only_day or only_month:
        chosen = only_day >= only_month
        if only_day and only_month:
            notes.append(Note(f.key, "date_order", "day_first" if chosen else "month_first"))
        return bool(chosen)
    if (day & month).any():
        notes.append(Note(f.key, "ambiguous_dates", "day_first"))
    return True


def _as_date(value: Any) -> date | None:
    return None if value is None else date.fromisoformat(str(value)[:10])


def _as_datetime(value: Any) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value)).replace(tzinfo=None)


# -- choices -----------------------------------------------------------------------------------


def normalise(text: str) -> str:
    """Lower-case, without accents, anything but letters and digits as a space: how spellings are compared."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in plain).split())


def _normalised(text: pl.Expr) -> pl.Expr:
    """:func:`normalise` for a whole column."""
    return (
        text.str.normalize("NFKD")
        .str.replace_all(r"\p{M}+", "")
        .str.to_lowercase()
        .str.replace_all(r"[^\p{L}\p{N}]+", " ")
        .str.strip_chars()
    )


def _plan_choice(column: pl.Series, f: Field) -> _Plan:
    exact: dict[str, str] = {}  # spellings as written, lower-cased
    loose: dict[str, set[str]] = {}  # spellings reduced to letters and digits
    for choice in f.choices:
        for spelling in (choice.value, choice.label, *choice.aliases):
            if spelling:
                exact.setdefault(spelling.strip().lower(), choice.value)
                loose.setdefault(normalise(spelling), set()).add(choice.value)
    # "A+" and "A-" both reduce to "a", "+" and "-" to nothing: a reduced spelling only counts
    # when it points at one choice
    known = {key: next(iter(values)) for key, values in loose.items() if key and len(values) == 1}
    text = pl.col(S + f.key)
    value = pl.coalesce(
        text.str.to_lowercase().replace_strict(exact, default=None, return_dtype=pl.String),
        _normalised(text).replace_strict(known, default=None, return_dtype=pl.String),
    )
    # suggestions cost a string comparison per spelling, so only the most frequent misses get one
    misses = (
        pl.DataFrame({S + f.key: column})
        .filter(text.is_not_null() & value.is_null())
        .group_by(S + f.key)
        .len()
        .sort("len", S + f.key, descending=[True, False])
        .head(max(1, min(1000, _SUGGESTION_BUDGET // max(1, len(known)))))
        .get_column(S + f.key)
        .to_list()
    )
    spellings = list(known)
    suggested: dict[str, str] = {}
    for raw in misses:
        close = difflib.get_close_matches(normalise(raw), spellings, n=1, cutoff=0.75)
        if close:
            suggested[raw] = known[close[0]]
    return _Plan(
        value,
        "not_a_choice",
        detail=text.replace_strict(suggested, default=None, return_dtype=pl.String) if suggested else None,
    )


# -- helpers -----------------------------------------------------------------------------------


def _any(column: pl.Series, pattern: str) -> bool:
    return bool(column.str.contains(pattern).any())


def _full_match(value: pl.Expr, pattern: str) -> pl.Expr:
    """``pattern`` must match the whole value. Falls back to Python for syntax Polars does not have."""
    anchored = f"^(?:{pattern})$"
    try:
        pl.Series([""]).str.contains(anchored)
    except Exception:
        compiled = re.compile(pattern)

        def matched(values: pl.Series) -> pl.Series:
            # one Python match per distinct value, of the value as typed (upper-cased, cleaned...)
            table = {v: bool(compiled.fullmatch(v)) for v in values.drop_nulls().unique().to_list()}
            return values.replace_strict(table, default=None, return_dtype=pl.Boolean)

        return value.map_batches(matched, return_dtype=pl.Boolean)
    return value.str.contains(anchored)


def _same_value(f: Field) -> pl.Expr:
    """The form of a field's value in which equal values are equal: 1.10 and 1.1 are one decimal."""
    value = pl.col(V + f.key)
    if f.type == "decimal":
        return value.str.replace(r"(\.[0-9]*?)0+$", "$1").str.replace(r"\.$", "")
    return value


def _mark_duplicates(frame: pl.DataFrame, keys: list[str], target: str, schema: Schema) -> pl.DataFrame:
    """Flag every row that repeats ``keys`` of an earlier row; the detail names that row.

    The row kept is the first one that is otherwise valid: if the first occurrence is going to be
    rejected for something else, the second must not be rejected as its duplicate.
    """
    columns = [_same_value(schema[k]) for k in keys]
    complete = pl.all_horizontal([pl.col(V + k).is_not_null() for k in keys])
    sound = pl.all_horizontal([pl.col(E + k).is_null() for k in schema.keys])
    first_sound = pl.when(sound).then(pl.col(ROW)).otherwise(None).min().over(columns)
    first = pl.coalesce(first_sound, pl.col(ROW).min().over(columns))
    # rows before the kept one are the unsound ones; they already have their own issue
    repeated = complete & (pl.col(ROW) > first) & pl.col(E + target).is_null()
    return _add(
        frame,
        [
            pl.when(repeated).then(pl.lit("duplicate")).otherwise(pl.col(E + target)).alias(E + target),
            pl.when(repeated).then(first.cast(pl.String)).otherwise(pl.col(D + target)).alias(D + target),
        ],
    )


def _apply_rule(frame: pl.DataFrame, rule: Rule, schema: Schema) -> pl.DataFrame:
    if rule.type == "unique_together":
        return _mark_duplicates(frame, list(rule.fields), rule.fields[0], schema)
    assert rule.left is not None and rule.right is not None
    left, right = pl.col(V + rule.left), pl.col(V + rule.right)
    free = pl.col(E + rule.left).is_null()
    if rule.type == "compare":
        kinds = {schema[rule.left].type, schema[rule.right].type}
        op = rule.op or "=="
        if "decimal" in kinds:
            holds = _decimal_compare(left.cast(pl.String), op, right.cast(pl.String))
        elif kinds == {"date", "datetime"}:
            holds = _compare(left.cast(pl.Datetime("us")), op, right.cast(pl.Datetime("us")))
        else:
            holds = _compare(left, op, right)
        failed = free & left.is_not_null() & right.is_not_null() & ~holds
        code, detail = "rule_compare", f"{rule.op}|{rule.right}"
    else:
        if rule.value is None:
            wanted = right.is_not_null()
            detail = rule.right
        else:
            # the rule's value is read the way a cell of that field would be: "yes" for a boolean,
            # "Romania" for a choice whose value is RO
            meant = parse_one(schema[rule.right], rule.value)
            wanted = (_same_value(schema[rule.right]) == _canonical(schema[rule.right], meant)).fill_null(False)
            detail = f"{rule.right}|{rule.value}"
        failed = free & pl.col(S + rule.left).is_null() & wanted
        code = "required"
    return _add(
        frame,
        [
            pl.when(failed).then(pl.lit(code)).otherwise(pl.col(E + rule.left)).alias(E + rule.left),
            pl.when(failed).then(pl.lit(detail)).otherwise(pl.col(D + rule.left)).alias(D + rule.left),
        ],
    )


def _canonical(f: Field, value: Any) -> Any:
    if f.type == "decimal" and isinstance(value, str) and "." in value:
        return value.rstrip("0").rstrip(".")
    return value
