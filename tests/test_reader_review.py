"""Files an independent review used to break the reader, and workbooks built to exhaust memory."""

from __future__ import annotations

import datetime as dt
import io
import struct
import time
import zipfile
from collections.abc import Callable

import openpyxl
import pytest

from rowport import Field, ReadError, Schema, check, read_table
from rowport.workbook import inspect_xlsx


def workbook(build: Callable[[openpyxl.Workbook], None]) -> bytes:
    book = openpyxl.Workbook()
    build(book)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


# -- which row is the header -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "header_row", "headers", "rows"),
    [
        (b"Name,Email,Email\nAna,a@x.co,a2@x.co\nBob,b@x.co,b2@x.co\n", 0, ["Name", "Email", "Email"], 2),
        (b"Product,2022,2023\nA,1,2\nB,3,4\nC,n/a,none\nD,5,6\n", 0, ["Product", "2022", "2023"], 4),
        (b"name,amount,2024\n,1.5,x\nStefan,abc,y\n", 0, ["name", "amount", "2024"], 2),
        (b"Customer export\nName,City\nAna,Cluj\nBob,Iasi\n", 1, ["Name", "City"], 2),
        (b"Report\n\nExported 2024-01-01,by admin\nid,name,email,city,amount\n1,Ana,a@x.co,Cluj,5\n", 3, None, 1),
        (b"id,name\n1,Ana\n2,Bob\n", 0, ["id", "name"], 2),
        (b"1,2\n3,4\n", 0, ["1", "2"], 1),  # no way to know there is no header; the user can say so
    ],
)
def test_the_header_is_the_first_row_as_wide_as_the_table(
    content: bytes, header_row: int, headers: list[str] | None, rows: int
) -> None:
    table = read_table(content, filename="x.csv")
    assert (table.header_row, table.height) == (header_row, rows)
    if headers is not None:
        assert table.headers == headers


def test_a_header_with_a_blank_name_over_text_only_data_stays_the_header() -> None:
    table = read_table(b"name,,city\nAna,x,Cluj\nBob,y,Iasi\n", filename="x.csv")
    assert (table.header_row, table.headers, table.height) == (0, ["name", "Column 2", "city"], 2)


# -- workbooks built to exhaust memory ---------------------------------------------------------


def test_a_value_far_from_the_table_is_refused_before_the_sheet_is_expanded() -> None:
    def sparse(book: openpyxl.Workbook) -> None:
        sheet = book.active
        sheet["A1"], sheet["A2"] = "name", "Ana"
        sheet["XFD1048576"] = "x"  # the last cell of the last row: a grid of seventeen billion cells

    data = workbook(sparse)
    assert len(data) < 10_000
    started = time.perf_counter()
    with pytest.raises(ReadError, match="spans 1,048,576 rows by 16,384 columns"):
        read_table(data, filename="sparse.xlsx", max_cells=50_000_000)
    assert time.perf_counter() - started < 5


def test_a_coloured_but_empty_cell_far_away_is_not_data() -> None:
    def styled(book: openpyxl.Workbook) -> None:
        sheet = book.active
        sheet["A1"], sheet["A2"] = "name", "Ana"
        sheet["CV400000"].fill = openpyxl.styles.PatternFill("solid", fgColor="FFFF00")

    table = read_table(workbook(styled), filename="styled.xlsx", max_cells=1000)
    assert (table.headers, table.height) == (["name"], 1)


def test_one_long_text_referenced_by_many_cells_is_counted_for_what_it_becomes() -> None:
    def repeated(book: openpyxl.Workbook) -> None:
        sheet = book.active
        long_text = "x" * 30_000
        for _ in range(2000):
            sheet.append([long_text, long_text])  # stored once in the file, 120 MB once read

    data = workbook(repeated)
    assert len(data) < 200_000
    with pytest.raises(ReadError, match="unpacks to more than 50 MB"):
        read_table(data, filename="repeated.xlsx", max_unpacked_bytes=50_000_000)
    assert read_table(data, filename="repeated.xlsx", max_unpacked_bytes=500_000_000).height == 1999


def test_the_unpacked_size_is_measured_not_believed() -> None:
    def large(book: openpyxl.Workbook) -> None:
        for i in range(40_000):
            book.active.append([i, f"row {i}", "some text that fills the sheet"])

    honest = workbook(large)
    with zipfile.ZipFile(io.BytesIO(honest)) as archive:
        real = archive.getinfo("xl/worksheets/sheet1.xml").file_size
    assert real > 2_000_000
    # the same workbook, with a directory that claims the sheet is 900 bytes
    lying = bytearray(honest)
    name = b"xl/worksheets/sheet1.xml"
    central = lying.find(b"PK\x01\x02" + b"\x00" * 0)  # first central directory record
    position = central
    while position != -1:
        length = struct.unpack("<H", lying[position + 28 : position + 30])[0]
        if lying[position + 46 : position + 46 + length] == name:
            lying[position + 24 : position + 28] = struct.pack("<I", 900)
        position = lying.find(b"PK\x01\x02", position + 4)
    local = lying.find(b"PK\x03\x04")
    while local != -1:
        length = struct.unpack("<H", lying[local + 26 : local + 28])[0]
        if lying[local + 30 : local + 30 + length] == name:
            lying[local + 22 : local + 26] = struct.pack("<I", 900)
        local = lying.find(b"PK\x03\x04", local + 4)
    with zipfile.ZipFile(io.BytesIO(bytes(lying))) as archive:
        assert archive.getinfo("xl/worksheets/sheet1.xml").file_size == 900
    for data in (honest, bytes(lying)):
        with pytest.raises(ReadError, match="unpacks to more than 1 MB"):
            inspect_xlsx(data, max_unpacked_bytes=1_000_000)


def test_workbook_kinds_that_cannot_be_measured_can_be_kept_out() -> None:
    ods = io.BytesIO()
    with zipfile.ZipFile(ods, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        archive.writestr("content.xml", "<office:document-content/>")
    for name in ("sheet.ods", "renamed.xlsx"):  # what it is counts, not what it is called
        with pytest.raises(ReadError, match=r"\.ods workbooks are not accepted here"):
            read_table(ods.getvalue(), filename=name, formats=("xlsx", "xls"))
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as archive:
        archive.writestr("readme.txt", "hello")
    with pytest.raises(ReadError, match="an archive, not a workbook"):
        read_table(plain.getvalue(), filename="x.xlsx")
    with pytest.raises(ReadError, match="could not be opened as a spreadsheet"):
        read_table(b"PK\x03\x04" + b"\x00" * 50, filename="x.xlsx")


def test_measuring_a_large_honest_workbook_is_quick() -> None:
    def large(book: openpyxl.Workbook) -> None:
        for i in range(30_000):
            book.active.append([f"name {i}", i, dt.date(2024, 1, 1 + i % 28), f"note {i % 50}"])

    data = workbook(large)
    started = time.perf_counter()
    shapes = inspect_xlsx(data, max_unpacked_bytes=2_000_000_000, max_cells=50_000_000)
    assert time.perf_counter() - started < 5
    shape = shapes["Sheet"]
    assert (shape.first_row, shape.last_row, shape.first_column, shape.last_column) == (1, 30_000, 1, 4)


# -- row numbers -------------------------------------------------------------------------------


def test_excel_row_numbers_are_the_ones_on_screen_when_the_table_starts_lower() -> None:
    def offset(book: openpyxl.Workbook) -> None:
        sheet = book.active
        sheet["C4"], sheet["D4"] = "name", "email"
        sheet["C5"], sheet["D5"] = "Ana", "not-an-email"
        sheet["C6"], sheet["D6"] = "Bob", "bob@example.com"

    data = workbook(offset)
    table = read_table(data, filename="offset.xlsx")
    assert (table.header_row, table.head_start, table.first_row_number) == (0, 4, 5)
    schema = Schema([Field("name"), Field("email", type="email")])
    result = check(data, schema, filename="offset.xlsx")
    assert result.issues.get_column("row").to_list() == [0] and result.first_row_number == 5  # Excel row 5


# -- encodings ---------------------------------------------------------------------------------


def test_romanian_text_from_excel_is_read_as_windows_1250() -> None:
    names = (
        "nume;oraș\nȘtefan;Timișoara\nȚuțea;Bălan\n".replace("ș", "ş")
        .replace("ț", "ţ")
        .replace("Ș", "Ş")
        .replace("Ț", "Ţ")
    )
    table = read_table(names.encode("cp1250"), filename="clienti.csv")
    assert table.encoding == "cp1250"
    assert table.data.select("c0", "c1").rows() == [("Ştefan", "Timişoara"), ("Ţuţea", "Bălan")]


def test_western_text_stays_windows_1252_and_an_override_wins() -> None:
    western = "name;city\nRené;Málaga\nZoë;Köln\n1º;2ª\n".encode("cp1252")
    table = read_table(western, filename="x.csv")
    assert table.encoding == "cp1252" and table.data.row(0)[1:] == ("René", "Málaga")
    polish = "imię;miasto\nŁukasz;Łódź\n".encode("cp1250")
    assert read_table(polish, filename="x.csv", encoding="cp1250").data.row(0)[1:] == ("Łukasz", "Łódź")
    with pytest.raises(ReadError, match="not a text encoding"):
        read_table(western, filename="x.csv", encoding="klingon")


def test_a_file_is_never_decoded_lossily() -> None:
    # the only non-ASCII byte is the last but one: too close to the end to be "cut by the sample"
    assert read_table("name\nRené\n".encode("cp1252"), filename="x.csv").data.row(0)[1] == "René"
    # 300 KB of ASCII, then Windows-1252 bytes the sample never saw
    late = ("name;city\n" + "Ana;Cluj\n" * 40_000).encode() + "José;Málaga\n".encode("cp1252")
    table = read_table(late, filename="x.csv")
    assert table.encoding == "cp1252" and table.data.tail(1).select("c0", "c1").row(0) == ("José", "Málaga")
    # valid UTF-8 whose multi-byte character straddles the sample boundary
    straddling = ("a\n" + "x" * (256 * 1024 - 3) + "é\n").encode()
    assert read_table(straddling, filename="x.csv").encoding == "utf-8"


def test_old_mac_line_endings_and_broken_quotes() -> None:
    table = read_table(b"name,email\rAna,a@x.co\rBob,b@x.co\r", filename="x.csv")
    assert (table.headers, table.height) == (["name", "email"], 2)
    try:
        broken = read_table(b'name,note\nAna,"never closed\nBob,x\n', filename="x.csv")
    except ReadError as exc:
        assert "infer_schema" not in str(exc) and "polars" not in str(exc).lower()
    else:
        assert broken.height >= 1  # read leniently is fine too; developer advice in the message is not
