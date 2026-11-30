"""Server and session defects an independent review reproduced. Each stays fixed."""

from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient

from rowport import Field, ImportSession, Schema, SchemaError
from rowport.server import ServerConfig, create_app
from rowport.server.app import purge_expired
from rowport.session import BadInput

KEY = "host-key-for-tests"
HOST = {"Authorization": f"Bearer {KEY}"}
CSV = b"Full Name,E-mail,Country\nAna Pop,ana@example.com,Rumania\nBob Stone,bob@example,Germny\nCarol,c@example.com,France\n"


def make(tmp_path: Path, schema: Schema, **settings: Any) -> TestClient:
    config = ServerConfig(data_dir=tmp_path, api_keys=frozenset({KEY}), schemas={"customers": schema}, **settings)
    return TestClient(create_app(config), raise_server_exceptions=False)


def start(client: TestClient, **body: Any) -> tuple[str, dict[str, str]]:
    response = client.post("/v1/sessions", json=body or {"schema_name": "customers"}, headers=HOST)
    assert response.status_code == 201, response.text
    data = response.json()
    return data["id"], {"Authorization": f"Bearer {data['token']}"}


def to_review(client: TestClient, content: bytes = CSV, name: str = "c.csv") -> tuple[str, dict[str, str]]:
    sid, browser = start(client)
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": (name, content)}, headers=browser).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    return sid, browser


# -- schemas that arrive as JSON ---------------------------------------------------------------

BAD_FIELDS: list[dict[str, Any]] = [
    {"key": "a", "scale": "2", "type": "decimal"},
    {"key": "a", "aliases": 5},
    {"key": "a", "aliases": "name"},
    {"key": "a", "type": "choice", "choices": 5},
    {"key": "a", "type": "choice", "choices": [{"value": 5}]},
    {"key": "a", "pattern": 5},
    {"key": "a", "label": 5},
    {"key": "a", "required": "false"},
    {"key": "a", "unique": 1},
    {"key": "a", "min_length": True},
    {"key": "a", "type": "date", "minimum": "01/01/2024"},
    {"key": "a", "type": "date", "minimum": 2020},
    {"key": "a", "type": "integer", "minimum": "ten"},
    {"key": "a", "type": "number", "maximum": 10**400},
    {"key": "a", "type": "date", "formats": "%Y"},
    {"key": "a", "type": "integer", "day_first": "yes"},
    {"type": "string"},
    "name",
]
BAD_RULES: list[Any] = [
    5,
    {"type": "unique_together", "fields": 5},
    {"type": "compare", "left": ["a"], "op": "<", "right": "b"},
    {"type": "required_if", "left": "a", "right": "b", "value": ["x"]},
    {"left": "a"},
]


def test_a_schema_of_the_wrong_shape_is_refused_cleanly(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    for field in BAD_FIELDS:
        with pytest.raises(SchemaError):
            Schema.from_dict({"fields": [field]})
        response = client.post("/v1/sessions", json={"schema": {"fields": [field]}}, headers=HOST)
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_schema", (
            field,
            response.text,
        )
    two = [{"key": "a"}, {"key": "b"}]
    for rule in BAD_RULES:
        response = client.post("/v1/sessions", json={"schema": {"fields": two, "rules": [rule]}}, headers=HOST)
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_schema", (
            rule,
            response.text,
        )
    for whole in ({"fields": two, "rules": 5}, {"fields": "ab"}, {"fields": two, "name": 5}, {"fields": []}):
        assert client.post("/v1/sessions", json={"schema": whole}, headers=HOST).status_code == 422


def test_schema_values_that_used_to_pass_creation_and_fail_later(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    fields = [
        {"key": "kind"},
        {"key": "when", "type": "datetime", "minimum": "2024-01-01T00:00:00Z"},
        {"key": "n", "type": "number"},
        {"key": "reason"},
    ]
    rules = [{"type": "required_if", "left": "reason", "right": "n", "value": 1}]
    sid, browser = start(client, schema={"fields": fields, "rules": rules})
    content = b"kind,when,n,reason\nx,2024-06-01T10:00:00Z,1.0,\ny,2023-06-01T10:00:00Z,2,\n"
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", content)}, headers=browser).json()
    done = client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    assert done.status_code == 200 and done.json()["counts"]["issues"] == 2
    page = client.get(f"/v1/sessions/{sid}/rows", headers=browser).json()["rows"]
    assert page[0]["issues"]["reason"]["message"] == "This field is required when n is 1."
    assert page[1]["issues"]["when"]["code"] == "below_minimum"


# -- uploads -----------------------------------------------------------------------------------


def test_a_failed_second_upload_leaves_the_first_file_in_place(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    broken = client.put(f"/v1/sessions/{sid}/file", files={"file": ("x.xlsx", b"PK\x03\x04 nope")}, headers=browser)
    assert broken.status_code == 422
    state = client.get(f"/v1/sessions/{sid}", headers=browser).json()
    assert state["status"] == "review" and state["file"]["name"] == "c.csv"
    again = client.put(f"/v1/sessions/{sid}/source", json={"header_row": 0}, headers=browser)
    assert again.status_code == 200 and again.json()["file"]["rows"] == 3
    assert [p.name for p in (tmp_path / "sessions" / sid).glob("source*")] == [state_file(tmp_path, sid)]


def state_file(tmp_path: Path, sid: str) -> str:
    return str(json.loads((tmp_path / "sessions" / sid / "meta.json").read_text(encoding="utf-8"))["file"]["stored"])


def test_two_uploads_at_once_both_get_an_answer_and_one_file_remains(
    tmp_path: Path, schema: Schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a clock that does not move: Windows before Python 3.13 reads the same time for 15 ms on end,
    # and two uploads once shared a scratch file named after it
    monkeypatch.setattr(time, "time_ns", lambda: 1_796_000_000_000_000_000)
    client = make(tmp_path, schema)
    for _ in range(4):
        sid, browser = start(client)
        answers: list[int] = []

        def send(sid: str = sid, browser: dict[str, str] = browser, answers: list[int] = answers) -> None:
            answers.append(
                client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", CSV)}, headers=browser).status_code
            )

        threads = [threading.Thread(target=send) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(answers) in ([200, 200], [200, 503])
        assert len(list((tmp_path / "sessions" / sid).glob("source*"))) == 1
        assert client.put(f"/v1/sessions/{sid}/source", json={}, headers=browser).status_code == 200


def test_awkward_file_names_are_only_ever_labels(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    for name in ("a.c?v", "a." + "x" * 300, "a.csv:stream", "..\\..\\evil.csv", "CON.csv", "a\x00b.csv"):
        sid, browser = start(client)
        response = client.put(f"/v1/sessions/{sid}/file", files={"file": (name, CSV)}, headers=browser)
        assert response.status_code == 200, (name, response.text)
        stored = [p.name for p in (tmp_path / "sessions" / sid).glob("source*")]
        assert len(stored) == 1 and stored[0].startswith("source-") and ":" not in stored[0]


def test_a_workbook_built_to_exhaust_memory_is_refused_over_http(tmp_path: Path, schema: Schema) -> None:
    book = openpyxl.Workbook()
    book.active["A1"], book.active["XFD1048576"] = "name", "x"
    buffer = io.BytesIO()
    book.save(buffer)
    client = make(tmp_path, schema)
    sid, browser = start(client)
    started = time.perf_counter()
    response = client.put(f"/v1/sessions/{sid}/file", files={"file": ("bomb.xlsx", buffer.getvalue())}, headers=browser)
    assert response.status_code == 422 and "the limit is 50,000,000" in response.json()["error"]["message"]
    assert time.perf_counter() - started < 5
    limits = client.get(f"/v1/sessions/{sid}", headers=browser).json()["limits"]
    assert limits["formats"] == ["csv", "xlsx", "xls"]


def test_the_state_sent_to_a_client_stays_small_whatever_the_cells_hold(tmp_path: Path, schema: Schema) -> None:
    book = openpyxl.Workbook()
    for _ in range(6):
        book.active.append(["x" * 32_000] * 200)
    buffer = io.BytesIO()
    book.save(buffer)
    client = make(tmp_path, schema)
    sid, browser = start(client)
    response = client.put(f"/v1/sessions/{sid}/file", files={"file": ("wide.xlsx", buffer.getvalue())}, headers=browser)
    assert response.status_code == 200 and len(response.content) < 1_000_000
    assert (tmp_path / "sessions" / sid / "meta.json").stat().st_size < 1_000_000


# -- the source step ---------------------------------------------------------------------------


def test_choosing_a_header_row_does_not_change_the_sheet_and_overrides_stick(tmp_path: Path, schema: Schema) -> None:
    book = openpyxl.Workbook()
    book.active.title = "Notes"
    book.active.append(["just notes"])
    data = book.create_sheet("Data")
    data.append(["exported today"])
    data.append(["Full Name", "E-mail"])
    data.append(["Ana Pop", "ana@example.com"])
    buffer = io.BytesIO()
    book.save(buffer)
    client = make(tmp_path, schema)
    sid, browser = start(client)
    client.put(f"/v1/sessions/{sid}/file", files={"file": ("two.xlsx", buffer.getvalue())}, headers=browser)
    chosen = client.put(f"/v1/sessions/{sid}/source", json={"sheet": "Data"}, headers=browser).json()
    assert chosen["file"]["sheet"] == "Data" and chosen["file"]["header_row"] == 1
    moved = client.put(f"/v1/sessions/{sid}/source", json={"header_row": 0}, headers=browser).json()
    assert moved["file"]["sheet"] == "Data" and moved["file"]["headers"][0] == "exported today"
    for bad in ({"header_row": -1}, {"header_row": True}, {"header_row": "first"}, {"sheet": "Nope"}):
        response = client.put(f"/v1/sessions/{sid}/source", json=bad, headers=browser)
        assert response.status_code == 422, (bad, response.text)

    polish = "imię;miasto\nŁukasz;Łódź\n".encode("cp1250")
    sid, browser = start(client, schema={"fields": [{"key": "imie", "aliases": ["imię"]}, {"key": "miasto"}]})
    first = client.put(f"/v1/sessions/{sid}/file", files={"file": ("pl.csv", polish)}, headers=browser).json()
    fixed = client.put(f"/v1/sessions/{sid}/source", json={"encoding": "cp1250"}, headers=browser).json()
    assert fixed["file"]["encoding"] == "cp1250" and fixed["file"]["preview"][0] == ["Łukasz", "Łódź"]
    kept = client.put(f"/v1/sessions/{sid}/source", json={"header_row": 0}, headers=browser).json()
    assert kept["file"]["encoding"] == "cp1250" and first["file"]["rows"] == 1
    assert client.put(f"/v1/sessions/{sid}/source", json={"encoding": "klingon"}, headers=browser).status_code == 422
    assert client.put(f"/v1/sessions/{sid}/source", json={"delimiter": ";;"}, headers=browser).status_code == 422


# -- review ------------------------------------------------------------------------------------


def test_several_values_are_replaced_with_one_validation(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    before = client.get(f"/v1/sessions/{sid}", headers=browser).json()["version"]
    body = {"field": "country", "replacements": [{"old": "Rumania", "new": "RO"}, {"old": "Germny", "new": "DE"}]}
    answer = client.post(f"/v1/sessions/{sid}/replace", json=body, headers=browser).json()
    assert answer["changed"] == 2 and answer["version"] == before + 1
    left = client.get(f"/v1/sessions/{sid}/issues", headers=browser).json()["issues"]
    assert [(i["field"], i["code"], i["count"]) for i in left if i["field"] == "country"] == [
        ("country", "not_a_choice", 1)
    ]


def test_a_replacement_cannot_be_used_to_write_gigabytes(tmp_path: Path) -> None:
    schema = Schema([Field("note")])
    session = ImportSession.create(tmp_path, schema)
    session.load_file(("note\n" + "x\n" * 300_000).encode(), filename="n.csv")
    session.set_mapping({"note": 0})
    with pytest.raises(BadInput, match="too long for the number of cells"):
        session.replace("note", "x", "y" * 30_000)
    _result, changed = session.replace("note", "x", "fine")
    assert changed == 300_000


def test_reading_while_another_request_writes_never_fails(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    rows = b"Full Name,E-mail,Country\n" + b"".join(b"P%d,p%d@example.com,Rumania\n" % (i, i) for i in range(3000))
    sid, browser = to_review(client, rows)
    stop = threading.Event()
    failures: list[str] = []
    reads = [0]

    def write() -> None:
        i = 0
        while not stop.is_set():
            i += 1
            r = client.patch(
                f"/v1/sessions/{sid}/cells",
                json={"edits": [{"row": i % 3000, "field": "name", "value": f"N{i}"}]},
                headers=browser,
            )
            if r.status_code not in (200, 503):
                failures.append(f"write {r.status_code} {r.text[:120]}")

    def read() -> None:
        while not stop.is_set():
            for url in (
                f"/v1/sessions/{sid}/rows?only=invalid&limit=50",
                f"/v1/sessions/{sid}/issues",
                f"/v1/sessions/{sid}",
            ):
                r = client.get(url, headers=browser)
                reads[0] += 1
                if r.status_code != 200:
                    failures.append(f"read {r.status_code} {r.text[:120]}")

    threads = [threading.Thread(target=write) for _ in range(2)] + [threading.Thread(target=read) for _ in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(6)
    stop.set()
    for thread in threads:
        thread.join()
    assert failures == [] and reads[0] > 50
    names = sorted(p.name for p in (tmp_path / "sessions" / sid).glob("*.parquet"))
    assert len(names) <= 9  # the current generation and at most one before it, never a growing pile


def test_fields_sharing_a_label_or_named_like_our_columns_still_export(tmp_path: Path) -> None:
    schema = Schema(
        [Field("a", label="Name"), Field("b", label="Name"), Field("c", label="Row"), Field("d", label="Problems")]
    )
    client = make(tmp_path, schema)
    sid, browser = start(client, schema=schema.to_dict())
    state = client.put(
        f"/v1/sessions/{sid}/file", files={"file": ("x.csv", b"a,b,c,d\n1,2,3,4\n")}, headers=browser
    ).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    client.post(f"/v1/sessions/{sid}/replace", json={"field": "a", "old": "1", "new": ""}, headers=browser)
    report = client.get(f"/v1/sessions/{sid}/rejected", params={"format": "csv"}, headers=browser)
    assert report.status_code == 200
    schema_required = Schema(
        [Field("a", label="Name", required=True), Field("b", label="Name"), Field("c", label="Row")]
    )
    sid, browser = start(client, schema=schema_required.to_dict())
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("x.csv", b"a,b,c\n,2,3\n")}, headers=browser).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    report = client.get(f"/v1/sessions/{sid}/rejected", params={"format": "csv"}, headers=browser)
    assert report.status_code == 200
    assert report.text.lstrip("﻿").splitlines()[0] == "Row,Name,Name (2),Row (2),Problems"


def test_the_result_an_on_commit_hook_receives_knows_its_row_numbers(tmp_path: Path, schema: Schema) -> None:
    seen: list[int] = []
    client = make(tmp_path, schema, on_commit=lambda _session, result: seen.append(result.first_row_number))
    content = b"Export\n\nFull Name,E-mail\nAna Pop,ana@example.com\n"
    sid, browser = to_review(client, content)
    assert client.post(f"/v1/sessions/{sid}/commit", json={}, headers=browser).status_code == 200
    assert seen == [4]


# -- who may do what ---------------------------------------------------------------------------


def test_only_the_host_deletes_a_committed_import_and_can_renew_a_token(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    refused = client.delete(f"/v1/sessions/{sid}", headers=browser)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "forbidden"
    assert client.get(f"/v1/sessions/{sid}/result", headers=HOST).status_code == 200
    assert client.post(f"/v1/sessions/{sid}/token", json={}, headers=browser).status_code == 403
    renewed = client.post(f"/v1/sessions/{sid}/token", json={"ttl_seconds": 120}, headers=HOST).json()
    fresh = {"Authorization": f"Bearer {renewed['token']}"}
    assert (
        renewed["expires_at"] - time.time() < 130
        and client.get(f"/v1/sessions/{sid}", headers=fresh).status_code == 200
    )
    assert client.delete(f"/v1/sessions/{sid}", headers=HOST).status_code == 204

    abandoned, abandoned_browser = to_review(client)
    assert client.delete(f"/v1/sessions/{abandoned}", headers=abandoned_browser).status_code == 204


def test_a_malformed_credential_is_unauthorized_not_a_crash(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, _ = start(client)
    for credential in ("rp1.abc.9999999999.é", "rp1.abc.².x", "rp1." + "a" * 5000, "rp1.a.b", "Bearer", "éé"):
        response = client.get(f"/v1/sessions/{sid}", headers={"Authorization": b"Bearer " + credential.encode("utf-8")})
        assert response.status_code == 401, (credential, response.status_code)


def test_a_stale_tab_cannot_remap_or_reupload_over_newer_work(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    state = client.get(f"/v1/sessions/{sid}", headers=browser).json()
    assert state["edited"] is False
    client.patch(
        f"/v1/sessions/{sid}/cells", json={"edits": [{"row": 0, "field": "name", "value": "Ana"}]}, headers=browser
    )
    assert client.get(f"/v1/sessions/{sid}", headers=browser).json()["edited"] is True
    stale = {"mapping": state["mapping"], "version": state["version"]}
    assert client.put(f"/v1/sessions/{sid}/mapping", json=stale, headers=browser).status_code == 409
    upload = client.put(
        f"/v1/sessions/{sid}/file",
        params={"version": state["version"]},
        files={"file": ("c.csv", CSV)},
        headers=browser,
    )
    assert upload.status_code == 409 and upload.json()["error"]["code"] == "version_conflict"
    assert client.get(f"/v1/sessions/{sid}/rows", headers=browser).json()["rows"][0]["values"]["name"] == "Ana"


def test_a_request_gives_up_on_a_held_session_quickly_and_health_always_answers(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema, lock_wait_seconds=0.3)
    sid, browser = to_review(client)
    holder = ImportSession.open(tmp_path / "sessions", sid)
    with holder.locked():
        started = time.perf_counter()
        busy = client.patch(
            f"/v1/sessions/{sid}/cells", json={"edits": [{"row": 0, "field": "name", "value": "x"}]}, headers=browser
        )
        waited = time.perf_counter() - started
        assert busy.status_code == 503 and busy.json()["error"]["code"] == "busy" and busy.headers["Retry-After"] == "1"
        assert waited < 3
        assert client.get("/v1/health").status_code == 200
        assert client.get(f"/v1/sessions/{sid}/rows", headers=browser).status_code == 200  # reading does not wait
    assert (
        client.patch(
            f"/v1/sessions/{sid}/cells", json={"edits": [{"row": 0, "field": "name", "value": "x"}]}, headers=browser
        ).status_code
        == 200
    )


def test_purging_never_removes_a_session_that_is_being_created(tmp_path: Path, schema: Schema) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "half-made").mkdir()  # another worker has made the directory and not yet written its state
    live = ImportSession.create(sessions, schema)
    assert purge_expired(sessions, 3600) == 0 and (sessions / "half-made").exists()
    assert purge_expired(sessions, 3600, now=time.time() + 7200) == 2
    assert not (sessions / live.id).exists() and not (sessions / "half-made").exists()


def test_what_the_widget_needs_to_know_is_in_the_answers(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = start(client)
    client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", CSV)}, headers=browser)

    # "auto" is the documented way to ask for the header row to be found again; it once answered 500
    for header_row in ("auto", 0, None):
        answer = client.put(f"/v1/sessions/{sid}/source", json={"header_row": header_row}, headers=browser)
        assert answer.status_code == 200, (header_row, answer.text)
    assert client.put(f"/v1/sessions/{sid}/source", json={"header_row": -1}, headers=browser).status_code == 422
    assert client.put(f"/v1/sessions/{sid}/source", json={"header_row": "2"}, headers=browser).status_code == 422
    client.put(f"/v1/sessions/{sid}/source", json={"header_row": "auto"}, headers=browser)

    # what was pinned is told apart from what was detected, and a pin can be taken back
    state = client.put(f"/v1/sessions/{sid}/source", json={"encoding": "cp1250"}, headers=browser).json()
    assert state["file"]["chosen"] == {"encoding": "cp1250"}
    state = client.put(f"/v1/sessions/{sid}/source", json={"encoding": "auto"}, headers=browser).json()
    assert state["file"]["chosen"] == {} and state["file"]["encoding"]

    # a browser learns when its token runs out; the host's key does not run out
    assert state["expires_at"] > time.time()
    assert "expires_at" not in client.get(f"/v1/sessions/{sid}", headers=HOST).json()

    mapping = {s["field"]: s["column"] for s in state["suggestions"]}
    state = client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": mapping}, headers=browser).json()
    assert state["edited"] is False
    change = {"field": "country", "old": "Rumania", "new": "Romania"}
    assert client.post(f"/v1/sessions/{sid}/replace", json=change, headers=browser).json()["edited"] is True
    assert client.post(f"/v1/sessions/{sid}/delete-rows", json={"invalid": True}, headers=browser).json()["edited"]


def test_the_widget_file_is_revalidated_rather_than_kept_for_an_hour(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    first = client.get("/widget/rowport.element.js")
    if first.status_code == 404:
        pytest.skip("the widget is not built in this checkout")
    assert first.headers["cache-control"] == "no-cache"
    again = client.get("/widget/rowport.element.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and not again.content
    assert client.get("/widget/rowport.element.js", headers={"If-None-Match": '"old"'}).status_code == 200
