"""An import in progress, kept on disk so any process can pick it up.

A session is a directory: the uploaded file, the rows as text, the rows after mapping (which the
user edits) and the last validation. Nothing lives only in memory, so a server can restart or run
as several workers behind a load balancer as long as they share the directory.

Data files are never rewritten in place. Every change writes a new generation of them and then
points ``meta.json`` at it, so a request that is reading while another one writes sees one
consistent generation, and a crash between the two steps leaves the previous one intact.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

import polars as pl

from .engine import Note, Result, stage, validate
from .mapping import suggest_mapping
from .messages import Catalogue, describe, describe_note
from .reader import ROW, RawTable, read_table
from .schema import Schema

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
STATUSES = ("empty", "mapping", "review", "committed")
_VALUES_PER_ISSUE = 25
_SHOWN = 120  # characters of a cell kept in the preview a client is sent
_REPLACE_BUDGET = 64 * 1024 * 1024  # characters one "replace everywhere" may write
T = TypeVar("T")


class SessionError(Exception):
    """The session is not in a state that allows the request."""


class BadInput(SessionError):
    """The request names something that does not exist, or asks for something out of bounds."""


class SessionGone(SessionError, KeyError):
    """There is no such session: it was never created, has expired or was deleted."""


class SessionBusy(SessionError):
    """Another request holds the session; the caller should retry shortly."""


class VersionConflict(SessionError):
    """Someone else changed the session since the caller last read it."""


class ImportSession:
    """One import, from upload to commit. Create with :meth:`create`, reopen with :meth:`open`."""

    def __init__(self, directory: Path, meta: dict[str, Any]) -> None:
        self.directory = directory
        self.meta = meta
        self.schema = Schema.from_dict(meta["schema"])

    # -- lifecycle ------------------------------------------------------------------------------

    @classmethod
    def create(
        cls,
        root: str | Path,
        schema: Schema,
        *,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        limits: dict[str, Any] | None = None,
    ) -> ImportSession:
        """Start an import. ``limits`` are passed to :func:`rowport.read_table` for every file read."""
        session_id = session_id or secrets.token_urlsafe(16)
        if not _ID.match(session_id):
            raise BadInput("a session id may only contain letters, digits, '-' and '_'")
        directory = Path(root) / session_id
        directory.mkdir(parents=True, exist_ok=False)
        now = time.time()
        meta = {
            "id": session_id,
            "status": "empty",
            "version": 0,
            "generation": 0,
            "created": now,
            "updated": now,
            "schema": schema.to_dict(),
            "metadata": metadata or {},
            "limits": limits or {},
            "file": None,
            "mapping": {},
            "suggestions": [],
            "counts": {"rows": 0, "invalid_rows": 0, "issues": 0},
            "notes": [],
            "edited": False,
        }
        session = cls(directory, meta)
        session._save()
        return session

    @classmethod
    def open(cls, root: str | Path, session_id: str) -> ImportSession:
        if not _ID.match(session_id):
            raise SessionGone(session_id)
        directory = Path(root) / session_id
        try:
            meta = _read_meta(directory)
        except FileNotFoundError:
            raise SessionGone(session_id) from None
        return cls(directory, meta)

    def delete(self) -> None:
        """Remove the session and everything uploaded to it."""
        with contextlib.suppress(KeyError, SessionBusy), self.locked(wait_seconds=5.0):
            pass  # let a change in flight finish before its files disappear
        _retry(lambda: shutil.rmtree(self.directory) if self.directory.exists() else None)

    @property
    def id(self) -> str:
        return str(self.meta["id"])

    @property
    def status(self) -> str:
        return str(self.meta["status"])

    @property
    def version(self) -> int:
        return int(self.meta["version"])

    def path(self, name: str) -> Path:
        """The current generation of one of the data files: ``raw``, ``staged``, ``clean`` or ``issues``."""
        generation = self.meta.get("raw_generation" if name == "raw" else "generation", 0)
        return self.directory / f"{name}.{generation}.parquet"

    # -- file -----------------------------------------------------------------------------------

    def load_file(
        self,
        source: str | Path | bytes,
        *,
        filename: str | None = None,
        move: bool = False,
        expected_version: int | None = None,
    ) -> RawTable:
        """Attach the file to import. Reads it, finds the header row and suggests a mapping.

        ``move`` takes the file at ``source`` instead of copying it, for an upload already on disk.
        If the new file cannot be read, the session keeps the file it had.
        """
        self._require("empty", "mapping", "review")
        self._check_version(expected_version)
        name = filename or (Path(source).name if not isinstance(source, bytes) else "upload.csv")
        # the stored name never comes from the upload; only a short, plain suffix is kept
        suffix = Path(name).suffix.lower()
        suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else ".csv"
        stored = self.directory / f"source-{secrets.token_hex(4)}{suffix}"
        if isinstance(source, bytes):
            stored.write_bytes(source)
        elif move:
            os.replace(source, stored)
        else:
            shutil.copyfile(source, stored)
        info = {"name": name[:255], "stored": stored.name, "size": stored.stat().st_size, "options": {}}
        try:
            table = self._load(info, sheet=None, header_row="auto")
        except BaseException:
            stored.unlink(missing_ok=True)
            raise
        self._adopt(table, info)
        for old in self.directory.glob("source*"):
            if old.name != stored.name:
                with contextlib.suppress(OSError):
                    old.unlink()
        return table

    def set_source(
        self,
        *,
        sheet: str | int | None = None,
        header_row: int | str | None = "auto",
        delimiter: str | None = None,
        encoding: str | None = None,
        expected_version: int | None = None,
    ) -> RawTable:
        """Read the attached file again with other choices.

        ``sheet`` left as ``None`` keeps the current sheet. ``delimiter`` and ``encoding`` left as
        ``None`` keep what was used; ``"auto"`` goes back to detecting them.
        """
        self._require("mapping", "review")
        self._check_version(expected_version)
        current = self.meta["file"]
        if not current:
            raise SessionError("the session has no file yet")
        info = {key: current[key] for key in ("name", "stored", "size")}
        options = dict(current.get("options") or {})
        for key, choice in (("delimiter", delimiter), ("encoding", encoding)):
            if choice == "auto":
                options.pop(key, None)
            elif choice is not None:
                options[key] = choice
        info["options"] = options
        table = self._load(info, sheet=sheet if sheet is not None else current.get("sheet"), header_row=header_row)
        self._adopt(table, info)
        return table

    def _load(self, info: dict[str, Any], *, sheet: str | int | None, header_row: int | str | None) -> RawTable:
        """Read the stored file. Changes nothing: a failure here leaves the session as it was."""
        limits = self.meta.get("limits") or {}
        options = info.get("options") or {}
        formats = limits.get("formats")
        return read_table(
            self.directory / info["stored"],
            filename=info["name"],
            sheet=sheet,
            header_row=header_row,
            delimiter=options.get("delimiter"),
            encoding=options.get("encoding"),
            max_rows=limits.get("max_rows"),
            max_columns=limits.get("max_columns"),
            max_unpacked_bytes=limits.get("max_unpacked_bytes"),
            max_cells=limits.get("max_cells"),
            formats=tuple(formats) if formats else None,
        )

    def _adopt(self, table: RawTable, info: dict[str, Any]) -> None:
        """Make a freshly read table the session's file, and go back to the mapping step."""
        raw_generation = int(self.meta.get("raw_generation", 0)) + 1
        _write_parquet(table.data, self.directory / f"raw.{raw_generation}.parquet")
        suggestions = suggest_mapping(table, self.schema)
        info.update(
            kind=table.kind,
            sheet=table.sheet,
            sheets=table.sheets,
            header_row=table.header_row,
            first_row_number=table.first_row_number,
            headers=table.headers,
            encoding=table.encoding,
            delimiter=table.delimiter,
            rows=table.height,
            preview=_shown(table.preview(5)),
            head=_shown(table.head),
            head_start=table.head_start,
        )
        self.meta["file"] = info
        self.meta["raw_generation"] = raw_generation
        self.meta["suggestions"] = [s.to_dict() for s in suggestions]
        self.meta["mapping"] = {s.field: s.column for s in suggestions}
        self.meta["status"] = "mapping"
        self.meta["counts"] = {"rows": table.height, "invalid_rows": 0, "issues": 0}
        self.meta["notes"] = []
        self.meta["edited"] = False
        self._save()
        self._sweep()

    # -- mapping --------------------------------------------------------------------------------

    def set_mapping(self, mapping: dict[str, int | None], *, expected_version: int | None = None) -> Result:
        """Fix which source column feeds each field, then validate. Unnamed fields stay empty.

        This starts the review again from the file: cells corrected after an earlier mapping are
        replaced by what the file has. ``describe()["edited"]`` says whether there are any.
        """
        self._require("mapping", "review")
        self._check_version(expected_version)
        headers = self.meta["file"]["headers"]
        unknown = set(mapping) - set(self.schema.keys)
        if unknown:
            raise BadInput(f"there is no field {sorted(unknown)[0]!r}")
        resolved: dict[str, int | None] = {}
        used: dict[int, str] = {}
        for key in self.schema.keys:
            column = mapping.get(key)
            if column is not None:
                if isinstance(column, bool) or not isinstance(column, int) or not 0 <= column < len(headers):
                    raise BadInput(f"field {key!r}: the file has no column number {column}")
                if column in used:
                    raise BadInput(f"column {headers[column]!r} is mapped to both {used[column]!r} and {key!r}")
                used[column] = key
            resolved[key] = column
        staged = stage(pl.read_parquet(self.path("raw")), self.schema, resolved)
        self.meta["mapping"] = resolved
        self.meta["status"] = "review"
        self.meta["edited"] = False
        return self._revalidate(staged)

    # -- review ---------------------------------------------------------------------------------

    def result(self) -> Result:
        self._require("review", "committed")
        return self._reading(
            lambda: Result(
                schema=self.schema,
                clean=pl.read_parquet(self.path("clean")),
                issues=pl.read_parquet(self.path("issues")),
                notes=[Note(**n) for n in self.meta["notes"]],
                first_row_number=int(self.meta["file"]["first_row_number"]),
            )
        )

    def page(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
        only: str = "all",
        field: str | None = None,
        code: str | None = None,
        search: str | None = None,
        locale: str | None = None,
        messages: Catalogue | None = None,
    ) -> dict[str, Any]:
        """A window of rows for a grid: the text as staged, with the issues of each cell."""
        self._require("review", "committed")
        if only not in ("all", "invalid", "valid"):
            raise BadInput("'only' must be all, invalid or valid")
        if field is not None and field not in self.schema:
            raise BadInput(f"there is no field {field!r}")
        if not 0 <= offset <= 2**40 or not 1 <= limit <= 10_000:
            raise BadInput("'offset' or 'limit' is out of range")
        keys = self.schema.keys

        def read() -> tuple[int, pl.DataFrame, pl.DataFrame]:
            staged = pl.scan_parquet(self.path("staged"))
            issues = pl.scan_parquet(self.path("issues"))
            scoped = issues
            if field is not None:
                scoped = scoped.filter(pl.col("field") == field)
            if code is not None:
                scoped = scoped.filter(pl.col("code") == code)
            bad_rows = scoped.select(pl.col("row").unique().alias(ROW))
            reordered = True  # joins and filters may return rows in any order
            if only == "invalid" or field is not None or code is not None:
                staged = staged.join(bad_rows, on=ROW, how="semi")
            elif only == "valid":
                staged = staged.join(bad_rows, on=ROW, how="anti")
            else:
                reordered = False  # the staged file is kept in file order
            if search:
                needle = search.lower()
                staged = staged.filter(
                    pl.any_horizontal([pl.col(k).str.to_lowercase().str.contains(needle, literal=True) for k in keys])
                )
            total = staged.select(pl.len()).collect().item()
            window = (staged.sort(ROW) if reordered or search else staged).slice(offset, limit).collect()
            in_window = issues.filter(pl.col("row").is_in(window.get_column(ROW).to_list())).collect()
            return int(total), window, in_window

        total, window, in_window = self._reading(read)
        first = int(self.meta["file"]["first_row_number"])
        labels = {f.key: f.title for f in self.schema.fields}
        by_row: dict[int, dict[str, dict[str, Any]]] = {}
        for row, key, issue_code, _value, detail in in_window.iter_rows():
            by_row.setdefault(row, {})[key] = {
                "code": issue_code,
                "message": describe(
                    issue_code,
                    self.schema[key],
                    detail=detail,
                    first_row_number=first,
                    labels=labels,
                    locale=locale,
                    messages=messages,
                ),
                **({"suggestion": detail} if issue_code == "not_a_choice" and detail else {}),
            }
        rows = [
            {
                "row": r[ROW],
                "number": r[ROW] + first,
                "values": {k: r[k] for k in keys},
                "issues": by_row.get(r[ROW], {}),
            }
            for r in window.iter_rows(named=True)
        ]
        return {"total": total, "offset": offset, "limit": limit, "rows": rows}

    def issue_summary(self, *, locale: str | None = None, messages: Catalogue | None = None) -> list[dict[str, Any]]:
        """Issues grouped by field and code, each with its most frequent offending values.

        This is what makes bulk fixing possible: "Romania" misspelt 400 times is one line here.
        """
        self._require("review", "committed")
        issues = self._reading(lambda: pl.read_parquet(self.path("issues")))
        if not issues.height:
            return []
        labels = {f.key: f.title for f in self.schema.fields}
        first = int(self.meta["file"]["first_row_number"])
        order = {k: i for i, k in enumerate(self.schema.keys)}
        groups = issues.group_by("field", "code").agg(pl.len().alias("count")).to_dicts()
        values = (
            issues.group_by("field", "code", "value")
            .agg(pl.len().alias("count"), pl.col("detail").first())
            .sort("count", "value", descending=[True, False], nulls_last=True)
        )
        out = []
        for group in sorted(groups, key=lambda g: (order[g["field"]], -g["count"], g["code"])):
            top = values.filter((pl.col("field") == group["field"]) & (pl.col("code") == group["code"]))
            sample_detail = top.get_column("detail").drop_nulls().head(1).to_list()
            # a detail that is the same for the whole group (the other field of a rule) belongs in
            # the group's message; one that differs per cell (a suggestion, a row number) does not
            shared = group["code"] in ("required", "rule_compare")
            entry: dict[str, Any] = {
                "field": group["field"],
                "label": labels[group["field"]],
                "code": group["code"],
                "count": group["count"],
                "distinct": top.height,
                "message": describe(
                    group["code"],
                    self.schema[group["field"]],
                    detail=sample_detail[0] if shared and sample_detail else None,
                    first_row_number=first,
                    labels=labels,
                    locale=locale,
                    messages=messages,
                ),
                "values": [
                    {
                        "value": value,
                        "count": count,
                        **({"suggestion": detail} if group["code"] == "not_a_choice" and detail else {}),
                    }
                    for _f, _c, value, count, detail in top.head(_VALUES_PER_ISSUE).iter_rows()
                ],
            }
            out.append(entry)
        return out

    def notes(self, *, locale: str | None = None, messages: Catalogue | None = None) -> list[dict[str, str]]:
        labels = {f.key: f.title for f in self.schema.fields}
        return [
            {
                **n,
                "message": describe_note(n["code"], labels[n["field"]], n["assumed"], locale=locale, messages=messages),
            }
            for n in self.meta["notes"]
        ]

    # -- edits ----------------------------------------------------------------------------------

    def edit_cells(self, edits: list[dict[str, Any]], *, expected_version: int | None = None) -> Result:
        """Set individual cells. Each edit is ``{"row": 12, "field": "email", "value": "a@b.co"}``."""
        self._require("review")
        self._check_version(expected_version)
        by_field: dict[str, dict[int, str | None]] = {}
        for edit in edits:
            key = str(edit.get("field"))
            if key not in self.schema:
                raise BadInput(f"there is no field {key!r}")
            row, value = edit.get("row"), edit.get("value")
            if isinstance(row, bool) or not isinstance(row, int) or not 0 <= row < 2**32:
                raise BadInput(f"{row!r} is not a row")
            by_field.setdefault(key, {})[row] = None if value is None else str(value)
        staged = self._staged()
        changes = []
        for key, cells in by_field.items():
            touched = pl.col(ROW).is_in(list(cells))
            new_text = pl.col(ROW).replace_strict(cells, default=None, return_dtype=pl.String)
            changes.append(pl.when(touched).then(new_text).otherwise(pl.col(key)).alias(key))
        self.meta["edited"] = True
        return self._revalidate(staged.with_columns(changes))

    def replace(
        self, field: str, old: str | None, new: str | None, *, expected_version: int | None = None
    ) -> tuple[Result, int]:
        """Replace every cell of ``field`` whose text is ``old`` (ignoring surrounding spaces) with ``new``."""
        return self.replace_many(field, [(old, new)], expected_version=expected_version)

    def replace_many(
        self, field: str, pairs: list[tuple[str | None, str | None]], *, expected_version: int | None = None
    ) -> tuple[Result, int]:
        """Several replacements in one field with one validation: every ``old`` becomes its ``new``."""
        self._require("review")
        self._check_version(expected_version)
        if field not in self.schema:
            raise BadInput(f"there is no field {field!r}")
        staged = self._staged()
        text = pl.col(field).str.strip_chars()
        blank = text.is_null() | (text == "")
        column: Any = pl.when(pl.lit(False)).then(pl.col(field))
        hits = []
        for old, new in pairs:
            hit = blank if old is None or old.strip() == "" else (text == old.strip())
            hits.append((hit.fill_null(False), new))
            column = column.when(hit).then(pl.lit(new, dtype=pl.String))
        counts = staged.select([hit.sum().alias(f"h{i}") for i, (hit, _new) in enumerate(hits)]).row(0)
        written = sum(int(count) * len(new or "") for count, (_hit, new) in zip(counts, hits, strict=True))
        if written > _REPLACE_BUDGET:
            raise BadInput("the replacement is too long for the number of cells it would be written to")
        changed = staged.select(pl.any_horizontal([hit for hit, _new in hits]).sum()).item()
        self.meta["edited"] = True
        return self._revalidate(staged.with_columns(column.otherwise(pl.col(field)).alias(field))), int(changed)

    def delete_rows(
        self, rows: list[int] | None = None, *, invalid: bool = False, expected_version: int | None = None
    ) -> tuple[Result, int]:
        """Drop rows by position, or every row that still has an issue with ``invalid=True``."""
        self._require("review")
        self._check_version(expected_version)
        staged = self._staged()
        doomed = {row for row in rows or [] if isinstance(row, int) and 0 <= row < 2**32}
        if invalid:
            issues = pl.read_parquet(self.path("issues"))
            doomed |= set(issues.get_column("row").unique().to_list())
        before = staged.height
        staged = staged.filter(~pl.col(ROW).is_in(list(doomed)))
        self.meta["edited"] = True
        return self._revalidate(staged), before - staged.height

    def commit(
        self,
        *,
        allow_invalid: bool = False,
        expected_version: int | None = None,
        before: Callable[[Result], object] | None = None,
    ) -> Result:
        """Close the session. With issues left, ``allow_invalid`` imports the valid rows only.

        ``before`` receives the result while the session is still open. If it raises (the host
        could not save the rows), the session stays in review and the user can try again.
        """
        self._require("review")
        self._check_version(expected_version)
        result = self.result()
        if not result.is_valid and not allow_invalid:
            raise SessionError(f"{result.invalid_row_count} rows still have issues")
        if before is not None:
            before(result)
        self.meta["status"] = "committed"
        self.meta["committed"] = {
            "at": time.time(),
            "rows": result.valid_row_count,
            "skipped": result.invalid_row_count,
        }
        self._save()
        return result

    # -- description ----------------------------------------------------------------------------

    @property
    def edited(self) -> bool:
        """Whether the rows hold corrections that mapping the columns again would discard."""
        return bool(self.meta.get("edited"))

    def describe(self) -> dict[str, Any]:
        """Everything a client needs to draw the current step."""
        file = self.meta["file"]
        out: dict[str, Any] = {
            "id": self.id,
            "status": self.status,
            "version": self.version,
            "schema": self.meta["schema"],
            "metadata": self.meta["metadata"],
            "counts": self.meta["counts"],
            "edited": self.edited,
            "file": None,
        }
        if file:
            out["file"] = {
                key: file.get(key)
                for key in (
                    "name",
                    "size",
                    "kind",
                    "sheet",
                    "sheets",
                    "header_row",
                    "first_row_number",
                    "headers",
                    "rows",
                    "preview",
                    "head",
                    "head_start",
                    "encoding",
                    "delimiter",
                )
            }
            # what the user pinned, as opposed to what was detected and is reported above
            out["file"]["chosen"] = dict(file.get("options") or {})
            out["mapping"] = self.meta["mapping"]
            out["suggestions"] = self.meta["suggestions"]
        if "committed" in self.meta:
            out["committed"] = self.meta["committed"]
        return out

    # -- internals ------------------------------------------------------------------------------

    def _staged(self) -> pl.DataFrame:
        return pl.read_parquet(self.path("staged"))

    def _revalidate(self, staged: pl.DataFrame) -> Result:
        result = validate(staged, self.schema)
        result.first_row_number = int(self.meta["file"]["first_row_number"])
        generation = int(self.meta.get("generation", 0)) + 1
        _write_parquet(staged, self.directory / f"staged.{generation}.parquet")
        _write_parquet(result.clean, self.directory / f"clean.{generation}.parquet")
        _write_parquet(result.issues, self.directory / f"issues.{generation}.parquet")
        self.meta["generation"] = generation
        self.meta["counts"] = {
            "rows": result.row_count,
            "invalid_rows": result.invalid_row_count,
            "issues": result.issues.height,
        }
        self.meta["notes"] = [n.to_dict() for n in result.notes]
        self._save()
        self._sweep()
        return result

    def _sweep(self) -> None:
        """Remove data files older than the previous generation; a reader may still hold that one."""
        keep = {"raw": int(self.meta.get("raw_generation", 0)), "data": int(self.meta.get("generation", 0))}
        for path in self.directory.glob("*.parquet"):
            name, _, generation = path.stem.partition(".")
            current = keep["raw" if name == "raw" else "data"]
            stale = not generation.isdigit() or int(generation) < current - 1
            if name in ("staged", "clean", "issues") and self.status == "mapping":
                stale = True  # the file was read again; what was staged from the old reading is void
            if stale:
                with contextlib.suppress(OSError):
                    path.unlink()

    def _reading(self, read: Callable[[], T]) -> T:
        """Run a read; if a writer moved two generations ahead meanwhile, look again and retry once."""
        try:
            return read()
        except (FileNotFoundError, pl.exceptions.ComputeError):
            self.meta = _read_meta(self.directory)
            return read()

    @contextlib.contextmanager
    def locked(self, *, wait_seconds: float = 30.0) -> Iterator[None]:
        """Hold the session for one change. Works across threads and processes.

        The lock is an operating-system lock on a file in the session directory, so it is released
        when its holder exits, however it exits; nothing has to guess whether a lock is stale.
        Once held, the session's state is re-read, so the change is made against what is on disk
        now, not what this object saw when it was opened.
        """
        try:
            handle = (self.directory / "lock").open("a+b")
        except FileNotFoundError:
            raise SessionGone(self.id) from None  # the session was deleted meanwhile
        try:
            deadline = time.monotonic() + wait_seconds
            while not _try_lock(handle):
                if time.monotonic() > deadline:
                    raise SessionBusy("the session is busy with another change; try again")
                time.sleep(0.02)
            try:
                try:
                    self.meta = _read_meta(self.directory)
                except FileNotFoundError:
                    raise SessionGone(self.id) from None
                yield
            finally:
                _unlock(handle)
        finally:
            handle.close()

    def _require(self, *statuses: str) -> None:
        if self.status not in statuses:
            raise SessionError(f"the session is '{self.status}'; this needs it to be {' or '.join(statuses)}")

    def _check_version(self, expected: int | None) -> None:
        if expected is not None and expected != self.version:
            raise VersionConflict(f"the session is at version {self.version}, not {expected}")

    def _save(self) -> None:
        self.meta["version"] = int(self.meta["version"]) + 1
        self.meta["updated"] = time.time()
        target = self.directory / "meta.json"
        scratch = self.directory / f"meta.{secrets.token_hex(4)}.tmp"
        with scratch.open("w", encoding="utf-8") as handle:
            json.dump(self.meta, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())  # the state must be on disk before it replaces the old one
        _retry(lambda: os.replace(scratch, target))


def _shown(rows: list[list[str | None]]) -> list[list[str | None]]:
    """Rows for a preview: long cells are cut, so the state sent to a client stays small."""
    return [[cell if cell is None or len(cell) <= _SHOWN else cell[:_SHOWN] + "…" for cell in row] for row in rows]


def _write_parquet(frame: pl.DataFrame, target: Path) -> None:
    scratch = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    frame.write_parquet(scratch)
    _retry(lambda: os.replace(scratch, target))


def _read_meta(directory: Path) -> dict[str, Any]:
    """The session's state. Retries while a writer is swapping the file in (Windows refuses the read)."""
    deadline = time.monotonic() + 5.0
    while True:
        try:
            loaded: dict[str, Any] = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            return loaded
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)
        except json.JSONDecodeError as exc:
            raise SessionError("the session's state is damaged and cannot be read") from exc


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle: Any) -> bool:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle: Any) -> None:
        handle.seek(0)
        with contextlib.suppress(OSError):
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(handle: Any) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(handle: Any) -> None:
        with contextlib.suppress(OSError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _retry(action: Callable[[], object], *, seconds: float = 5.0) -> None:
    """Run a file operation, waiting out Windows' refusal to touch a file another reader has open."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            action()
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)
