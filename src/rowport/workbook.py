"""Look inside an ``.xlsx`` before the spreadsheet library does.

The library that reads workbooks builds a full grid for the range a sheet uses, and trusts what
the file says about itself. Three small files can each ask it for gigabytes:

* a value in ``A1`` and another in ``XFD1048576``: seventeen billion cells of grid;
* one long text stored once and referenced by a million cells;
* a zip whose directory declares 900 bytes for an entry that unpacks to 19 MB.

So the archive is unpacked here first, counting the bytes that really come out, and the range and
the referenced text of every part are measured. Only a workbook that fits the limits is passed on.
The same pass finds the row a sheet's data starts on, which the library does not report.

The measure is an upper bound, never an estimate. XML can say one thing in many ways (a formula
before the value, single quotes, a prefix on every tag, a cell that leaves its position out), and a
check that knew only the usual spelling would be walked around by a file that uses another. So:

* every tag that opens a cell or a row is counted the loose way (anything a parser could take for
  one) and parsed the strict way (the plain spelling spreadsheet programs write). If the two counts
  differ, some cell is written in a way this module does not fully understand, and the workbook is
  refused rather than guessed at;
* every cell that is not explicitly empty counts as holding a value, whatever follows its tag;
* every part of the archive is measured, not only the ones the workbook lists as sheets.
"""

from __future__ import annotations

import html
import io
import itertools
import os
import posixpath
import re
import struct
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import polars as pl

from .errors import ReadError

_MAX_ENTRIES = 10_000
_DAMAGED = (
    "the file could not be opened as a spreadsheet; it may be damaged, password-protected or not a real Excel file"
)
_ODD = (
    "the workbook is written in a way spreadsheet programs do not write, so its size cannot be checked; "
    "open it in Excel or LibreOffice and save it again as .xlsx"
)
_WS = r"[ \t\r\n]"
_PREFIX = r"""(?:[^\s<>/!?"'=:]+:)?"""  # an optional namespace prefix: the reader goes by the name after it
_PLAIN = r"[A-Za-z0-9_.:$\-]*"  # every attribute value a cell or a row has in a real workbook
_ATTRIBUTES = rf"""(?:{_WS}+[A-Za-z_][A-Za-z0-9_.:\-]*{_WS}*={_WS}*(?:"{_PLAIN}"|'{_PLAIN}'))*{_WS}*"""
_HEAD = rf"<{_PREFIX}(?:c|row){_ATTRIBUTES}/?>"
# what follows a cell's tag when it holds a value, as programs write it: an optional formula, then
# <v> or an inline string. Used for the row numbers shown to people and for shared texts, not for limits.
_FORMULA = rf"(?:{_WS}*<{_PREFIX}f\b[^<>]*(?:/>|>[^<]*</{_PREFIX}f{_WS}*>))?"
_VALUE = rf"{_WS}*<{_PREFIX}(?:v>(?:[0-9]{{1,10}}<|[^<])|is[\s/>])"
_TAG = rf"{_HEAD}(?:{_FORMULA}{_VALUE})?"
_ANY_START = rf"<{_PREFIX}(?:c|row)[\s/>]"  # anything a parser could read as the start of a cell or a row
_ANY_START_BYTES = re.compile(_ANY_START.encode())
_EVERY_TAG = r"""<(?:[^<>"']|"[^"]*"|'[^']*')*>"""  # a tag as a reader delimits it: quotes may hold a >
_NAMED = rf"{_WS}r{_WS}*="
_REFERENCE = rf"""{_WS}r{_WS}*={_WS}*["']({_PLAIN})["']"""
_IS_SHARED = rf"""{_WS}t{_WS}*={_WS}*["']s["']"""
_CELL_REFERENCE = r"^[A-Za-z]{1,3}[0-9]{1,7}$"
_ROW_REFERENCE = r"^[0-9]{1,7}$"
_ROW_END = re.compile(rb"""</(?:[^\s<>/!?"'=:]+:)?row[ \t\r\n]*>""")
_SHARED_TEXT = rf"(?s)<{_PREFIX}si\b.*?</{_PREFIX}si{_WS}*>|<{_PREFIX}si{_WS}*/>"
_SHARED_START = rf"<{_PREFIX}si[\s/>]"
_PIECE = 4_000_000  # bytes of sheet below which cutting it up to use several cores is not worth it


@dataclass(frozen=True, slots=True)
class SheetShape:
    """The range a sheet makes the reader allocate. Rows and columns are 1-based, as in the spreadsheet.

    ``first_value_row`` is the row the reader's table starts on, for the row numbers shown to people.
    """

    first_row: int = 1
    last_row: int = 0
    first_column: int = 1
    last_column: int = 0
    first_value_row: int = 1

    @property
    def cells(self) -> int:
        return max(0, self.last_row - self.first_row + 1) * max(0, self.last_column - self.first_column + 1)


def archive_kind(source: str | Path | bytes) -> str:
    """What a zip-based spreadsheet really is, whatever it is named: ``xlsx``, ``xlsb``, ``ods`` or ``other``."""
    handle = _open(source)
    try:
        with zipfile.ZipFile(handle) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ReadError(_DAMAGED) from exc
    finally:
        handle.close()  # also when the archive is refused: the caller may want to delete the file
    if "xl/workbook.xml" in names:
        return "xlsx"
    if "xl/workbook.bin" in names:
        return "xlsb"
    if "content.xml" in names and "mimetype" in names:
        return "ods"
    return "other"


def inspect_xlsx(
    source: str | Path | bytes, *, max_unpacked_bytes: int | None = None, max_cells: int | None = None
) -> dict[str, SheetShape]:
    """Measure every part of an ``.xlsx`` or ``.xlsm`` and refuse the workbook if it breaks a limit.

    Returns the shape of each sheet by name. Raises :class:`ReadError` when the archive unpacks to
    more than ``max_unpacked_bytes`` (counting real bytes and the text its cells reference), when
    the range a part spans holds more than ``max_cells`` cells, or when its cells are written in
    a way that cannot be measured with certainty.
    """
    budget = _Budget(max_unpacked_bytes)
    handle = _open(source)
    try:
        with zipfile.ZipFile(handle) as archive:
            entries = archive.infolist()
            if len(entries) > _MAX_ENTRIES:
                raise ReadError(f"the workbook has {len(entries):,} parts; a real one has a few dozen")
            by_name = {entry.filename: entry for entry in entries}
            if "xl/workbook.xml" not in by_name:
                raise ReadError(_DAMAGED)
            unpacked: dict[int, bytes] = {}  # by position in the file: parts already unpacked, and paid for

            def part(entry: zipfile.ZipInfo) -> bytes:
                if entry.header_offset not in unpacked:
                    unpacked[entry.header_offset] = _inflate(handle, entry, budget)
                return unpacked[entry.header_offset]

            workbook = part(by_name["xl/workbook.xml"])
            relations = part(by_name["xl/_rels/workbook.xml.rels"]) if "xl/_rels/workbook.xml.rels" in by_name else b""
            shared = by_name.get(_shared_strings_path(relations))
            lengths = _text_lengths(part(shared)) if shared is not None else None
            names: dict[str, list[str]] = {}
            for name, path in _sheet_paths(workbook, relations).items():
                names.setdefault(path, []).append(name)
            shapes: dict[str, SheetShape] = {}
            for entry in entries:
                # every part, not only those listed as sheets: which part the reader opens for a
                # sheet is decided by text this module would have to read exactly as the reader does
                data = part(entry)
                del unpacked[entry.header_offset]
                label = names[entry.filename][0] if entry.filename in names else entry.filename
                shape = _measure(data, label, lengths, budget, max_cells)
                for name in names.get(entry.filename, ()):
                    shapes[name] = shape
            return shapes
    except (zipfile.BadZipFile, zlib.error, struct.error, OSError, UnicodeError) as exc:
        raise ReadError(_DAMAGED) from exc
    finally:
        handle.close()


# -- the archive -------------------------------------------------------------------------------


class _Budget:
    """Bytes the workbook may turn into, spent as they are produced rather than as the file declares."""

    def __init__(self, limit: int | None) -> None:
        self.limit, self.spent = limit, 0

    def spend(self, count: int) -> None:
        self.spent += count
        if self.limit is not None and self.spent > self.limit:
            raise ReadError(f"the workbook unpacks to more than {self.limit / 1e6:,.0f} MB, the limit for one file")


def _open(source: str | Path | bytes) -> BinaryIO:
    return io.BytesIO(source) if isinstance(source, bytes) else Path(source).open("rb")


def _inflate(handle: BinaryIO, entry: zipfile.ZipInfo, budget: _Budget) -> bytes:
    """Unpack one entry by hand, so the size that counts is what comes out, not what the directory says."""
    if entry.flag_bits & 0x1:
        raise ReadError("the workbook is password-protected; remove the password and try again")
    handle.seek(entry.header_offset)
    header = handle.read(30)
    if len(header) < 30 or header[:4] != b"PK\x03\x04":
        raise ReadError(_DAMAGED)
    name_length, extra_length = struct.unpack("<HH", header[26:30])
    handle.seek(entry.header_offset + 30 + name_length + extra_length)
    remaining = entry.compress_size
    out = bytearray()
    if entry.compress_type == zipfile.ZIP_STORED:
        while remaining > 0 and (chunk := handle.read(min(1 << 20, remaining))):
            remaining -= len(chunk)
            budget.spend(len(chunk))
            out += chunk
    elif entry.compress_type == zipfile.ZIP_DEFLATED:
        inflater = zlib.decompressobj(-15)
        while remaining > 0 and not inflater.eof and (data := handle.read(min(1 << 16, remaining))):
            remaining -= len(data)
            while data and not inflater.eof:
                piece = inflater.decompress(data, 1 << 20)  # at most 1 MB out per call, however small the input
                budget.spend(len(piece))
                out += piece
                data = inflater.unconsumed_tail
        piece = inflater.flush()
        budget.spend(len(piece))
        out += piece
    else:
        raise ReadError("the workbook is packed in a way this reader does not accept; save it again from Excel")
    return bytes(out)


# -- the parts ---------------------------------------------------------------------------------


def _attribute(tag: bytes, name: bytes) -> str | None:
    found = re.search(rb"(?:^|\s)" + name + rb'\s*=\s*"([^"]*)"', tag)
    return html.unescape(found.group(1).decode("utf-8", "replace")) if found else None


def _relations(relations: bytes) -> dict[str, tuple[str, str]]:
    """Relationship id -> (type, path inside the archive)."""
    out: dict[str, tuple[str, str]] = {}
    for tag in re.findall(rb"<(?:\w+:)?Relationship\b[^>]*>", relations):
        identifier, target = _attribute(tag, b"Id"), _attribute(tag, b"Target")
        if identifier and target:
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            out[identifier] = (_attribute(tag, b"Type") or "", path)
    return out


def _sheet_paths(workbook: bytes, relations: bytes) -> dict[str, str]:
    """Sheet name -> path of its XML, in workbook order. Only used to name what was measured."""
    targets = _relations(relations)
    paths: dict[str, str] = {}
    for tag in re.findall(rb"<(?:\w+:)?sheet\b[^>]*>", workbook):
        name = _attribute(tag, b"name")
        reference = re.search(rb'\b\w+:id\s*=\s*"([^"]*)"', tag)
        if name is None or reference is None:
            continue
        target = targets.get(reference.group(1).decode("utf-8", "replace"))
        if target is not None:
            paths[name] = target[1]
    return paths


def _shared_strings_path(relations: bytes) -> str:
    for kind, path in _relations(relations).values():
        if kind.endswith("/sharedStrings"):
            return path
    return "xl/sharedStrings.xml"


def _text_lengths(shared: bytes) -> pl.Series:
    """The size of each shared text, in the order cells refer to them.

    The order is everything: counted one off, a cell pointing at a huge text would be charged for
    its small neighbour. A comment or a CDATA section can hold text that looks like an entry, so a
    part that has either, or whose entries do not add up, is refused.
    """
    text = pl.Series([shared.decode("utf-8", "replace")])
    items = text.str.extract_all(_SHARED_TEXT).explode().drop_nulls()
    if b"<!" in shared or items.len() != int(text.str.count_matches(_SHARED_START).item()):
        raise ReadError(_ODD)
    return items.str.len_bytes().cast(pl.UInt64)


# -- one part ----------------------------------------------------------------------------------


@dataclass(slots=True)
class _Found:
    """What one piece of a sheet holds."""

    rows: tuple[int, int] | None = None  # lowest and highest row of the cells that say where they are
    columns: tuple[int, int] | None = None
    value_row: int | None = None  # lowest row of a cell that visibly holds a value
    unplaced: int = 0  # cells that leave their position out
    text: int = 0  # bytes of shared text the cells refer to


def _measure(part: bytes, name: str, lengths: pl.Series | None, budget: _Budget, max_cells: int | None) -> SheetShape:
    if _ANY_START_BYTES.search(part) is None:
        return SheetShape()  # neither rows nor cells: not a sheet, or an empty one
    pieces = _pieces(part)
    if len(pieces) == 1:
        found = [_scan(pieces[0], lengths)]
    else:
        with ThreadPoolExecutor(max_workers=len(pieces)) as pool:
            found = list(pool.map(lambda piece: _scan(piece, lengths), pieces))
    del pieces
    budget.spend(sum(f.text for f in found))  # every cell pointing at a shared text gets its own copy
    rows = [f.rows for f in found if f.rows is not None]
    columns = [f.columns for f in found if f.columns is not None]
    if any(f.unplaced for f in found):
        shape = _unplaced_shape(part)
    elif not rows or not columns:
        return SheetShape()
    else:
        first_row = min(low for low, _ in rows)
        value_rows = [f.value_row for f in found if f.value_row is not None]
        shape = SheetShape(
            first_row,
            max(high for _, high in rows),
            min(low for low, _ in columns),
            max(high for _, high in columns),
            min(value_rows, default=first_row),
        )
    if max_cells is not None and shape.cells > max_cells:
        raise ReadError(
            f"sheet {name!r} spans {shape.last_row - shape.first_row + 1:,} rows by "
            f"{shape.last_column - shape.first_column + 1:,} columns ({shape.cells:,} cells); the limit is "
            f"{max_cells:,}. A stray value far from the table usually causes this: delete the empty rows and "
            "columns after the data and save the file again"
        )
    return shape


def _pieces(part: bytes) -> list[memoryview]:
    """The part cut after the ends of rows, so its pieces can be read on several cores.

    A cut never falls inside a tag that opens a cell or a row: those cannot contain ``</row>``.
    """
    whole = memoryview(part)
    count = min(len(part) // _PIECE, os.cpu_count() or 1, 8)
    if count < 2:
        return [whole]
    cuts = [0]
    for index in range(1, count):
        end = _ROW_END.search(part, max(index * (len(part) // count), cuts[-1]))
        if end is None:
            break
        if end.end() > cuts[-1]:
            cuts.append(end.end())
    cuts.append(len(part))
    return [whole[low:high] for low, high in itertools.pairwise(cuts) if high > low]


def _tags(text: pl.Series, pattern: str) -> pl.Series:
    """Every tag that opens a cell or a row, or a refusal when one of them is not plainly written."""
    tags = text.str.extract_all(pattern).explode().drop_nulls()
    if pattern == _EVERY_TAG:
        tags = tags.filter(tags.str.contains(f"^{_ANY_START}"))
        plain = bool(tags.str.contains(f"^{_HEAD}$").all())
    else:
        plain = True
    if not plain or tags.len() != int(text.str.count_matches(_ANY_START).item()):
        raise ReadError(_ODD)
    return tags


def _described(tags: pl.Series) -> pl.DataFrame:
    """What each tag says: row or cell, explicitly empty or not, and its position if it gives one."""
    tag = pl.col("tag")
    head = tag.str.extract(r"^([^>]*>)", 1)
    reference = head.str.extract(_REFERENCE, 1)
    frame = (
        pl.DataFrame({"tag": tags}, schema={"tag": pl.String})
        .lazy()
        .select(
            is_row=head.str.contains(f"^<{_PREFIX}row"),
            closed=head.str.ends_with("/>"),
            named=head.str.count_matches(_NAMED),
            reference=reference,
            shared=head.str.contains(_IS_SHARED),
            valued=tag.str.len_bytes() > head.str.len_bytes(),
            index=tag.str.extract(r"v>([0-9]{1,10})<$", 1).cast(pl.UInt64, strict=False),
        )
        .collect()
    )
    is_row, given = pl.col("is_row"), pl.col("reference").is_not_null()
    wrong = (
        (pl.col("named") > 1)  # the position given twice: which one the reader takes is its own business
        | (is_row & given & ~pl.col("reference").str.contains(_ROW_REFERENCE))
        | (~is_row & given & ~pl.col("reference").str.contains(_CELL_REFERENCE))
    )
    if frame.select(wrong.any()).item():
        raise ReadError(_ODD)
    letters = pl.col("reference").str.extract(r"^([A-Za-z]+)", 1).str.to_uppercase()
    cells = frame.filter(~is_row & given).select(letters.unique()).to_series().to_list()
    numbers = {word: _column_number(word) for word in cells}
    return frame.with_columns(
        row=pl.col("reference").str.extract(r"([0-9]+)$", 1).cast(pl.Int64, strict=False),
        column=pl.when(~is_row).then(letters.replace_strict(numbers, default=None, return_dtype=pl.Int64)),
    )


def _scan(piece: memoryview, lengths: pl.Series | None) -> _Found:
    text = pl.Series([str(piece, "utf-8", "replace")])
    frame = _described(_tags(text, _TAG))
    del text
    cells = frame.filter(~pl.col("is_row") & ~pl.col("closed"))  # a cell written <c .../> holds nothing
    placed = cells.filter(pl.col("reference").is_not_null())
    found = _Found(unplaced=cells.height - placed.height)
    if placed.height:
        low, high, left, right, value_row = placed.select(
            pl.col("row").min().alias("low"),
            pl.col("row").max().alias("high"),
            pl.col("column").min().alias("left"),
            pl.col("column").max().alias("right"),
            pl.col("row").filter(pl.col("valued")).min().alias("value_row"),
        ).row(0)
        found.rows, found.columns, found.value_row = (low, high), (left, right), value_row
    if lengths is not None and lengths.len():
        index = cells.filter(pl.col("shared")).get_column("index")
        known = index.drop_nulls()
        known = known.filter(known < lengths.len())
        # a cell whose index is not written the usual way is charged for the longest text there is
        found.text = int(lengths.gather(known.cast(pl.UInt32)).sum()) + index.null_count() * int(lengths.max())  # type: ignore[arg-type]
    return found


def _unplaced_shape(part: bytes) -> SheetShape:
    """The range of a sheet in which some cells do not say where they are.

    Such a cell sits one column after the cell before it, in the row the reader has reached. That
    takes the tags in order and the row each belongs to, so the sheet is read tag by tag, as the
    reader delimits them. Comments and CDATA sections can hold text that looks like tags; a sheet
    that has them cannot be read this way and is refused.
    """
    if b"<!" in part or part.count(b"<?") > 1:
        raise ReadError(_ODD)
    frame = _described(_tags(pl.Series([part.decode("utf-8", "replace")]), _EVERY_TAG))
    frame = frame.with_columns(group=(pl.col("is_row") & ~pl.col("closed")).cum_sum())
    rows, cells = frame.filter(pl.col("is_row")), frame.filter(~pl.col("is_row"))
    # within a row no cell is further right than the furthest position given plus the cells in it
    reach = cells.group_by("group").agg((pl.col("column").max().fill_null(0) + pl.len()).alias("reach"))
    numbered = rows.get_column("row").drop_nulls()
    unnumbered = rows.height - numbered.len()
    cell_rows = cells.get_column("row").drop_nulls()
    # a row without a number is the one after the row before it, so no row is further down than this
    last_row = max(int(cell_rows.max() or 0), int(numbered.max() or 0) + unnumbered, 1)  # type: ignore[arg-type]
    starts = [int(low) for low in (cell_rows.min(), numbered.min()) if low is not None]  # type: ignore[arg-type]
    if unnumbered or not rows.height:
        starts.append(1)
    first_row = min(starts)
    return SheetShape(first_row, last_row, 1, max(int(reach.get_column("reach").max() or 0), 1), first_row)  # type: ignore[arg-type]


def _column_number(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + (ord(letter) - 64)
    return number
