"""Defects an independent review found by running the engine against awkward data. Each stays fixed."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import polars as pl
import pytest

from rowport import Choice, Field, Rule, Schema, SchemaError, describe, validate
from rowport.reader import ROW


def run(schema: Schema, **columns: list[str | None]) -> tuple[pl.DataFrame, dict[tuple[int, str], str]]:
    height = len(next(iter(columns.values())))
    staged = pl.DataFrame(
        {ROW: range(height), **{f.key: columns.get(f.key, [None] * height) for f in schema.fields}},
        schema={ROW: pl.UInt32, **{f.key: pl.String for f in schema.fields}},
    )
    result = validate(staged, schema)
    return result.clean, {(r, f): c for r, f, c, _v, _d in result.issues.iter_rows()}


def test_the_same_file_gives_the_same_answer_every_time() -> None:
    whole = [str(i) for i in range(60_000)]
    numbers = Schema([Field("x", type="number")])
    stamps = [f"2024-01-{1 + i % 28:02d} {i % 24:02d}:{i % 60:02d}:00" for i in range(60_000)]
    moments = Schema([Field("t", type="datetime")])
    for _ in range(4):
        clean, issues = run(numbers, x=[*whole, "12,5"])
        # the lone comma decimal is the column's only evidence, wherever in the file it is
        assert issues == {} and clean.get_column("x")[-1] == 12.5
        clean, issues = run(moments, t=[*stamps, "31 Dec 2024", "2024-12-31T10:00"])
        assert issues == {}
        assert clean.get_column("t").to_list()[-2:] == [dt.datetime(2024, 12, 31), dt.datetime(2024, 12, 31, 10)]


def test_three_decimals_after_a_comma_are_a_fraction_when_the_value_cannot_be_a_thousand() -> None:
    schema = Schema([Field("x", type="decimal")])
    clean, issues = run(schema, x=["0,125", "1,250", "1234,567"])
    assert issues == {} and clean.get_column("x").to_list() == ["0.125", "1.250", "1234.567"]
    clean, issues = run(schema, x=["0.125", "1.250", "1234.567"])
    assert issues == {} and clean.get_column("x").to_list() == ["0.125", "1.250", "1234.567"]


def test_a_column_mixing_date_formats_keeps_every_valid_date() -> None:
    schema = Schema([Field("d", type="date")])
    clean, issues = run(schema, d=["2024-01-15", "12-11-10", "25-12-23", "2024/01/15", "01/02/24"])
    assert issues == {}
    assert clean.get_column("d").to_list() == [
        dt.date(2024, 1, 15),
        dt.date(2010, 11, 12),
        dt.date(2023, 12, 25),
        dt.date(2024, 1, 15),
        dt.date(2024, 2, 1),
    ]


def test_two_digit_years_far_ahead_mean_the_last_century() -> None:
    this_year = dt.date.today().year
    schema = Schema([Field("d", type="date")])
    near, far = (this_year + 5) % 100, (this_year + 30) % 100
    clean, issues = run(schema, d=[f"15/02/{near:02d}", f"15/02/{far:02d}", "15/02/69"])
    years = [d.year for d in clean.get_column("d").to_list()]
    assert issues == {} and years[0] == this_year + 5 and years[1] == this_year + 30 - 100
    assert years[2] in (1969, 2069) and years[2] <= this_year + 10


def test_patterns_that_need_python_see_the_value_as_typed() -> None:
    upper = Schema([Field("code", case="upper", pattern=r"(?!X)[A-Z]{3}")])  # a lookahead: Python only
    clean, issues = run(upper, code=["abc", "xbc", "ab"])
    assert clean.get_column("code").to_list() == ["ABC", None, None]
    assert issues == {(1, "code"): "pattern", (2, "code"): "pattern"}
    digits = Schema([Field("n", type="integer", pattern=r"\d{3}(?<!0)")])  # a lookbehind
    _clean, issues = run(digits, n=["1 234", "123", "120"])
    assert issues == {(0, "n"): "pattern", (2, "n"): "pattern"}


def test_equal_decimals_are_duplicates_however_they_are_written() -> None:
    schema = Schema(
        [Field("price", type="decimal", unique=True), Field("site"), Field("qty", type="decimal")],
        rules=[Rule("unique_together", fields=("site", "qty"))],
    )
    clean, issues = run(
        schema,
        price=["1.10", "1.1", "1.100", "2", "3", "4"],
        site=["a", "x", "y", "b", "a", "b"],
        qty=["1.0", "7", "8", "3", "1.00", "3.0"],
    )
    assert issues == {
        (1, "price"): "duplicate",
        (2, "price"): "duplicate",
        (4, "site"): "duplicate",
        (5, "site"): "duplicate",
    }
    # a cell with an issue has no value in the clean frame
    assert clean.get_column("price").to_list() == ["1.10", None, None, "2", "3", "4"]
    assert clean.get_column("site").to_list() == ["a", "x", "y", "b", None, None]


def test_the_second_occurrence_is_kept_when_the_first_is_rejected_for_something_else() -> None:
    schema = Schema([Field("email", type="email", unique=True), Field("n", type="integer", required=True)])
    staged = pl.DataFrame(
        {ROW: range(3), "email": ["a@b.co", "a@b.co", "a@b.co"], "n": ["x", "1", "2"]},
        schema={ROW: pl.UInt32, "email": pl.String, "n": pl.String},
    )
    result = validate(staged, schema)
    assert {(r, f): c for r, f, c, _v, _d in result.issues.iter_rows()} == {
        (0, "n"): "not_an_integer",
        (2, "email"): "duplicate",
    }
    assert result.issues.filter(pl.col("code") == "duplicate").get_column("detail").to_list() == ["1"]
    assert result.valid().rows() == [("a@b.co", 1)]


def test_required_if_reads_its_value_the_way_a_cell_would_be_read() -> None:
    schema = Schema(
        [
            Field("active", type="boolean"),
            Field("country", type="choice", choices=(Choice("RO", "Romania"), Choice("DE", "Germany"))),
            Field("seats", type="decimal"),
            Field("reason"),
            Field("county"),
            Field("note"),
        ],
        rules=[
            Rule("required_if", left="reason", right="active", value="yes"),
            Rule("required_if", left="county", right="country", value="Romania"),
            Rule("required_if", left="note", right="seats", value="1"),
        ],
    )
    _clean, issues = run(
        schema,
        active=["da", "no", "TRUE"],
        country=["ro", "Germany", "România"],
        seats=["1.0", "2", "1.00"],
        reason=[None, None, "x"],
        county=[None, None, None],
        note=[None, None, None],
    )
    assert issues == {
        (0, "reason"): "required",
        (0, "county"): "required",
        (2, "county"): "required",
        (0, "note"): "required",
        (2, "note"): "required",
    }
    labels = {f.key: f.title for f in schema.fields}
    assert describe("required", schema["county"], detail="country|Romania", labels=labels) == (
        "This field is required when country is Romania."
    )
    with pytest.raises(SchemaError, match="not a valid value"):
        Schema(
            [Field("a", type="boolean"), Field("b")], rules=[Rule("required_if", left="b", right="a", value="perhaps")]
        )


def test_choices_that_differ_only_in_punctuation_or_script_stay_apart() -> None:
    grades = Schema([Field("g", type="choice", choices=("A+", "A-", "B+", "B-"))])
    clean, issues = run(grades, g=["a+", "A-", "b -", "A", "C"])
    assert clean.get_column("g").to_list() == ["A+", "A-", None, None, None] and set(issues) == {
        (2, "g"),
        (3, "g"),
        (4, "g"),
    }

    languages = Schema([Field("l", type="choice", choices=("C", "C++", "C#"))])
    clean, _ = run(languages, l=["c#", "C++", "c"])
    assert clean.get_column("l").to_list() == ["C#", "C++", "C"]

    countries = Schema(
        [Field("c", type="choice", choices=(Choice("ru", "Россия"), Choice("ua", "Україна"), Choice("gr", "Ελλάδα")))]
    )
    clean, issues = run(countries, c=["УКРАЇНА", "ελλαδα", "россия ", "日本", "???", "-"])
    assert clean.get_column("c").to_list() == ["ua", "gr", "ru", None, None, None]
    assert set(issues) == {(3, "c"), (4, "c"), (5, "c")}


def test_number_shapes_from_the_review() -> None:
    money = Schema([Field("x", type="decimal")])
    clean, issues = run(money, x=["5,-", "€ 12,-", "1.250,00", "7.-"])
    assert issues == {} and clean.get_column("x").to_list() == ["5", "12", "1250.00", "7"]

    exact = Schema([Field("p", type="decimal", percent=True)])
    clean, issues = run(exact, p=["33.333333333333333333333333333333%", "5%", "0.5"])
    assert issues == {}
    assert clean.get_column("p").to_list() == ["0.33333333333333333333333333333333", "0.05", "0.5"]

    tiny = Schema([Field("x", type="number")])
    clean, issues = run(tiny, x=["1e-400", "0e5", "1e400", "1e-300"])
    assert clean.get_column("x").to_list() == [None, 0.0, None, 1e-300]
    assert issues == {(0, "x"): "not_a_number", (2, "x"): "not_a_number"}


def test_an_exponent_cannot_be_used_to_fill_the_memory() -> None:
    schema = Schema([Field("x", type="decimal")])
    started = time.perf_counter()
    clean, issues = run(schema, x=["1e40000001", "1e999", "1e-999", "1e41", "1e20", "1.5e-3", "9" * 5000])
    assert time.perf_counter() - started < 5
    assert clean.get_column("x").to_list()[4:6] == ["100000000000000000000", "0.0015"]
    assert set(issues) == {(0, "x"), (1, "x"), (2, "x"), (3, "x"), (6, "x")}


def test_e_mail_and_url_shapes() -> None:
    schema = Schema([Field("m", type="email"), Field("u", type="url")])
    good = ["ana.pop+tag@example.co.uk", "o'neil@example.com", "ștefan@exemplu.ro", "a@b.co​"]
    bad = [
        "a@b.com,",
        "<a@b.co>",
        "mailto:a@b.co",
        "a@b..com",
        "a..b@c.com",
        ".a@b.com",
        "a@b",
        "a b@c.com",
        "a@-b.com",
    ]
    clean, issues = run(
        schema, m=[*good, *bad], u=["http://localhost:8000/x", "https://a.io", "ftp://a.io", "example.com"] + [None] * 9
    )
    assert clean.get_column("m").to_list()[:4] == [
        "ana.pop+tag@example.co.uk",
        "o'neil@example.com",
        "ștefan@exemplu.ro",
        "a@b.co",
    ]
    assert {r for r, f in issues if f == "m"} == set(range(4, 13))
    assert {r for r, f in issues if f == "u"} == {2, 3}


def test_the_apostrophe_that_defuses_a_formula_is_undone_on_the_way_back_in() -> None:
    schema = Schema([Field("phone"), Field("note"), Field("n", type="integer"), Field("quote")])
    clean, issues = run(schema, phone=["'+40 721 000 111"], note=["'-see above"], n=["'-5"], quote=["'tis fine"])
    assert issues == {}
    assert clean.row(0)[1:] == ("+40 721 000 111", "-see above", -5, "'tis fine")


def test_an_empty_default_is_no_default() -> None:
    schema = Schema([Field("n", type="integer", default="")])
    _clean, issues = run(schema, n=[None, "", "3"])
    assert issues == {}


def test_a_timestamp_is_written_the_same_way_in_every_text_format(tmp_path: Path) -> None:
    schema = Schema([Field("at", type="datetime"), Field("day", type="date")])
    frame = pl.DataFrame(
        {
            ROW: [0, 1, 2],
            "at": ["2024-05-01T10:00:00+02:00", "2024-05-01 10:00:00.250", "01/05/2024 09:30"],
            "day": ["2024-05-01", "2024-05-02", "2024-05-03"],
        },
        schema_overrides={ROW: pl.UInt32},
    )
    result = validate(frame, schema)
    assert result.invalid_row_count == 0
    result.write(tmp_path / "rows.jsonl")
    result.write(tmp_path / "rows.csv")
    written = [json.loads(line) for line in (tmp_path / "rows.jsonl").read_text().splitlines()]
    assert [row["at"] for row in written] == ["2024-05-01T08:00:00", "2024-05-01T10:00:00.250", "2024-05-01T09:30:00"]
    assert (tmp_path / "rows.csv").read_text().splitlines()[1:] == [
        "2024-05-01T08:00:00,2024-05-01",
        "2024-05-01T10:00:00.250,2024-05-02",
        "2024-05-01T09:30:00,2024-05-03",
    ]
    # the typed rows are untouched: a program gets datetimes, a file gets ISO 8601
    assert next(iter(result.rows()))["at"] == dt.datetime(2024, 5, 1, 8, 0)
