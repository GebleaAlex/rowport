"""The corners: inputs that used to be read wrongly, or that an attacker would try."""

from __future__ import annotations

import datetime as dt
import random
import time
from decimal import Decimal

import polars as pl
import pytest

from rowport import Choice, Field, Rule, Schema, SchemaError, validate
from rowport.reader import ROW


def run(
    schema: Schema, **columns: list[str | None]
) -> tuple[pl.DataFrame, dict[tuple[int, str], str], list[tuple[str, str]]]:
    height = len(next(iter(columns.values())))
    staged = pl.DataFrame(
        {ROW: range(height), **{f.key: columns.get(f.key, [None] * height) for f in schema.fields}},
        schema={ROW: pl.UInt32, **{f.key: pl.String for f in schema.fields}},
    )
    result = validate(staged, schema)
    issues = {(r, f): c for r, f, c, _v, _d in result.issues.iter_rows()}
    return result.clean, issues, [(n.field, n.code) for n in result.notes]


def test_digits_of_other_scripts_are_not_numbers() -> None:
    schema = Schema([Field("n", type="integer"), Field("d", type="decimal"), Field("x", type="number")])
    clean, issues, _ = run(schema, n=["١٢٣", "12"], d=["١٢.٥", "12.5"], x=["१२", "1.5"])
    assert issues == {(0, "n"): "not_an_integer", (0, "d"): "not_a_number", (0, "x"): "not_a_number"}
    assert clean.row(1)[1:] == (12, "12.5", 1.5)


def test_random_decimals_round_trip_exactly_in_both_conventions() -> None:
    rng = random.Random(11)
    expected, dotted, comma = [], [], []
    for _ in range(3000):
        whole = rng.choice([0, rng.randrange(10), rng.randrange(10**6), rng.randrange(10**15)])
        places = rng.choice([0, 1, 2, 6, 16, 18])
        fraction = "".join(rng.choice("0123456789") for _ in range(places))
        sign = "-" if rng.random() < 0.3 and (whole or fraction.strip("0")) else ""
        expected.append(Decimal(f"{sign}{whole}.{fraction}" if places else f"{sign}{whole}"))
        grouped = f"{whole:,}"
        dotted.append(f"{sign}{grouped}.{fraction}" if places else f"{sign}{grouped}")
        comma.append(
            f"{sign}{grouped.replace(',', '.')},{fraction}" if places else f"{sign}{grouped.replace(',', '.')}"
        )
    for values, separator in ((dotted, "."), (comma, ",")):
        schema = Schema([Field("d", type="decimal", decimal_separator=separator)])
        clean, issues, _ = run(schema, d=values)
        assert issues == {}
        got = clean.get_column("d").to_list()
        assert [Decimal(g) for g in got] == expected
        # and the text keeps every digit that was written, including trailing zeros
        assert all(Decimal(g).as_tuple().exponent == e.as_tuple().exponent for g, e in zip(got, expected, strict=True))


def test_decimal_bounds_and_comparisons_are_exact_where_floats_are_not() -> None:
    schema = Schema(
        [
            Field("a", type="decimal", minimum="0.1", maximum="9007199254740993"),
            Field("b", type="decimal"),
        ],
        rules=[Rule("compare", left="a", op=">", right="b")],
    )
    _clean, issues, _ = run(
        schema,
        # 0.1 itself passes the minimum; one unit in the 17th place below does not;
        # 9007199254740993 passes the maximum although a float would round it to ...992
        a=["0.1", "0.09999999999999999", "9007199254740993", "9007199254740994", "0.30000000000000001", "5"],
        b=[None, None, None, None, "0.3", "5.000000000000000001"],
    )
    assert issues == {(1, "a"): "below_minimum", (3, "a"): "above_maximum", (5, "a"): "rule_compare"}


def test_integer_bounds_do_not_round_through_a_float() -> None:
    schema = Schema([Field("n", type="integer", maximum=9007199254740993)])
    _clean, issues, _ = run(schema, n=["9007199254740993", "9007199254740994", "99999999999999999999"])
    assert issues == {(1, "n"): "above_maximum", (2, "n"): "not_an_integer"}


def test_number_shapes_that_must_be_rejected_or_accepted() -> None:
    schema = Schema([Field("x", type="number")])
    good = ["1e3", "1E-2", "+5", "5-", "(5)", "−5", "1 234.5", "$1,234.50", "1'234.5", ".5", "5."]
    bad = ["1.2.3", "--5", "5--", "1e", "e5", "nan", "inf", "0x10", "1,2,3,", "", " ", "12abc", "(5", "5)"]
    clean, issues, _ = run(schema, x=[*good, *bad])
    assert clean.get_column("x").to_list()[: len(good)] == [
        1000.0,
        0.01,
        5.0,
        -5.0,
        -5.0,
        -5.0,
        1234.5,
        1234.5,
        1234.5,
        0.5,
        5.0,
    ]
    blank = {len(good) + bad.index(""), len(good) + bad.index(" ")}
    assert set(issues) == {(i, "x") for i in range(len(good), len(good) + len(bad)) if i not in blank}


def test_datetimes_with_an_offset_become_utc_and_dates_keep_their_day() -> None:
    schema = Schema([Field("t", type="datetime"), Field("d", type="date")])
    stamps = ["2024-01-01T00:30:00+02:00", "2024-01-01T10:00:00Z", "2024-01-01 10:00:00.250-0530", "2024-01-01T10:00"]
    clean, issues, notes = run(schema, t=stamps, d=stamps)
    assert issues == {}
    assert clean.get_column("t").to_list() == [
        dt.datetime(2023, 12, 31, 22, 30),
        dt.datetime(2024, 1, 1, 10, 0),
        dt.datetime(2024, 1, 1, 15, 30, 0, 250000),
        dt.datetime(2024, 1, 1, 10, 0),
    ]
    assert clean.get_column("d").to_list() == [dt.date(2024, 1, 1)] * 4
    assert notes == [("t", "utc")]


def test_an_impossible_offset_is_an_error_and_plain_dates_are_not_offsets() -> None:
    schema = Schema([Field("t", type="datetime")])
    _clean, issues, _ = run(schema, t=["2024-01-01T10:00:00+25:00", "2024-01-01T10:00:00+0260"])
    assert issues == {(0, "t"): "not_a_date", (1, "t"): "not_a_date"}
    clean, issues, notes = run(schema, t=["31-12-2024", "2024-01-01 10:00:00", "01-01-2024 10:00"])
    assert issues == {} and notes == []
    assert clean.get_column("t").to_list() == [
        dt.datetime(2024, 12, 31),
        dt.datetime(2024, 1, 1, 10),
        dt.datetime(2024, 1, 1, 10),
    ]


def test_bare_numbers_in_a_date_column_are_read_as_excel_dates_and_said_so() -> None:
    schema = Schema([Field("d", type="date")])
    clean, issues, notes = run(schema, d=["45322", "45323", "12345", "99999"])
    assert clean.get_column("d").to_list() == [dt.date(2024, 1, 31), dt.date(2024, 2, 1), None, None]
    assert issues == {(2, "d"): "not_a_date", (3, "d"): "not_a_date"}
    assert notes == [("d", "serial_dates")]
    # next to written dates, a stray serial is still read, without a note about the whole column
    _clean, issues, notes = run(schema, d=["31/01/2024", "45322"])
    assert issues == {} and notes == []


def test_invalid_calendar_dates_and_years() -> None:
    schema = Schema([Field("d", type="date")])
    _clean, issues, _ = run(
        schema, d=["2024-02-30", "29/02/2023", "0000-01-01", "2024-13-01", "29/02/2024", "31/04/2024"]
    )
    assert set(issues) == {(0, "d"), (1, "d"), (2, "d"), (3, "d"), (5, "d")}


def test_choice_columns_with_many_distinct_wrong_values_stay_fast() -> None:
    choices = tuple(Choice(f"C{i:04d}", label=f"Product number {i}") for i in range(3000))
    schema = Schema([Field("c", type="choice", choices=choices)])
    values = [f"garbage value {i}" for i in range(60_000)] + [
        "product number 7",
        "PRODUCT-NUMBER 12",
        "Prodct number 5",
    ] * 50
    started = time.perf_counter()
    clean, _issues, _ = run(schema, c=values)
    elapsed = time.perf_counter() - started
    assert clean.get_column("c").to_list()[-3:] == ["C0007", "C0012", None]
    assert elapsed < 20, f"took {elapsed:.1f}s"


def test_choice_suggestions_go_to_the_most_frequent_misses() -> None:
    schema = Schema([Field("c", type="choice", choices=(Choice("RO", "Romania"), Choice("DE", "Germany")))])
    staged = pl.DataFrame(
        {ROW: range(6), "c": ["Rumania"] * 4 + ["Germny", "zzz"]}, schema={ROW: pl.UInt32, "c": pl.String}
    )
    details = dict(validate(staged, schema).issues.select("value", "detail").unique().rows())
    assert details == {"Rumania": "RO", "Germny": "DE", "zzz": None}


def test_choices_whose_spelling_has_no_letters_still_match_themselves() -> None:
    schema = Schema([Field("c", type="choice", choices=(Choice("+"), Choice("-"), Choice("ΑΒ")))])
    clean, issues, _ = run(schema, c=["+", "-", "ΑΒ", "?"])
    assert clean.get_column("c").to_list() == ["+", "-", "ΑΒ", None] and set(issues) == {(3, "c")}


def test_patterns_from_either_regex_dialect_are_accepted_and_broken_ones_refused() -> None:
    letters = Schema([Field("name", pattern=r"\p{L}+")])  # Polars knows \p, Python does not
    _clean, issues, _ = run(letters, name=["Ștefan", "R2D2"])
    assert issues == {(1, "name"): "pattern"}
    Schema([Field("x", pattern=r"(\w)\1")])  # Python knows back-references, Polars does not
    with pytest.raises(SchemaError, match="not a valid regular expression"):
        Schema([Field("x", pattern="(unclosed")])


def test_empty_and_degenerate_inputs() -> None:
    schema = Schema(
        [
            Field("s", required=True, unique=True),
            Field("n", type="decimal"),
            Field("d", type="date"),
            Field("c", type="choice", choices=("a",)),
            Field("b", type="boolean"),
        ],
        rules=[Rule("unique_together", fields=("s", "n"))],
    )
    empty = pl.DataFrame(schema={ROW: pl.UInt32, **{k: pl.String for k in schema.keys}})
    result = validate(empty, schema)
    assert result.row_count == 0 and result.is_valid and list(result.rows()) == []

    nothing = [None, "", "   "]
    clean, issues, notes = run(schema, s=nothing, n=nothing, d=nothing, c=nothing, b=nothing)
    assert issues == {(i, "s"): "required" for i in range(3)} and notes == []
    assert clean.select(pl.all().exclude(ROW).is_null().all()).row(0) == (True,) * 5


def test_one_bad_cell_reports_its_first_problem_only() -> None:
    schema = Schema([Field("code", required=True, unique=True, min_length=3, pattern="[A-Z]+")])
    _clean, issues, _ = run(schema, code=["AB", "abc", "ABC", "ABC", None])
    assert issues == {
        (0, "code"): "too_short",
        (1, "code"): "pattern",
        (3, "code"): "duplicate",
        (4, "code"): "required",
    }


def test_digit_grouping_must_be_real_grouping() -> None:
    dot = Schema([Field("x", type="decimal", decimal_separator=".")])
    clean, issues, _ = run(
        dot, x=["1,234,567.89", "12,34,567", "1 234 567", "1'234", "12,5", "1,2,3", "12 34", ",5", "1,234,"]
    )
    assert clean.get_column("x").to_list()[:4] == ["1234567.89", "1234567", "1234567", "1234"]
    assert set(issues) == {(i, "x") for i in range(4, 9)}

    comma = Schema([Field("x", type="decimal", decimal_separator=",")])
    clean, issues, _ = run(comma, x=["1.234.567,89", "1 234,5", "12,5", "1.5", "1,5,5", "(1.000 lei)", "- 5", "5 %"])
    assert clean.get_column("x").to_list()[:3] == ["1234567.89", "1234.5", "12.5"]
    assert clean.get_column("x").to_list()[5:7] == ["-1000", "-5"]
    assert set(issues) == {(3, "x"), (4, "x"), (7, "x")}


def test_a_stray_decimal_in_the_other_convention_is_an_error_not_a_bigger_number() -> None:
    schema = Schema([Field("x", type="number")])
    clean, issues, notes = run(schema, x=["1,234.50", "2,500.00", "12,5"])
    assert clean.get_column("x").to_list() == [1234.5, 2500.0, None]
    assert issues == {(2, "x"): "not_a_number"} and notes == [("x", "decimal_separator")]


def test_grouped_whole_numbers_are_whole_numbers_in_either_convention() -> None:
    schema = Schema([Field("n", type="integer")])
    for values in (["1.234", "56.789", "12"], ["1,234", "56,789", "12"], ["1 234", "56 789", "12"]):
        clean, issues, notes = run(schema, n=values)
        assert clean.get_column("n").to_list() == [1234, 56789, 12] and issues == {} and notes == []
    _clean, issues, _ = run(schema, n=["1.5", "2,5"])
    assert set(issues) == {(0, "n"), (1, "n")}
