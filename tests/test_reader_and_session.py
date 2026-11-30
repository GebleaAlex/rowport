from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import openpyxl
import polars as pl
import pytest

from rowport import Field, ImportSession, ReadError, Schema, check, read_table, suggest_mapping
from rowport.export import rejected_frame
from rowport.session import SessionError, VersionConflict


def workbook() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Customers"
    sheet.append(["Customer list, exported 2024"])
    sheet.append([])
    sheet.append(["Full Name", "E-mail", "Signup Date", "Amount"])
    sheet.append(["Ana Pop", "ana@example.com", dt.date(2024, 1, 31), 1234.5])
    sheet.append(["Bob Stone", "bob@example.com", dt.datetime(2024, 2, 1, 13, 5), 0.1 + 0.2])
    other = book.create_sheet("Notes")
    other.append(["nothing here"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_excel_keeps_dates_and_numbers_readable() -> None:
    table = read_table(workbook(), filename="customers.xlsx")
    assert table.sheets == ["Customers", "Notes"] and table.sheet == "Customers"
    assert table.header_row == 2 and table.first_row_number == 4
    assert table.headers == ["Full Name", "E-mail", "Signup Date", "Amount"]
    schema = Schema(
        [
            Field("name", label="Full name"),
            Field("email", type="email", aliases=("e-mail",)),
            Field("signup", type="date", label="Signup date"),
            Field("amount", type="decimal"),
        ]
    )
    result = check(workbook(), schema, filename="customers.xlsx")
    assert result.is_valid
    assert result.clean.get_column("signup").to_list() == [dt.date(2024, 1, 31), dt.date(2024, 2, 1)]
    assert result.clean.get_column("amount").to_list() == ["1234.5", "0.3"]


def test_another_sheet_and_a_missing_one() -> None:
    assert read_table(workbook(), filename="x.xlsx", sheet="Notes").headers == ["nothing here"]
    with pytest.raises(ReadError, match="no sheet named"):
        read_table(workbook(), filename="x.xlsx", sheet="Nope")


@pytest.mark.parametrize(
    ("content", "delimiter", "encoding"),
    [
        (b"a,b\n1,2\n", ",", "utf-8"),
        (b"a\tb\n1\t2\n", "\t", "utf-8"),
        (b"\xef\xbb\xbfa;b\n1;2\n", ";", "utf-8-sig"),
        ("name;city\nZoë;Köln\n".encode("cp1252"), ";", "cp1252"),
        ("a|b\n1|2\n".encode("utf-16"), "|", "utf-16"),
    ],
)
def test_csv_delimiter_and_encoding_are_found(content: bytes, delimiter: str, encoding: str) -> None:
    table = read_table(content, filename="x.csv")
    assert (table.delimiter, table.encoding) == (delimiter, encoding)
    assert table.headers[0] in ("a", "name") and table.height == 1


def test_ragged_rows_quotes_and_blank_lines() -> None:
    content = b'name,note\n"Pop, Ana","said ""hi"""\n\nBob\nCarol,x,extra\n'
    table = read_table(content, filename="x.csv")
    assert table.headers == ["name", "note", "Column 3"]
    assert table.data.select("c0", "c1", "c2").rows() == [
        ("Pop, Ana", 'said "hi"', None),
        ("Bob", None, None),
        ("Carol", "x", "extra"),
    ]


def test_no_header_empty_file_and_limits() -> None:
    table = read_table(b"1,2\n3,4\n", filename="x.csv", header_row=None)
    assert table.headers == ["Column 1", "Column 2"] and table.height == 2 and table.first_row_number == 1
    assert read_table(b"", filename="x.csv").height == 0
    with pytest.raises(ReadError, match="limit"):
        read_table(b"a\n1\n2\n3\n", filename="x.csv", max_rows=2)


def test_mapping_uses_names_then_content(schema: Schema) -> None:
    content = "Nume complet,Contact,Tara,Data,Suma,Activ,Locuri\nAna,ana@example.com,Romania,31/12/2024,10,da,2\n"
    table = read_table(content.encode(), filename="x.csv")
    found = {s.field: (s.column, s.reason) for s in suggest_mapping(table, schema)}
    assert found["email"] == (1, "content")  # "Contact" says nothing, the addresses do
    assert found["country"] == (2, "content")
    assert found["name"][0] is None and found["signup"][0] is None  # not guessed from thin air


def test_a_session_survives_reopening_and_tracks_edits(tmp_path: Path, schema: Schema, messy_csv: bytes) -> None:
    session = ImportSession.create(tmp_path, schema, metadata={"tenant": "acme"})
    session.load_file(messy_csv, filename="customers.csv")
    assert session.status == "mapping" and session.meta["mapping"]["email"] == 1

    session = ImportSession.open(tmp_path, session.id)
    session.set_mapping(session.meta["mapping"])
    assert session.status == "review" and session.meta["counts"] == {"rows": 5, "invalid_rows": 4, "issues": 10}

    page = session.page(only="invalid", limit=2)
    assert page["total"] == 4 and [r["number"] for r in page["rows"]] == [5, 6]
    assert page["rows"][0]["issues"]["email"]["code"] == "not_an_email"
    assert session.page(search="carol")["total"] == 1
    assert session.page(field="country")["rows"][0]["issues"]["country"]["suggestion"] == "RO"

    summary = {(i["field"], i["code"]): i for i in session.issue_summary()}
    assert summary[("country", "not_a_choice")]["values"] == [{"value": "Rumania", "count": 1, "suggestion": "RO"}]

    version = session.version
    with pytest.raises(VersionConflict):
        session.edit_cells([{"row": 1, "field": "email", "value": "bob@example.com"}], expected_version=version - 1)
    session.edit_cells(
        [{"row": 1, "field": "email", "value": "bob@example.com"}, {"row": 1, "field": "end", "value": None}],
        expected_version=version,
    )
    _result, changed = session.replace("country", "Rumania", "Romania")
    assert changed == 1
    assert session.meta["counts"]["invalid_rows"] == 3

    with pytest.raises(SessionError, match="still have issues"):
        session.commit()
    rejected = rejected_frame(session)
    assert rejected.get_column("Row").to_list() == [6, 7, 8]
    assert "seats: Must be a whole number" in rejected.get_column("Problems")[0]

    _result, removed = session.delete_rows(invalid=True)
    assert removed == 3
    result = ImportSession.open(tmp_path, session.id).commit()
    assert result.valid().get_column("email").to_list() == ["ana@example.com", "bob@example.com"]
    assert ImportSession.open(tmp_path, session.id).status == "committed"


def test_changing_the_header_row_or_mapping_twice(tmp_path: Path, schema: Schema, messy_csv: bytes) -> None:
    session = ImportSession.create(tmp_path, schema)
    session.load_file(messy_csv, filename="customers.csv")
    session.set_source(header_row=0)
    assert session.meta["file"]["headers"][0] == "Customer export"
    session.set_source(header_row="auto")
    with pytest.raises(SessionError, match="mapped to both"):
        session.set_mapping({"name": 0, "email": 0})
    with pytest.raises(SessionError, match="no column number"):
        session.set_mapping({"name": 99})
    session.set_mapping({"name": 0})
    assert session.meta["counts"]["invalid_rows"] == 5  # e-mail is required and now unmapped
    session.set_mapping({"name": 0, "email": 1})
    assert session.meta["counts"]["invalid_rows"] == 3


def test_rejected_rows_cannot_smuggle_formulas(tmp_path: Path) -> None:
    schema = Schema([Field("name"), Field("n", type="integer")])
    session = ImportSession.create(tmp_path, schema)
    session.load_file(b'name,n\n=HYPERLINK("http://x"),abc\n+SUM(1),x\n+40 721 000 111,y\n-5,z\n', filename="x.csv")
    session.set_mapping({"name": 0, "n": 1})
    frame = rejected_frame(session)
    # formulas are neutralised; a phone number or a negative number is not a formula and stays as typed
    assert frame.get_column("name").to_list() == ['\'=HYPERLINK("http://x")', "'+SUM(1)", "+40 721 000 111", "-5"]
    assert isinstance(frame, pl.DataFrame)


def test_changes_from_several_processes_do_not_overwrite_each_other(tmp_path: Path) -> None:
    import threading

    schema = Schema([Field("n", type="integer")])
    session = ImportSession.create(tmp_path, schema)
    session.load_file(("n\n" + "x\n" * 40).encode(), filename="x.csv")
    session.set_mapping({"n": 0})

    def fix(row: int) -> None:
        mine = ImportSession.open(tmp_path, session.id)  # as another worker would
        with mine.locked():
            mine.edit_cells([{"row": row, "field": "n", "value": str(row)}])

    threads = [threading.Thread(target=fix, args=(row,)) for row in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    final = ImportSession.open(tmp_path, session.id)
    assert final.meta["counts"]["issues"] == 0
    assert final.result().clean.sort("__row__").get_column("n").to_list() == list(range(40))


def test_a_workbook_that_unpacks_too_large_is_refused() -> None:
    assert read_table(workbook(), filename="x.xlsx", max_unpacked_bytes=10_000_000).height == 2
    with pytest.raises(ReadError, match="unpacks to"):
        read_table(workbook(), filename="x.xlsx", max_unpacked_bytes=1000)


def test_rows_that_get_wider_far_into_the_file_keep_their_cells() -> None:
    narrow = "a,b\n" + "1,2\n" * 60_000  # well past the part of the file that is sampled
    table = read_table((narrow + "3,4,late\n").encode(), filename="x.csv")
    assert table.headers == ["a", "b", "Column 3"]
    assert table.data.tail(1).select("c0", "c1", "c2").row(0) == ("3", "4", "late")


def test_a_line_of_delimiters_cannot_allocate_a_huge_table() -> None:
    with pytest.raises(ReadError, match="cells; the limit is 2,000 columns"):
        read_table(b"a,b\n" + b"," * 100_000 + b"\n", filename="x.csv")
    with pytest.raises(ReadError, match="the limit is 10 columns"):
        read_table(b"a,b\n" + b"," * 50 + b"\n", filename="x.csv", max_columns=10)


def test_bytes_that_upset_the_csv_sniffer_still_give_a_clean_answer() -> None:
    table = read_table(b"a;b\n1;\x002\n" + b"x" * 200_000 + b";y\n", filename="x.csv")
    assert table.delimiter == ";" and table.height == 2


def test_the_first_rows_are_kept_as_the_file_has_them(messy_csv: bytes) -> None:
    table = read_table(messy_csv, filename="customers.csv")
    assert table.head[0][0] == "Customer export" and table.head[2][:2] == ["Full Name", "E-mail"]
    assert table.header_row == 2 and len(table.head) == 8


def test_group_titles_over_merged_cells_are_not_the_header() -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Customer", None, "Contract"])
    sheet.merge_cells("A1:B1")
    sheet.append(["name", "email", "start"])
    sheet.append(["Ana", "ana@example.com", dt.date(2024, 1, 2)])
    buffer = io.BytesIO()
    book.save(buffer)
    table = read_table(buffer.getvalue(), filename="merged.xlsx")
    assert (table.header_row, table.headers, table.height) == (1, ["name", "email", "start"], 1)
    # two text rows of the same width: the first is the header, the second is data
    assert read_table(b"name,city\nAna,Cluj\nBob,Iasi\n", filename="x.csv").header_row == 0


def test_text_with_a_spreadsheet_name_and_binary_with_a_text_name() -> None:
    renamed = read_table(b"name\tamount\nAna\t5\n", filename="export.xls")
    assert (renamed.kind, renamed.headers, renamed.height) == ("csv", ["name", "amount"], 1)
    with pytest.raises(ReadError, match="web page saved with a spreadsheet name"):
        read_table(b"<html><table><tr><td>name</td></tr></table></html>", filename="report.xls")
    with pytest.raises(ReadError, match="is not text"):
        read_table(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8, filename="photo.csv")
    with pytest.raises(ReadError, match="could not be opened as a spreadsheet"):
        read_table(b"PK\x03\x04 truncated", filename="broken.xlsx")


def test_utf16_without_a_byte_order_mark() -> None:
    for encoding in ("utf-16-le", "utf-16-be"):
        table = read_table("name;city\nZoë;Köln\n".encode(encoding), filename="x.csv")
        assert (table.encoding, table.headers, table.data.row(0)[1:]) == (encoding, ["name", "city"], ("Zoë", "Köln"))
