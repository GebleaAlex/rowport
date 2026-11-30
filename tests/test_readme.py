"""The README's Python examples, run for real, so the front page cannot drift from the code."""

from __future__ import annotations

import datetime as dt
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "examples"))


def blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", README, flags=re.DOTALL)


def test_the_engine_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from make_samples import messy_rows

    monkeypatch.chdir(tmp_path)
    (tmp_path / "customers.xlsx").write_bytes(b"")  # replaced below: the example reads a CSV under this name
    source = next(b for b in blocks("python") if "result = check(" in b)
    (tmp_path / "customers.csv").write_text("\n".join(messy_rows(1200)) + "\n", encoding="utf-8")
    scope: dict[str, object] = {}
    exec(source.replace('"customers.xlsx"', '"customers.csv"'), scope)
    result = scope["result"]
    assert (result.valid_row_count, result.invalid_row_count) == (1031, 169)  # the numbers the README quotes
    first = next(iter(result.rows()))
    assert isinstance(first["signup"], dt.date) and isinstance(first["amount"], Decimal)
    assert (tmp_path / "clean.parquet").stat().st_size > 0


def test_the_command_line_example(capsys: pytest.CaptureFixture[str]) -> None:
    from rowport.cli import main

    code = main(
        ["check", str(ROOT / "examples/customers-messy.csv"), "--schema", str(ROOT / "examples/customers.schema.json")]
    )
    out = capsys.readouterr().out
    assert code == 1
    shown = next(b for b in blocks("console") if "rowport check" in b)
    for line in shown.splitlines()[1:]:
        if line.strip() != "...":
            assert line in out


def test_the_embedding_example(tmp_path: Path) -> None:
    from make_samples import SCHEMA

    saved: list[dict[str, object]] = []

    class Customer:
        class objects:
            @staticmethod
            def bulk_create(rows: object) -> None:
                saved.extend(rows)  # type: ignore[arg-type]

        def __new__(cls, **row: object) -> dict[str, object]:  # type: ignore[misc]
            return row

    source = next(b for b in blocks("python") if "app.mount" in b)
    source = source.replace('api_keys={"…"}', f'api_keys={{"k"}}, data_dir=r"{tmp_path}"')
    scope: dict[str, object] = {"Customer": Customer, "schema": SCHEMA}
    exec(source, scope)
    app = scope["app"]
    assert isinstance(app, FastAPI)
    client = TestClient(app)
    host = {"Authorization": "Bearer k"}
    session = client.post(
        "/imports/v1/sessions", json={"schema_name": "customers", "metadata": {"tenant": "acme"}}, headers=host
    ).json()
    browser = {"Authorization": f"Bearer {session['token']}"}
    sid = session["id"]
    content = "Full Name,E-mail\nAna Pop,ana@example.com\n"
    state = client.put(
        f"/imports/v1/sessions/{sid}/file", files={"file": ("c.csv", content.encode())}, headers=browser
    ).json()
    client.put(f"/imports/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    assert client.post(f"/imports/v1/sessions/{sid}/commit", json={}, headers=browser).status_code == 200
    assert saved == [
        {
            "tenant": "acme",
            "name": "Ana Pop",
            "email": "ana@example.com",
            "country": None,
            "signup": None,
            "amount": None,
            "active": None,
            "seats": None,
            "end": None,
        }
    ]


def test_every_environment_variable_in_the_readme_exists() -> None:
    from rowport.server import config

    source = Path(config.__file__).read_text(encoding="utf-8")
    for name in set(re.findall(r"ROWPORT_[A-Z_]+", README)) - {"ROWPORT"}:
        assert name in source, name


def test_the_settings_page_lists_exactly_the_settings_that_exist() -> None:
    from rowport.server import config

    in_code = set(re.findall(r"ROWPORT_[A-Z_]+", Path(config.__file__).read_text(encoding="utf-8")))
    documented = set(re.findall(r"`(ROWPORT_[A-Z_]+)`", (ROOT / "docs/configuration.md").read_text(encoding="utf-8")))
    assert in_code == documented


def test_the_webhook_example_verifies_a_real_delivery() -> None:
    from rowport.server import sign_webhook

    source = next(b for b in blocks("python") if "verify_webhook(" in b)
    raw_body = b'{"event": "import.completed"}'
    scope: dict[str, object] = {"secret": "s3cret", "raw_body": raw_body, "headers": sign_webhook("s3cret", raw_body)}
    exec(source.replace("  ", ""), scope)
    assert scope["genuine"] is True


def test_the_command_line_survives_what_people_type(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from rowport.cli import main

    schema, sample = str(ROOT / "examples/customers.schema.json"), str(ROOT / "examples/customers-messy.csv")
    assert main(["check", sample, "--schema", schema, "--locale", "ro", "--limit", "2"]) == 1
    assert "Trebuie" in capsys.readouterr().out
    for arguments in (
        ["check", sample, "--schema", schema, "--out", str(tmp_path / "result.txt")],  # refused before any work
        ["check", str(tmp_path), "--schema", schema],  # a directory
        ["check", sample, "--schema", schema, "--map", "name=99"],
        ["check", sample, "--schema", schema, "--map", "nope=Full Name"],
        ["check", sample, "--schema", str(tmp_path / "missing.json")],
    ):
        assert main(arguments) == 2, arguments
        assert capsys.readouterr().err.startswith("rowport: ")
    assert (
        main(["check", sample, "--schema", schema, "--map", "name=E-mail", "--map", "email=Full Name", "--limit", "0"])
        == 1
    )
    year = tmp_path / "years.csv"
    year.write_text("2024,E-mail\nAna Pop,ana@example.com\n", encoding="utf-8")
    assert main(["check", str(year), "--schema", schema, "--map", "name=2024"]) == 0  # a header that is a number

    monkeypatch.setenv("ROWPORT_DATA_DIR", str(tmp_path / "data"))
    assert main(["purge"]) == 0 and "no sessions" in capsys.readouterr().out
