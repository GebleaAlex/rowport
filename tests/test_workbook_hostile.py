"""Workbooks written by hand to get past the measuring that protects the spreadsheet reader.

The reader allocates a grid for the range a sheet spans, so a sheet that looks small to the
measuring but large to the reader takes the server down with a file of a kilobyte. Each case
says the same thing in a different XML spelling. The rule tested is not "this spelling is
recognised" but: whatever is let through, the reader finds no more than the limits allow.
"""

from __future__ import annotations

import io
import zipfile

import fastexcel
import polars as pl
import pytest
import xlsxwriter

from rowport import read_table, workbook
from rowport.errors import ReadError
from rowport.workbook import inspect_xlsx

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONSHIPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
XML = '<?xml version="1.0" encoding="UTF-8"?>'
TYPES = (
    f'{XML}<Types xmlns="{PACKAGE}/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)
ROOT = (
    f'{XML}<Relationships xmlns="{PACKAGE}/relationships">'
    f'<Relationship Id="rId1" Type="{RELATIONSHIPS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
)
NAMESPACES = f'xmlns="{MAIN}" xmlns:r="{RELATIONSHIPS}"'
BOOK = f'{XML}<workbook {NAMESPACES}><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'
LINKS = (
    f'{XML}<Relationships xmlns="{PACKAGE}/relationships">'
    f'<Relationship Id="rId1" Type="{RELATIONSHIPS}/worksheet" Target="worksheets/sheet1.xml"/>'
    f'<Relationship Id="rId2" Type="{RELATIONSHIPS}/sharedStrings" Target="sharedStrings.xml"/></Relationships>'
)
HEAD = f"{XML}<worksheet {NAMESPACES}><sheetData>"
TAIL = "</sheetData></worksheet>"
FIRST = '<row r="1"><c r="A1"><v>1</v></c></row>'
FAR = '<row r="3000"><c r="Z3000"><v>2</v></c></row>'
MAX_CELLS, MAX_BYTES = 1000, 600_000


def book(
    sheet: str | bytes,
    *,
    workbook: str = BOOK,
    links: str = LINKS,
    shared: str | None = None,
    sheet_path: str = "xl/worksheets/sheet1.xml",
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", TYPES)
        archive.writestr("_rels/.rels", ROOT)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", links)
        if shared is not None:
            archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr(sheet_path, sheet)
    return buffer.getvalue()


def far(cell: str) -> bytes:
    """A sheet with a value in A1 and ``cell`` somewhere in row 3000: 78,000 cells of grid."""
    return book(f'{HEAD}{FIRST}<row r="3000">{cell}</row>{TAIL}')


def texts(*items: str) -> str:
    return f'{XML}<sst xmlns="{MAIN}">{"".join(items)}</sst>'


LONG, SHORT = "<si><t>" + "x" * 5000 + "</t></si>", "<si><t>a</t></si>"
POINTING = "".join(f'<row r="{i}"><c r="A{i}" t="s"><v>1</v></c></row>' for i in range(1, 301))
PREFIXED = (
    f'{XML}<x.y:worksheet xmlns:x.y="{MAIN}"><x.y:sheetData>'
    '<x.y:row r="1"><x.y:c r="A1"><x.y:v>1</x.y:v></x.y:c></x.y:row>'
    '<x.y:row r="3000"><x.y:c r="Z3000"><x.y:v>2</x.y:v></x.y:c></x.y:row>'
    "</x.y:sheetData></x.y:worksheet>"
)
ONE = "<c><v>1</v></c>"

HOSTILE = {
    # one far cell, spelt every way a parser accepts
    "plain": far('<c r="Z3000"><v>2</v></c>'),
    "formula before the value": far('<c r="Z3000"><f>1+1</f><v>2</v></c>'),
    "text formula": far('<c r="Z3000" t="str"><f>"a"</f><v>a</v></c>'),
    "single quotes": far("<c r='Z3000'><v>2</v></c>"),
    "lower case": far('<c r="z3000"><v>2</v></c>'),
    "text before the value": far('<c r="Z3000">x<v>2</v></c>'),
    "comment before the value": far('<c r="Z3000"><!-- x --><v>2</v></c>'),
    "greater-than in an attribute": far('<c r="Z3000" a="x>y"><v>2</v></c>'),
    "newlines in the tag": far('<c\nr="Z3000"\n><v>2</v></c>'),
    "another attribute ending in r": far('<c a:r="A1" r="Z3000"><v>2</v></c>'),
    "position given twice": far('<c r="A1" r="Z3000"><v>2</v></c>'),
    "position as a character entity": far('<c r="&#90;3000"><v>2</v></c>'),
    "prefixed elements": book(PREFIXED),
    # cells that leave their position out take it from the row and from the cell before
    "no position, the row says 3000": far(ONE * 26),
    "no position, after a placed cell": far(f'<c r="Y3000"><v>1</v></c>{ONE}'),
    "no position, 40 rows of 30": book(f"{HEAD}{('<row>' + ONE * 30 + '</row>') * 40}{TAIL}"),
    "no position, a row end inside an attribute": book(
        f'{HEAD}<row>{ONE * 600}<x a="</row><row>"/>{ONE * 600}</row>{TAIL}'
    ),
    "no position, a row end inside a comment": book(
        f"{HEAD}<row>{ONE * 600}<!-- </row><row> -->{ONE * 600}</row>{TAIL}"
    ),
    # which part is the sheet
    "sheet listed with single quotes": book(HEAD + FIRST + FAR + TAIL, workbook=BOOK.replace('"', "'")),
    "relationship with single quotes": book(HEAD + FIRST + FAR + TAIL, links=LINKS.replace('"', "'")),
    "sheet stored under a picture's name": book(
        HEAD + FIRST + FAR + TAIL,
        links=LINKS.replace("worksheets/sheet1.xml", "media/image1.png"),
        sheet_path="xl/media/image1.png",
    ),
    # one long text, stored once, pointed at by many cells
    "shared text": book(HEAD + POINTING + TAIL, shared=texts(SHORT, LONG)),
    "shared text, a comment shifts the entries": book(
        HEAD + POINTING + TAIL, shared=texts(f"<!-- {SHORT} -->", LONG, SHORT)
    ),
    "shared text, after a formula": book(
        HEAD + POINTING.replace("<v>1</v>", "<f>1</f><v>1</v>") + TAIL, shared=texts(SHORT, LONG)
    ),
    "shared text, type in single quotes": book(
        HEAD + POINTING.replace('t="s"', "t='s'") + TAIL, shared=texts(SHORT, LONG)
    ),
    "shared text, index with spaces": book(
        HEAD + POINTING.replace("<v>1</v>", "<v> 1 </v>") + TAIL, shared=texts(SHORT, LONG)
    ),
}


def what_the_reader_finds(data: bytes) -> tuple[int, int, int]:
    """Rows, columns and characters of text the spreadsheet library produces, or zeros when it gives up."""
    try:
        frame = fastexcel.read_excel(data).load_sheet(0, header_row=None).to_polars()
    except Exception:
        return 0, 0, 0
    text = sum(len(str(value)) for column in frame.iter_columns() for value in column if value is not None)
    return frame.height, frame.width, text


@pytest.mark.parametrize("case", HOSTILE)
def test_nothing_gets_through_that_the_reader_would_expand_beyond_the_limits(case: str) -> None:
    data = HOSTILE[case]
    height, width, text = what_the_reader_finds(data)
    try:
        shapes = inspect_xlsx(data, max_unpacked_bytes=MAX_BYTES, max_cells=MAX_CELLS)
    except ReadError:
        return
    assert height * width <= MAX_CELLS and text <= MAX_BYTES, f"let through: the reader makes {height}x{width}"
    if "S" in shapes and height:
        shape = shapes["S"]
        assert shape.last_row - shape.first_row + 1 >= height
        assert shape.last_column - shape.first_column + 1 >= width


def test_the_cases_are_real_threats_and_not_just_refused_for_being_odd() -> None:
    """Most of them are read by the library exactly as intended: the measuring is what stops them."""
    expanded = [
        case
        for case, data in HOSTILE.items()
        if (lambda h, w, t: h * w > MAX_CELLS or t > MAX_BYTES)(*what_the_reader_finds(data))
    ]
    assert len(expanded) >= 18, expanded


def test_ordinary_ways_of_writing_a_sheet_are_measured_exactly() -> None:
    def shape(sheet: str) -> tuple[int, int, int, int, int]:
        found = inspect_xlsx(book(sheet), max_unpacked_bytes=MAX_BYTES, max_cells=MAX_CELLS)["S"]
        return found.first_row, found.last_row, found.first_column, found.last_column, found.first_value_row

    two = '<row r="2"><c r="A2"><v>2</v></c><c r="B2"><v>3</v></c></row>'
    assert shape(HEAD + FIRST + two + TAIL) == (1, 2, 1, 2, 1)
    # formatting far from the table is not data, and neither is what <dimension> claims
    assert shape(f'{HEAD}{FIRST}<row r="3000"><c r="Z3000" s="1"/></row>{TAIL}') == (1, 1, 1, 1, 1)
    assert shape(HEAD.replace("<sheetData>", '<dimension ref="A1:XFD1048576"/><sheetData>') + FIRST + TAIL)[:4] == (
        1,
        1,
        1,
        1,
    )
    # a formula with its last result, and an inline text
    formula = (
        '<row r="5"><c r="B5"><f>SUM(A1:A4)</f><v>10</v></c><c r="C5" t="inlineStr"><is><t>total</t></is></c></row>'
    )
    assert shape(HEAD + formula + TAIL) == (5, 5, 2, 3, 5)
    # a sheet that numbers nothing is read left to right, top to bottom
    assert shape(f"{HEAD}{('<row>' + ONE * 2 + '</row>') * 3}{TAIL}") == (1, 3, 1, 2, 1)
    for sheet in (HEAD + FIRST + two + TAIL, f"{HEAD}{('<row>' + ONE * 2 + '</row>') * 3}{TAIL}"):
        table = read_table(book(sheet), filename="x.xlsx", header_row=None, max_cells=MAX_CELLS)
        assert table.height in (2, 3)


def test_a_file_written_row_by_row_with_inline_text_is_read_with_its_row_numbers() -> None:
    buffer = io.BytesIO()
    with xlsxwriter.Workbook(buffer, {"constant_memory": True}) as out:  # texts go into the sheet itself
        sheet = out.add_worksheet()
        sheet.write_row(3, 1, ["Name", "Amount"])
        sheet.write_row(4, 1, ["Ana, \"the\" <first> & 'only'", 12.5])
        sheet.write_formula(5, 2, "=SUM(C5:C5)", None, 12.5)
    table = read_table(buffer.getvalue(), filename="rows.xlsx", max_cells=MAX_CELLS)
    assert table.headers == ["Name", "Amount"]
    assert table.first_row_number == 5  # the line in Excel on which the first data row sits


def test_a_large_sheet_cut_into_pieces_measures_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = pl.DataFrame({"a": [f"name {i}" for i in range(120_000)], "b": range(120_000), "c": ["x"] * 120_000})
    buffer = io.BytesIO()
    frame.write_excel(buffer)
    data = buffer.getvalue()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.getinfo("xl/worksheets/sheet1.xml").file_size > 3 * 2_000_000
    monkeypatch.setattr(workbook, "_PIECE", 2_000_000)
    assert len(workbook._pieces(zipfile.ZipFile(io.BytesIO(data)).read("xl/worksheets/sheet1.xml"))) > 1
    in_pieces = inspect_xlsx(data, max_unpacked_bytes=10**9, max_cells=10**9)
    monkeypatch.setattr(workbook, "_PIECE", 10**12)
    whole = inspect_xlsx(data, max_unpacked_bytes=10**9, max_cells=10**9)
    assert in_pieces == whole
    shape = next(iter(whole.values()))
    assert (shape.first_row, shape.last_row, shape.first_column, shape.last_column) == (1, 120_001, 1, 3)
    # and the budget is spent the same: the text every cell points at is counted once per cell
    for limit, refused in ((3_000_000, True), (10**9, False)):
        for piece in (2_000_000, 10**12):
            monkeypatch.setattr(workbook, "_PIECE", piece)
            if refused:
                with pytest.raises(ReadError, match="unpacks to more than"):
                    inspect_xlsx(data, max_unpacked_bytes=limit)
            else:
                inspect_xlsx(data, max_unpacked_bytes=limit)
