"""Files that leave rowport: the clean rows for the host, the rejected rows for the user."""

from __future__ import annotations

import io
import os
import secrets
from pathlib import Path

import polars as pl

from .engine import iso_timestamps
from .messages import Catalogue, describe
from .reader import ROW
from .session import ImportSession

RESULT_FORMATS = {
    "jsonl": "application/x-ndjson",
    "csv": "text/csv; charset=utf-8",
    "parquet": "application/vnd.apache.parquet",
}
REPORT_FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_FORMULA_START = r"^[=+\-@\t\r]"
# a signed number or a phone number starts with + or - too, and is no formula
_PLAIN_NUMBER = r"^[-+][0-9][0-9 .,()/-]*$"


def result_bytes(session: ImportSession, format: str) -> bytes:
    """The valid rows, typed, as ``jsonl``, ``csv`` or ``parquet``."""
    if format not in RESULT_FORMATS:
        raise ValueError(f"cannot export {format!r}; use {', '.join(RESULT_FORMATS)}")
    frame = session.result().valid()
    buffer = io.BytesIO()
    if format == "jsonl":
        iso_timestamps(frame).write_ndjson(buffer)
    elif format == "csv":
        iso_timestamps(frame).write_csv(buffer)
    else:
        frame.write_parquet(buffer)
    return buffer.getvalue()


def rejected_frame(
    session: ImportSession, *, locale: str | None = None, messages: Catalogue | None = None
) -> pl.DataFrame:
    """The rows that still have issues, as the user typed them, with a column saying what is wrong.

    Cells that a spreadsheet would run as a formula are prefixed with an apostrophe: this file is
    made to be opened in Excel, and its content came from an upload.
    """
    schema = session.schema
    issues = pl.read_parquet(session.path("issues"))
    staged = pl.read_parquet(session.path("staged"))
    first = int(session.meta["file"]["first_row_number"])
    labels = {f.key: f.title for f in schema.fields}
    titles = _column_titles([labels[k] for k in schema.keys])
    if not issues.height:
        return pl.DataFrame(schema={"Row": pl.Int64, **{title: pl.String for title in titles}, "Problems": pl.String})

    # one key per kind of problem; a plain string, so the join below needs no null handling
    kind = pl.concat_str("field", "code", pl.col("detail").fill_null(""), separator="\x1f").alias("kind")
    order = {key: index for index, key in enumerate(schema.keys)}
    issues = issues.with_columns(kind, pl.col("field").replace_strict(order, return_dtype=pl.UInt32).alias("position"))
    kinds = issues.select("kind", "field", "code", "detail").unique(subset="kind")
    kinds = kinds.with_columns(
        pl.struct("field", "code", "detail")
        .map_elements(
            lambda s: (
                f"{labels[s['field']]}: "
                + describe(
                    s["code"],
                    schema[s["field"]],
                    detail=s["detail"],
                    first_row_number=first,
                    labels=labels,
                    locale=locale,
                    messages=messages,
                )
            ),
            return_dtype=pl.String,
        )
        .alias("text")
    )
    problems = (
        issues.join(kinds.select("kind", "text"), on="kind", how="left")
        .sort("row", "position")
        .group_by("row", maintain_order=True)
        .agg(pl.col("text").str.join(" "))
        .rename({"row": ROW, "text": "Problems"})
    )
    rejected = staged.join(problems, on=ROW, how="inner").sort(ROW)
    return rejected.select(
        (pl.col(ROW).cast(pl.Int64) + first).alias("Row"),
        *[_defuse(pl.col(k)).alias(title) for k, title in zip(schema.keys, titles, strict=True)],
        pl.col("Problems"),
    )


def rejected_bytes(
    session: ImportSession, format: str, *, locale: str | None = None, messages: Catalogue | None = None
) -> bytes:
    if format not in REPORT_FORMATS:
        raise ValueError(f"cannot export {format!r}; use {', '.join(REPORT_FORMATS)}")
    frame = rejected_frame(session, locale=locale, messages=messages)
    buffer = io.BytesIO()
    if format == "csv":
        buffer.write(b"\xef\xbb\xbf")  # so Excel reads the accents
        frame.write_csv(buffer)
    else:
        frame.write_excel(buffer, worksheet="Rejected rows", autofit=True, freeze_panes=(1, 0))
    return buffer.getvalue()


def _defuse(column: pl.Expr) -> pl.Expr:
    risky = column.str.contains(_FORMULA_START) & ~column.str.contains(_PLAIN_NUMBER)
    return pl.when(risky).then(pl.lit("'") + column).otherwise(column)


def _column_titles(labels: list[str]) -> list[str]:
    """Labels as column headers: each one once, none clashing with the two columns this file adds."""
    taken = {"row", "problems"}
    titles = []
    for label in labels:
        title, copy = label, 1
        while title.lower() in taken:
            copy += 1
            title = f"{label} ({copy})"
        taken.add(title.lower())
        titles.append(title)
    return titles


def write_result(session: ImportSession, format: str) -> Path:
    """The valid rows as a file in the session directory, written once: a committed import never changes."""
    if format not in RESULT_FORMATS:
        raise ValueError(f"cannot export {format!r}; use {', '.join(RESULT_FORMATS)}")
    target = session.directory / f"result.{format}"
    if target.exists():
        return target
    frame = session.result().valid()
    scratch = target.with_name(f"result.{secrets.token_hex(4)}.tmp")
    if format == "jsonl":
        iso_timestamps(frame).write_ndjson(scratch)
    elif format == "csv":
        iso_timestamps(frame).write_csv(scratch)
    else:
        frame.write_parquet(scratch)
    os.replace(scratch, target)
    return target


def write_rejected(
    session: ImportSession, format: str, *, locale: str | None = None, messages: Catalogue | None = None
) -> Path:
    """The rejected rows as a file in the session directory, one per version of the session and language."""
    if format not in REPORT_FORMATS:
        raise ValueError(f"cannot export {format!r}; use {', '.join(REPORT_FORMATS)}")
    language = "".join(ch for ch in (locale or "en").lower()[:5] if ch.isalnum()) or "en"
    target = session.directory / f"rejected-v{session.version}-{language}.{format}"
    if target.exists():
        return target
    for stale in session.directory.glob("rejected-v*"):
        if not stale.name.startswith(f"rejected-v{session.version}-"):
            stale.unlink(missing_ok=True)
    scratch = target.with_name(f"rejected.{secrets.token_hex(4)}.tmp")
    scratch.write_bytes(rejected_bytes(session, format, locale=locale, messages=messages))
    os.replace(scratch, target)
    return target
