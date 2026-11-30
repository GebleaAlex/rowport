"""Read a CSV or Excel file as it is: every cell as text, nothing guessed away.

Typing happens later, against the schema, where a failure can be reported cell by cell. Here the
job is to find the encoding, the delimiter and the header row, so the user is not asked for them,
and to refuse a file that would not fit in memory before it is opened.
"""

from __future__ import annotations

import codecs
import csv
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from .errors import ReadError
from .workbook import archive_kind, inspect_xlsx

__all__ = ["ROW", "RawTable", "ReadError", "detect_delimiter", "detect_encoding", "find_header_row", "read_table"]

ROW = "__row__"  # position of a data row, 0-based; survives edits and row deletions
EXCEL_SUFFIXES = (".xlsx", ".xlsm", ".xlsb", ".xls", ".ods")
_DELIMITERS = (",", ";", "\t", "|")
_SAMPLE_BYTES = 256 * 1024
_HEADER_SEARCH_ROWS = 30
_HEAD_ROWS = 20  # raw rows kept for showing where the table starts
_WIDTH_CAP = 2000  # cells per row accepted when the caller sets no column limit
_NAME_LENGTH = 200  # characters of a header kept as the column's name
_NOT_TEXT = "the file is not text; it may be a spreadsheet, an image or an archive saved with a text file's name"
_NOT_CSV = "the file could not be read as a table; a quoted value may be missing its closing quote"
_ZIP, _OLE = b"PK\x03\x04", b"\xd0\xcf\x11\xe0"
# bytes that are letters in Windows-1250 (ş ţ ł ą ż ľ...) and symbols or rare letters in Windows-1252
_CENTRAL_EUROPEAN = re.compile(
    rb"[A-Za-z][\xaa\xba\xde\xfe\xb3\xb9\xbf\xbe\xbc\xa5]|[\xaa\xba\xde\xfe\xb3\xb9\xbf\xbe\xbc\xa5][a-z]"
)


@dataclass(slots=True)
class RawTable:
    """A file's rows as text.

    ``data`` has one string column per source column, named ``c0``, ``c1``, ... plus ``__row__``.
    ``headers`` are the names the file gives those columns; they may repeat or be empty.
    ``first_row_number`` is the line (or Excel row) of the first data row, for messages a person
    can follow back to the file.
    """

    data: pl.DataFrame
    headers: list[str]
    kind: str  # "csv" | "excel"
    sheet: str | None = None
    sheets: list[str] = field(default_factory=list)
    header_row: int | None = 0
    first_row_number: int = 2
    encoding: str | None = None
    delimiter: str | None = None
    # the first rows exactly as the file has them, before a header row is chosen;
    # ``head[0]`` is line ``head_start`` of the file
    head: list[list[str | None]] = field(default_factory=list)
    head_start: int = 1

    @property
    def columns(self) -> list[str]:
        return [c for c in self.data.columns if c != ROW]

    @property
    def height(self) -> int:
        return self.data.height

    def preview(self, n: int = 5) -> list[list[str | None]]:
        return [list(r) for r in self.data.select(self.columns).head(n).rows()]


def read_table(
    source: str | Path | bytes,
    *,
    filename: str | None = None,
    sheet: str | int | None = None,
    header_row: int | str | None = "auto",
    delimiter: str | None = None,
    encoding: str | None = None,
    max_rows: int | None = None,
    max_columns: int | None = None,
    max_unpacked_bytes: int | None = None,
    max_cells: int | None = None,
    formats: tuple[str, ...] | None = None,
) -> RawTable:
    """Read ``source`` (a path or the file's bytes) into a :class:`RawTable`.

    ``header_row`` is the 0-based row holding the column names, ``None`` for a file without one,
    or ``"auto"`` to find it. Rows above the header (titles, notes) are skipped.

    The ``max_*`` limits are for files from people you do not know. They are checked before the
    file is expanded in memory. ``.xlsx`` and ``.xlsm`` can be measured that way; ``.xlsb`` and
    ``.ods`` cannot, so pass ``formats`` (the workbook kinds to accept, e.g. ``("xlsx", "xls")``)
    to keep those out when the limits matter.
    """
    name = filename or (str(source) if not isinstance(source, bytes) else "")
    magic = _first_bytes(source, 8)
    named_excel = name.lower().endswith(EXCEL_SUFFIXES)
    is_excel = magic.startswith((_ZIP, _OLE)) if (named_excel or not name) else False
    if named_excel and not is_excel:
        # exports named .xls that are really tab- or comma-separated text are common
        start = _first_bytes(source).lstrip().lower()
        if start.startswith((b"<html", b"<!doctype", b"<table", b"<?xml")):
            raise ReadError(
                "the file is a web page saved with a spreadsheet name; open it in Excel and save it as .xlsx"
            )
    row_offset = 0
    if is_excel:
        kind = "xls" if magic.startswith(_OLE) else archive_kind(source)
        if kind == "other":
            raise ReadError("the file is an archive, not a workbook")
        if formats is not None and kind not in formats:
            raise ReadError(f".{kind} workbooks are not accepted here; save the file as .xlsx or .csv")
        shapes = (
            inspect_xlsx(source, max_unpacked_bytes=max_unpacked_bytes, max_cells=max_cells) if kind == "xlsx" else {}
        )
        grid, sheets, sheet_name = _read_excel(source, sheet)
        if sheet_name in shapes:
            row_offset = max(0, shapes[sheet_name].first_value_row - 1)
        table = RawTable(data=grid, headers=[], kind="excel", sheet=sheet_name, sheets=sheets)
    else:
        grid, used_encoding, used_delimiter = _read_csv(source, delimiter, encoding, max_columns)
        table = RawTable(data=grid, headers=[], kind="csv", encoding=used_encoding, delimiter=used_delimiter)

    grid = _drop_empty_columns(grid)
    if max_columns is not None and grid.width > max_columns:
        raise ReadError(f"the file has {grid.width:,} columns; the limit is {max_columns:,}")
    if max_cells is not None and grid.width * grid.height > max_cells:
        raise ReadError(f"the file has {grid.width * grid.height:,} cells; the limit is {max_cells:,}")
    table.head = [list(r) for r in grid.head(_HEAD_ROWS).rows()]
    table.head_start = row_offset + 1
    if header_row == "auto":
        row = find_header_row(grid)
    elif header_row is None or (isinstance(header_row, int) and not isinstance(header_row, bool) and header_row >= 0):
        row = header_row
    else:
        raise ReadError("header_row must be a row number from 0, None or 'auto'")
    if row is not None and row >= grid.height:
        row = None if grid.height == 0 else grid.height - 1

    if row is None:
        headers = [f"Column {i + 1}" for i in range(grid.width)]
        body = grid
        first_row_number = row_offset + 1
    else:
        headers = [(v or "").strip()[:_NAME_LENGTH] for v in grid.row(row)]
        headers = [h or f"Column {i + 1}" for i, h in enumerate(headers)]
        body = grid.slice(row + 1)
        first_row_number = row_offset + row + 2

    body = body.rename({old: f"c{i}" for i, old in enumerate(body.columns)})
    # number the rows before dropping the blank ones, so a row keeps the number it has in the file
    cells = pl.all().exclude(ROW)
    body = body.with_row_index(ROW).filter(~pl.all_horizontal(cells.is_null() | (cells.str.strip_chars() == "")))
    if max_rows is not None and body.height > max_rows:
        raise ReadError(f"the file has {body.height:,} rows; the limit is {max_rows:,}")
    table.data = body
    table.headers = headers
    table.header_row = row
    table.first_row_number = first_row_number
    return table


def _first_bytes(source: str | Path | bytes, count: int = 512) -> bytes:
    if isinstance(source, bytes):
        return source[:count]
    with Path(source).open("rb") as handle:
        return handle.read(count)


def find_header_row(grid: pl.DataFrame) -> int | None:
    """The row holding the column names: the first one about as wide as the table.

    Narrower rows above it are titles and notes. What the names look like does not matter:
    ``Product, 2022, 2023`` and ``Name, Email, Email`` are headers too. The one exception is a
    row of group titles over merged cells, which sits right above the real, fuller header.

    Returns ``None`` when the file has no rows at all.
    """
    if grid.height == 0:
        return None
    head = [[v.strip() for v in row if v and v.strip()] for row in grid.head(_HEADER_SEARCH_ROWS).rows()]
    widest = max(len(cells) for cells in head)
    if widest == 0:
        return 0
    enough = widest if widest <= 2 else math.ceil(widest * 0.6)

    def text_share(cells: list[str]) -> float:
        return sum(1 for cell in cells if not _looks_numeric(cell)) / len(cells) if cells else 0.0

    for i, cells in enumerate(head):
        if len(cells) < enough:
            continue  # a title line or a blank line above the table
        while (
            i + 2 < len(head)
            and len(head[i + 1]) > len(head[i])
            and text_share(head[i + 1]) >= 0.8
            and text_share(head[i + 2]) < 1.0  # and what follows that row is data, not more names
        ):
            i += 1
        return i
    return 0


def _looks_numeric(text: str) -> bool:
    stripped = (
        text.replace(",", "").replace(".", "").replace("-", "").replace("/", "").replace(":", "").replace(" ", "")
    )
    return stripped.isdigit()


# -- CSV ---------------------------------------------------------------------------------------


def _read_csv(
    source: str | Path | bytes, delimiter: str | None, encoding: str | None, max_columns: int | None = None
) -> tuple[pl.DataFrame, str, str]:
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    if delimiter is not None and (len(delimiter) != 1 or delimiter in '"\r\n' or not delimiter.isascii()):
        raise ReadError("the delimiter must be a single character such as , ; | or a tab")
    raw, used_encoding = _as_utf8(raw, encoding)
    # a stray NUL survives in some exports; a file full of them is an image or a database dump
    if raw[:_SAMPLE_BYTES].count(0) * 200 > min(len(raw), _SAMPLE_BYTES):
        raise ReadError(_NOT_TEXT)
    if b"\n" not in raw[:_SAMPLE_BYTES] and b"\r" in raw[:_SAMPLE_BYTES]:
        raw = raw.replace(b"\r", b"\n")  # lines ended the old Mac way
    if not raw.strip():
        return pl.DataFrame(), used_encoding, delimiter or ","

    sample = raw[:_SAMPLE_BYTES].decode("utf-8", errors="replace")
    used_delimiter = delimiter or detect_delimiter(sample)
    width = _widest_row(raw, sample, used_delimiter)
    cap = (max_columns if max_columns is not None else _WIDTH_CAP) + 1
    if width > cap:
        # also what stops one line of a million delimiters from allocating a million columns
        raise ReadError(f"a row of the file has {width:,} cells; the limit is {cap - 1:,} columns")
    # Polars takes the column count from the first line; a line of empty fields as wide as the
    # widest row makes it keep the extra cells of ragged rows instead of dropping them.
    padding = (used_delimiter * (width - 1) + "\n").encode()
    try:
        grid = pl.read_csv(
            io.BytesIO(padding + raw),
            has_header=False,
            separator=used_delimiter,
            schema={f"column_{i}": pl.String for i in range(width)},
            truncate_ragged_lines=True,
            encoding="utf8",
        )
    except Exception as exc:  # polars raises several unrelated types here, with advice meant for developers
        raise ReadError(_NOT_CSV) from exc
    return grid.slice(1), used_encoding, used_delimiter


def _as_utf8(raw: bytes, encoding: str | None) -> tuple[bytes, str]:
    """The file's bytes as UTF-8, and the encoding they were in. Never lossy: bad bytes are an error."""
    if encoding is not None:
        try:
            name = codecs.lookup(encoding).name
            return raw.decode(name).encode("utf-8"), encoding
        except LookupError as exc:
            raise ReadError(f"{encoding!r} is not a text encoding this reader knows") from exc
        except UnicodeError as exc:
            raise ReadError(f"the file is not valid {encoding} text") from exc
    used = detect_encoding(raw[:_SAMPLE_BYTES], whole=len(raw) <= _SAMPLE_BYTES)
    if used == "utf-8-sig":
        raw = raw[3:]
    if used in ("utf-8", "utf-8-sig"):
        if _is_utf8(raw):
            return raw, used
        used = _single_byte_encoding(raw)  # the sample was ASCII; the bytes that matter came later
    try:
        return raw.decode(used).encode("utf-8"), used
    except UnicodeError as exc:
        raise ReadError(_NOT_TEXT) from exc


def _is_utf8(raw: bytes) -> bool:
    """Check the whole file, a few megabytes at a time, without holding a decoded copy of it."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        for start in range(0, len(raw), 4 * 1024 * 1024):
            decoder.decode(raw[start : start + 4 * 1024 * 1024])
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def _single_byte_encoding(raw: bytes) -> str:
    """Windows-1250 (Central Europe) or Windows-1252 (Western Europe), for a file that is not UTF-8.

    The two differ in a handful of bytes. Where 1250 has the letters ş ţ ł ą ż, 1252 has the
    symbols ª º ³ ¹ ¿ and the Icelandic þ; one of those bytes inside a word says 1250.
    """
    return "cp1250" if _CENTRAL_EUROPEAN.search(raw[: 4 * _SAMPLE_BYTES]) else "cp1252"


def detect_encoding(sample: bytes, *, whole: bool = True) -> str:
    """The encoding of a file from its first bytes.

    UTF-8 when the bytes are valid UTF-8, UTF-16 with or without a byte-order mark, otherwise
    Windows-1250 or Windows-1252. ``whole`` says the sample is the entire file; when it is not, a
    character cut in two by the end of the sample is not held against UTF-8.
    """
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    # UTF-16 without a byte-order mark: for Latin text every other byte is zero
    if len(sample) >= 4 and sample.count(0) >= len(sample) // 4:
        even, odd = sample[0::2].count(0), sample[1::2].count(0)
        if odd > 3 * (even + 1):
            return "utf-16-le"
        if even > 3 * (odd + 1):
            return "utf-16-be"
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        if not whole and exc.start >= len(sample) - 4:
            return "utf-8"
        return _single_byte_encoding(sample)
    return "utf-8"


def detect_delimiter(sample: str) -> str:
    """The delimiter that splits the first lines into the same number of fields, more than one."""
    lines = [ln for ln in sample.splitlines()[:50] if ln.strip()]
    if not lines:
        return ","
    best, best_score = ",", -1.0
    for d in _DELIMITERS:
        try:
            counts = [len(row) for row in csv.reader(lines, delimiter=d)]
        except csv.Error:  # a NUL byte, or one field larger than the csv module accepts
            counts = [ln.count(d) + 1 for ln in lines]
        usual = max(set(counts), key=counts.count)
        if usual < 2:
            continue
        agreement = counts.count(usual) / len(counts)
        score = agreement * 1000 + usual
        if score > best_score:
            best, best_score = d, score
    return best


def _widest_row(raw: bytes, sample: str, delimiter: str) -> int:
    """The most cells any line of the file could hold.

    Counted over the whole file, not a sample: a table whose wide rows start on line 50,000
    must not lose them. Delimiters inside quotes are counted too, which can only overestimate,
    and columns that turn out empty are dropped later.
    """
    try:
        lines = pl.read_csv(
            io.BytesIO(raw),
            has_header=False,
            separator="\x1f",
            quote_char=None,
            schema={"line": pl.String},
            truncate_ragged_lines=True,
            encoding="utf8",
        )
        most = lines.select(pl.col("line").str.count_matches(delimiter, literal=True).max()).item()
    except Exception:
        return _widest_line(sample, delimiter)
    return max(int(most or 0) + 1, 1)


def _widest_line(sample: str, delimiter: str) -> int:
    lines = sample.splitlines()
    if len(lines) > 1 and len(sample) >= _SAMPLE_BYTES - 4:
        lines = lines[:-1]  # the sample may have cut the last line short
    try:
        return max((len(row) for row in csv.reader(lines, delimiter=delimiter)), default=1)
    except csv.Error:
        return max((ln.count(delimiter) + 1 for ln in lines), default=1)


# -- Excel -------------------------------------------------------------------------------------


def _read_excel(source: str | Path | bytes, sheet: str | int | None) -> tuple[pl.DataFrame, list[str], str]:
    import fastexcel

    try:
        book = fastexcel.read_excel(source if isinstance(source, bytes) else str(source))
    except Exception as exc:
        raise ReadError(
            "the file could not be opened as a spreadsheet; it may be damaged, password-protected "
            "or not a real Excel file"
        ) from exc
    sheets = list(book.sheet_names)
    if not sheets:
        raise ReadError("the workbook has no sheets")
    if sheet is None:
        index = 0
    elif isinstance(sheet, bool):
        raise ReadError("the sheet must be a name or a number")
    elif isinstance(sheet, int):
        index = sheet
    elif sheet in sheets:
        index = sheets.index(sheet)
    else:
        raise ReadError(f"there is no sheet named {sheet!r}; the workbook has {', '.join(sheets)}")
    if not 0 <= index < len(sheets):
        raise ReadError(f"there is no sheet number {index}; the workbook has {len(sheets)}")
    try:
        grid = book.load_sheet(index, header_row=None, dtypes="string").to_polars()
    except Exception as exc:
        # fastexcel refuses a sheet with no cells at all
        if "empty" in str(exc).lower() or "no column" in str(exc).lower():
            return pl.DataFrame(), sheets, sheets[index]
        raise ReadError(f"sheet {sheets[index]!r} could not be read") from exc
    return grid, sheets, sheets[index]


def list_sheets(source: str | Path | bytes) -> list[str]:
    import fastexcel

    return list(fastexcel.read_excel(source if isinstance(source, bytes) else str(source)).sheet_names)


def _drop_empty_columns(grid: pl.DataFrame) -> pl.DataFrame:
    if grid.width == 0:
        return grid
    grid = grid.select(pl.all().cast(pl.String))
    filled = grid.select((pl.all().is_not_null() & (pl.all().str.strip_chars() != "")).any()).row(0)
    keep = [c for c, has in zip(grid.columns, filled, strict=True) if has]
    # keep empty columns that sit between filled ones: dropping them would shift nothing visible,
    # but a trailing run of empty columns is only spreadsheet padding
    if not keep:
        return grid.select([])
    last = grid.columns.index(keep[-1])
    return grid.select(grid.columns[: last + 1])
