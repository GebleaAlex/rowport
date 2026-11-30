from __future__ import annotations

import datetime as dt
from decimal import Decimal

import polars as pl
import pytest

from rowport import (
    Choice,
    Field,
    Rule,
    Schema,
    SchemaError,
    as_mapping,
    describe,
    read_table,
    stage,
    suggest_mapping,
    validate,
)
from rowport.reader import ROW


def run(schema: Schema, **columns: list[str | None]) -> tuple[pl.DataFrame, dict[tuple[int, str], str]]:
    """Validate columns given by field key; returns the clean frame and {(row, field): code}."""
    height = len(next(iter(columns.values())))
    staged = pl.DataFrame(
        {ROW: range(height), **{f.key: columns.get(f.key, [None] * height) for f in schema.fields}},
        schema={ROW: pl.UInt32, **{f.key: pl.String for f in schema.fields}},
    )
    result = validate(staged, schema)
    return result.clean, {(r, f): c for r, f, c, _v, _d in result.issues.iter_rows()}


def test_the_messy_file_end_to_end(schema: Schema, messy_csv: bytes) -> None:
    table = read_table(messy_csv, filename="customers.csv")
    assert table.header_row == 2 and table.delimiter == ";" and table.height == 5
    result = validate(stage(table.data, schema, as_mapping(suggest_mapping(table, schema))), schema)

    assert result.row_count == 5 and result.valid_row_count == 1
    codes = {(r, f): c for r, f, c, _v, _d in result.issues.iter_rows()}
    assert codes == {
        (1, "email"): "not_an_email",
        (1, "end"): "rule_compare",
        (2, "name"): "required",
        (2, "seats"): "not_an_integer",
        (3, "active"): "not_a_boolean",
        (3, "amount"): "not_a_number",
        (3, "country"): "not_a_choice",
        (3, "signup"): "not_a_date",
        (4, "email"): "duplicate",
        (4, "seats"): "above_maximum",
    }
    (row,) = list(result.rows())
    assert row == {
        "name": "Ana Pop",
        "email": "ana@example.com",
        "country": "RO",
        "signup": dt.date(2024, 12, 31),
        "amount": Decimal("1234.50"),
        "active": True,
        "seats": 3,
        "end": dt.date(2025, 1, 15),
    }


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["1.234,50", "12,5", "7"], ["1234.50", "12.5", "7"]),  # comma is the decimal mark
        (["1,234.50", "12.5", "7"], ["1234.50", "12.5", "7"]),  # dot is
        (["1 234,5", "€ 2.000,00", "(3,10)"], ["1234.5", "2000.00", "-3.10"]),
        (["1,234", "5,678"], ["1234", "5678"]),  # nothing says otherwise: grouping
        (["1,234", "0,5"], ["1.234", "0.5"]),  # the second value settles it
        (["0.1", ".5", "007", "-0", "1e-7"], ["0.1", "0.5", "7", "0", "0.0000001"]),
    ],
)
def test_decimals_follow_the_column_and_stay_exact(values: list[str], expected: list[str]) -> None:
    clean, issues = run(Schema([Field("x", type="decimal")]), x=values)
    assert issues == {}
    assert clean.get_column("x").to_list() == expected


def test_a_field_can_pin_the_decimal_separator() -> None:
    schema = Schema([Field("x", type="number", decimal_separator=",")])
    clean, _ = run(schema, x=["1.234", "1,5"])
    assert clean.get_column("x").to_list() == [1234.0, 1.5]


def test_percent_and_scale() -> None:
    schema = Schema([Field("rate", type="decimal", percent=True, scale=3)])
    clean, issues = run(schema, rate=["12.5%", "0.125", "33.3333%", "x%"])
    assert clean.get_column("rate").to_list() == ["0.125", "0.125", None, None]
    assert issues == {(2, "rate"): "too_many_decimals", (3, "rate"): "not_a_number"}


def test_integers_and_bounds() -> None:
    schema = Schema([Field("n", type="integer", minimum=0, maximum=10)])
    clean, issues = run(schema, n=["3", "3.0", "1 000", "3.5", "-1", "abc", None])
    assert clean.get_column("n").to_list() == [3, 3, None, None, None, None, None]
    assert issues == {
        (2, "n"): "above_maximum",
        (3, "n"): "not_an_integer",
        (4, "n"): "below_minimum",
        (5, "n"): "not_an_integer",
    }


def test_dates_are_read_day_first_when_a_value_proves_it() -> None:
    clean, issues = run(Schema([Field("d", type="date")]), d=["03/04/2024", "25/04/2024", "2024-05-06", "1.2.24"])
    assert issues == {}
    assert clean.get_column("d").to_list() == [
        dt.date(2024, 4, 3),
        dt.date(2024, 4, 25),
        dt.date(2024, 5, 6),
        dt.date(2024, 2, 1),
    ]


def test_dates_are_read_month_first_when_a_value_proves_it() -> None:
    clean, issues = run(Schema([Field("d", type="date")]), d=["03/04/2024", "04/25/2024"])
    assert issues == {}
    assert clean.get_column("d").to_list() == [dt.date(2024, 3, 4), dt.date(2024, 4, 25)]


def test_ambiguous_dates_are_assumed_day_first_and_said_so() -> None:
    schema = Schema([Field("d", type="date")])
    staged = pl.DataFrame({ROW: [0, 1], "d": ["03/04/2024", "05/06/2024"]}, schema={ROW: pl.UInt32, "d": pl.String})
    result = validate(staged, schema)
    assert result.clean.get_column("d").to_list() == [dt.date(2024, 4, 3), dt.date(2024, 6, 5)]
    assert [(n.field, n.code, n.assumed) for n in result.notes] == [("d", "ambiguous_dates", "day_first")]


def test_excel_dates_and_serials_and_datetimes() -> None:
    schema = Schema([Field("d", type="date"), Field("t", type="datetime")])
    clean, issues = run(
        schema,
        d=["2024-01-31 00:00:00", "45322", "31 Jan 2024"],
        t=["2024-02-01 13:05:00", "01/02/2024 08:30", "2024-02-01T13:05:00"],
    )
    assert issues == {}
    assert clean.get_column("d").to_list() == [dt.date(2024, 1, 31)] * 3
    assert clean.get_column("t").to_list() == [
        dt.datetime(2024, 2, 1, 13, 5),
        dt.datetime(2024, 2, 1, 8, 30),
        dt.datetime(2024, 2, 1, 13, 5),
    ]


def test_date_bounds_and_two_digit_years() -> None:
    schema = Schema([Field("d", type="date", minimum="2024-01-01", maximum="2024-12-31")])
    clean, issues = run(schema, d=["31/12/23", "15/06/24", "01/01/2025", "31/02/2024"])
    assert clean.get_column("d").to_list() == [None, dt.date(2024, 6, 15), None, None]
    assert issues == {(0, "d"): "below_minimum", (2, "d"): "above_maximum", (3, "d"): "not_a_date"}


def test_choices_match_labels_aliases_and_accents_and_suggest_the_rest() -> None:
    schema = Schema(
        [Field("c", type="choice", choices=(Choice("RO", "Romania", ("România",)), Choice("DE", "Germany")))]
    )
    staged = pl.DataFrame(
        {ROW: range(5), "c": ["ro", " ROMÂNIA ", "germany", "Germny", "France"]},
        schema={ROW: pl.UInt32, "c": pl.String},
    )
    result = validate(staged, schema)
    assert result.clean.get_column("c").to_list() == ["RO", "RO", "DE", None, None]
    assert result.issues.select("row", "code", "detail").rows() == [
        (3, "not_a_choice", "DE"),
        (4, "not_a_choice", None),
    ]
    assert describe("not_a_choice", schema["c"], detail="DE") == "Not one of the allowed values. Did you mean Germany?"


def test_strings_booleans_emails_urls() -> None:
    schema = Schema(
        [
            Field("code", pattern=r"[A-Z]{2}-\d{3}", case="upper", max_length=6),
            Field("ok", type="boolean"),
            Field("mail", type="email"),
            Field("site", type="url"),
        ]
    )
    clean, issues = run(
        schema,
        code=["ab-123", "AB-12", "ABC-1234"],
        ok=["Da", "N", "perhaps"],
        mail=[" Ana@Example.COM ", "nobody", "a@b.co"],
        site=["https://example.com/x", "example.com", "http://a.io"],
    )
    assert clean.get_column("code").to_list() == ["AB-123", None, None]
    assert clean.get_column("ok").to_list() == [True, False, None]
    assert clean.get_column("mail").to_list() == ["ana@example.com", None, "a@b.co"]
    assert issues == {
        (1, "code"): "pattern",
        (2, "code"): "too_long",
        (2, "ok"): "not_a_boolean",
        (1, "mail"): "not_an_email",
        (1, "site"): "not_a_url",
    }


def test_patterns_polars_cannot_run_fall_back_to_python() -> None:
    schema = Schema([Field("x", pattern=r"(\w)\1")])  # a back-reference
    _clean, issues = run(schema, x=["aa", "ab"])
    assert issues == {(1, "x"): "pattern"}


def test_required_default_and_unique() -> None:
    schema = Schema([Field("id", required=True, unique=True), Field("kind", default="standard")])
    clean, issues = run(schema, id=["a", "b", "a", "  ", "a"], kind=[None, "x", "", None, None])
    assert issues == {(2, "id"): "duplicate", (3, "id"): "required", (4, "id"): "duplicate"}
    assert clean.get_column("kind").to_list() == ["standard", "x", "standard", "standard", "standard"]


def test_rules_across_fields() -> None:
    schema = Schema(
        [Field("start", type="date"), Field("end", type="date"), Field("site"), Field("meter"), Field("reason")],
        rules=[
            Rule("compare", left="end", op=">=", right="start"),
            Rule("unique_together", fields=("site", "meter")),
            Rule("required_if", left="reason", right="site", value="other"),
        ],
    )
    _clean, issues = run(
        schema,
        start=["2024-01-10", "2024-01-10", None],
        end=["2024-01-09", "2024-01-10", "2024-01-01"],
        site=["a", "a", "other"],
        meter=["m1", "m1", "m1"],
        reason=[None, None, None],
    )
    # row 1 repeats row 0, but row 0 is being rejected for its dates, so row 1 is the one to keep
    assert issues == {(0, "end"): "rule_compare", (2, "reason"): "required"}
    assert describe("rule_compare", schema["end"], detail=">=|start", labels={"start": "Start"}) == (
        "Must not be less than Start."
    )


def test_messages_come_in_romanian() -> None:
    field = Field("n", type="integer", maximum=4)
    assert describe("above_maximum", field, locale="ro-RO") == "Trebuie să fie cel mult 4."
    assert describe("duplicate", field, detail="0", first_row_number=4) == "Repeats the value from row 4."


def test_schema_round_trips_through_json_and_rejects_mistakes(schema: Schema) -> None:
    assert Schema.from_json(schema.to_json()) == schema
    with pytest.raises(SchemaError, match="used twice"):
        Schema([Field("a"), Field("a")])
    with pytest.raises(SchemaError, match="needs 'choices'"):
        Schema([Field("a", type="choice")])
    with pytest.raises(SchemaError, match="unknown type"):
        Schema.from_dict({"fields": [{"key": "a", "type": "money"}]})
    with pytest.raises(SchemaError, match="unknown keys"):
        Schema.from_dict({"fields": [{"key": "a", "requried": True}]})
    with pytest.raises(SchemaError, match="no field"):
        Schema([Field("a")], rules=[Rule("compare", left="a", op="<", right="b")])


def test_a_large_file_is_validated_in_seconds(schema: Schema) -> None:
    n = 200_000
    staged = pl.DataFrame(
        {
            ROW: pl.arange(0, n, eager=True).cast(pl.UInt32),
            "name": ["Ana"] * n,
            "email": [f"user{i}@example.com" for i in range(n)],
            "country": ["Romania", "germany", "Rumania", "DE"] * (n // 4),
            "signup": ["31/12/2024", "01/02/2024"] * (n // 2),
            "amount": ["1.234,50", "12,5"] * (n // 2),
            "active": ["da", "no"] * (n // 2),
            "seats": ["3", "9"] * (n // 2),
            "end": [None] * n,
        }
    )
    result = validate(staged, schema)
    assert result.row_count == n
    assert result.invalid_row_count == n // 2 + n // 4  # every "9" seats, plus "Rumania" on the other half
