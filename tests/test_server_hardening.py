"""What the server must hold up against: oversized bodies, failing hosts, several workers, busy periods."""

from __future__ import annotations

import io
import threading
import time
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient

from rowport import Schema
from rowport.server import ServerConfig, create_app, sign_webhook, verify_webhook

KEY = "host-key-for-tests"
HOST = {"Authorization": f"Bearer {KEY}"}
CSV = b"Full Name,E-mail\nAna Pop,ana@example.com\nBob Stone,bob@example\n"


def make(tmp_path: Path, schema: Schema, **settings: Any) -> TestClient:
    config = ServerConfig(data_dir=tmp_path, api_keys=frozenset({KEY}), schemas={"customers": schema}, **settings)
    return TestClient(create_app(config), raise_server_exceptions=False)


def start(client: TestClient, **body: Any) -> tuple[str, dict[str, str]]:
    data = client.post("/v1/sessions", json=body or {"schema_name": "customers"}, headers=HOST).json()
    return data["id"], {"Authorization": f"Bearer {data['token']}"}


def to_review(client: TestClient, content: bytes = CSV) -> tuple[str, dict[str, str]]:
    sid, browser = start(client)
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", content)}, headers=browser).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    return sid, browser


def test_an_upload_is_refused_by_its_declared_size_before_it_is_read(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema, max_file_bytes=10_000)
    sid, browser = start(client)
    huge = client.put(
        f"/v1/sessions/{sid}/file", files={"file": ("x.csv", b"a\n" + b"1\n" * 2_000_000)}, headers=browser
    )
    assert huge.status_code == 413 and huge.json()["error"]["code"] == "file_too_large"
    assert not list((tmp_path / "sessions" / sid).glob("upload-*"))  # nothing was written for it


def test_an_upload_without_a_declared_size_is_cut_off_at_the_limit(tmp_path: Path, schema: Schema) -> None:
    """Driven as raw ASGI, the way a real server streams a chunked upload: one piece at a time."""
    import asyncio
    import json

    client = make(tmp_path, schema, max_file_bytes=10_000)
    sid, browser = start(client)
    pieces = [b'--XX\r\nContent-Disposition: form-data; name="file"; filename="x.csv"\r\n\r\na\n']
    pieces += [b"1\n" * 32_768] * 400  # 400 x 64 KB = 25 MB, far over the limit
    pieces += [b"\r\n--XX--\r\n"]
    taken = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal taken
        taken += 1
        return {"type": "http.request", "body": pieces[taken - 1], "more_body": taken < len(pieces)}

    async def send(event: dict[str, Any]) -> None:
        sent.append(event)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": f"/v1/sessions/{sid}/file",
        "raw_path": f"/v1/sessions/{sid}/file".encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "headers": [
            (b"content-type", b"multipart/form-data; boundary=XX"),
            (b"authorization", browser["Authorization"].encode()),
            (b"transfer-encoding", b"chunked"),
        ],
    }
    asyncio.run(client.app(scope, receive, send))
    status = next(e["status"] for e in sent if e["type"] == "http.response.start")
    body = b"".join(e.get("body", b"") for e in sent if e["type"] == "http.response.body")
    assert status == 413 and json.loads(body)["error"]["code"] == "file_too_large"
    assert taken < 30  # it stopped pulling the stream at about 1 MB instead of taking all 25 MB


def test_other_requests_have_a_size_limit_too(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema, max_request_bytes=20_000)
    sid, browser = to_review(client)
    edits = {"edits": [{"row": 0, "field": "name", "value": "x" * 30_000}]}
    response = client.patch(f"/v1/sessions/{sid}/cells", json=edits, headers=browser)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"


def test_every_failure_has_the_same_shape(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    cases = [
        (client.get("/v1/nothing-here", headers=HOST), 404, "not_found"),
        (client.post(f"/v1/sessions/{sid}", headers=browser), 405, "method_not_allowed"),
        (
            client.patch(f"/v1/sessions/{sid}/cells", json={"edits": [{"row": "x", "field": "name"}]}, headers=browser),
            422,
            "invalid_request",
        ),
        (
            client.patch(
                f"/v1/sessions/{sid}/cells",
                json={"edits": [{"row": 0, "field": "name", "value": "x" * 40_000}]},
                headers=browser,
            ),
            422,
            "invalid_request",
        ),
        (
            client.patch(
                f"/v1/sessions/{sid}/cells",
                content=b"{not json",
                headers={**browser, "Content-Type": "application/json"},
            ),
            422,
            "invalid_request",
        ),
        (client.put(f"/v1/sessions/{sid}/source", json={"header_row": -1}, headers=browser), 422, "invalid_request"),
        (
            client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": {"nope": 0}}, headers=browser),
            422,
            "invalid_request",
        ),
        (client.get(f"/v1/sessions/{sid}/rows", params={"limit": 100_000}, headers=browser), 422, "invalid_request"),
        (client.get(f"/v1/sessions/{sid}/rows", params={"field": "nope"}, headers=browser), 422, "invalid_request"),
        (client.get(f"/v1/sessions/{sid}/result", params={"format": "exe"}, headers=HOST), 422, "invalid_request"),
    ]
    for response, status, code in cases:
        assert response.status_code == status, response.text
        error = response.json()["error"]
        assert error["code"] == code and isinstance(error["message"], str) and error["message"]


def test_a_crash_in_a_handler_is_logged_not_leaked(
    tmp_path: Path, schema: Schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(f"secret path {tmp_path}")

    monkeypatch.setattr("rowport.session.ImportSession.issue_summary", boom)
    response = client.get(f"/v1/sessions/{sid}/issues", headers=browser)
    assert response.status_code == 500 and response.json()["error"]["code"] == "internal"
    assert str(tmp_path) not in response.text and "secret" not in response.text


def test_when_the_host_cannot_save_nothing_is_committed_and_retrying_works(tmp_path: Path, schema: Schema) -> None:
    saved: list[int] = []
    failures = [RuntimeError("database is down: postgres://user:pw@db/app")]

    def save(_session: Any, result: Any) -> None:
        if failures:
            raise failures.pop()
        saved.append(result.valid_row_count)

    client = make(tmp_path, schema, on_commit=save)
    sid, browser = to_review(client)
    failed = client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "commit_failed"
    assert "postgres" not in failed.text
    assert client.get(f"/v1/sessions/{sid}", headers=browser).json()["status"] == "review"

    done = client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    again = client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    assert done.status_code == 200 and again.status_code == 200 and again.json()["status"] == "committed"
    assert saved == [1]  # once, although commit was called twice after the failure


def test_the_browser_never_sees_the_hosts_metadata(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = start(client, schema_name="customers", metadata={"tenant": "acme", "internal_user_id": 42})
    assert "metadata" not in client.get(f"/v1/sessions/{sid}", headers=browser).json()
    uploaded = client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", CSV)}, headers=browser).json()
    assert "metadata" not in uploaded and "acme" not in str(uploaded)
    assert client.get(f"/v1/sessions/{sid}", headers=HOST).json()["metadata"]["tenant"] == "acme"
    assert uploaded["limits"]["max_file_bytes"] > 0


def test_tokens_work_on_every_worker_without_configuring_a_secret(tmp_path: Path, schema: Schema) -> None:
    first, second = make(tmp_path, schema), make(tmp_path, schema)  # two processes sharing the data directory
    sid, browser = start(first)
    assert second.get(f"/v1/sessions/{sid}", headers=browser).status_code == 200
    stranger = TestClient(create_app(ServerConfig(data_dir=tmp_path, api_keys=frozenset({"another-key"}))))
    assert stranger.get(f"/v1/sessions/{sid}", headers=browser).status_code == 401


def test_demo_mode_cannot_be_combined_with_keys(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="demo mode"):
        ServerConfig(data_dir=tmp_path, demo=True, api_keys=frozenset({KEY}))


def test_a_full_server_says_busy_instead_of_piling_up_work(tmp_path: Path, schema: Schema) -> None:
    entered, release = threading.Event(), threading.Event()

    def slow_save(_session: Any, _result: Any) -> None:
        entered.set()
        release.wait(10)

    client = make(tmp_path, schema, on_commit=slow_save, max_concurrent_jobs=1, job_wait_seconds=0.1)
    first, first_browser = to_review(client)
    second, second_browser = to_review(client)
    commit = threading.Thread(
        target=lambda: client.post(f"/v1/sessions/{first}/commit", json={"allow_invalid": True}, headers=first_browser)
    )
    commit.start()
    assert entered.wait(10)
    try:
        busy = client.post(
            f"/v1/sessions/{second}/replace", json={"field": "name", "old": "x", "new": "y"}, headers=second_browser
        )
        assert busy.status_code == 503 and busy.json()["error"]["code"] == "busy" and busy.headers["Retry-After"] == "2"
        # reading is not held up by the work in progress
        assert client.get(f"/v1/sessions/{second}/rows", headers=second_browser).status_code == 200
    finally:
        release.set()
        commit.join(10)
    after = client.post(
        f"/v1/sessions/{second}/replace", json={"field": "name", "old": "x", "new": "y"}, headers=second_browser
    )
    assert after.status_code == 200


def test_answers_carry_no_store_and_nosniff(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    for response in (client.get(f"/v1/sessions/{sid}/rows", headers=browser), client.get("/v1/nothing", headers=HOST)):
        assert (
            response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
        )


def test_the_api_description_can_be_switched_off(tmp_path: Path, schema: Schema) -> None:
    assert make(tmp_path, schema).get("/openapi.json").status_code == 200
    quiet = make(tmp_path, schema, docs=False)
    assert quiet.get("/openapi.json").status_code == 404 and quiet.get("/docs").status_code == 404


def test_webhook_signatures_expire_and_detect_tampering() -> None:
    body = b'{"event":"import.rows"}'
    headers = sign_webhook("s3cret", body, now=1_000_000)
    signature, stamp = headers["X-Rowport-Signature"], headers["X-Rowport-Timestamp"]
    assert verify_webhook("s3cret", body, signature, stamp, now=1_000_100)
    assert not verify_webhook("s3cret", body, signature, stamp, now=1_000_000 + 301)  # replayed later
    assert not verify_webhook("s3cret", body + b" ", signature, stamp, now=1_000_000)
    assert not verify_webhook("other", body, signature, stamp, now=1_000_000)
    assert not verify_webhook("s3cret", body, signature, str(int(stamp) + 1), now=1_000_000)  # timestamp is signed too
    assert not verify_webhook("s3cret", body, None, None) and not verify_webhook("s3cret", body, signature, "soon")


def test_a_failed_delivery_can_be_sent_again(tmp_path: Path, schema: Schema, monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = [503, 503, 503, 503, 200, 200]  # four attempts fail, then the retry succeeds
    seen: list[str] = []

    class FakeResponse:
        def __init__(self, status: int) -> None:
            self.status_code = status

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None: ...
        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *_exc: Any) -> None: ...
        def post(self, _url: str, content: bytes, headers: dict[str, str]) -> FakeResponse:
            seen.append(headers["X-Rowport-Delivery"])
            return FakeResponse(outcomes.pop(0))

    import httpx

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    client = make(tmp_path, schema, webhook_url="https://host.example/hook", webhook_secret="s")
    sid, browser = to_review(client)
    client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    assert client.get(f"/v1/sessions/{sid}", headers=HOST).json()["delivery"]["state"] == "failed"
    assert (
        client.post(f"/v1/sessions/{sid}/deliver", headers=browser).status_code == 403
    )  # the host's call, not the browser's
    assert client.post(f"/v1/sessions/{sid}/deliver", headers=HOST).status_code == 200
    assert client.get(f"/v1/sessions/{sid}", headers=HOST).json()["delivery"]["state"] == "delivered"
    assert seen == [f"{sid}:1"] * 5 + [f"{sid}:completed"]  # one id per batch, the same on every attempt


def test_downloads_are_files_and_the_rejected_workbook_opens_safely(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    content = b"Full Name,E-mail\n=1+1,not-an-email\n@SUM(A1),also bad\nAna Pop,ana@example.com\n"
    sid, browser = to_review(client, content)
    report = client.get(f"/v1/sessions/{sid}/rejected", params={"format": "xlsx", "locale": "ro"}, headers=browser)
    assert report.status_code == 200 and "rejected-rows.xlsx" in report.headers["content-disposition"]
    sheet = openpyxl.load_workbook(io.BytesIO(report.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][:3] == ("Row", "Full name", "email")
    assert [r[1] for r in rows[1:]] == ["'=1+1", "'@SUM(A1)"]  # text, not formulas
    assert all(cell.data_type != "f" for row in sheet.iter_rows() for cell in row)
    assert "Trebuie să fie o adresă de e-mail" in rows[1][-1]

    client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser)
    first = client.get(f"/v1/sessions/{sid}/result", params={"format": "csv"}, headers=HOST)
    assert first.status_code == 200 and "Ana Pop,ana@example.com" in first.text
    assert (tmp_path / "sessions" / sid / "result.csv").exists()  # written once, then served from disk
    assert client.get(f"/v1/sessions/{sid}/result", params={"format": "csv"}, headers=HOST).content == first.content


def test_deleting_a_session_removes_the_upload(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    directory = tmp_path / "sessions" / sid
    assert list(directory.glob("source-*.csv"))
    assert client.delete(f"/v1/sessions/{sid}", headers=browser).status_code == 204
    assert not directory.exists()
    assert client.get(f"/v1/sessions/{sid}/rows", headers=browser).status_code == 404


def test_removing_rows_over_http_answers_and_is_audited(tmp_path: Path, schema: Schema) -> None:
    client = make(tmp_path, schema)
    sid, browser = to_review(client)
    one = client.post(f"/v1/sessions/{sid}/delete-rows", json={"rows": [0]}, headers=browser)
    assert one.status_code == 200 and one.json()["removed"] == 1 and one.json()["counts"]["rows"] == 1
    rest = client.post(f"/v1/sessions/{sid}/delete-rows", json={"invalid": True}, headers=browser)
    assert rest.status_code == 200 and rest.json()["removed"] == 1 and rest.json()["counts"]["rows"] == 0
    assert (tmp_path / "audit.log").read_text().count('"action": "delete_rows"') == 2


def test_a_schema_directory_that_is_not_there_stops_the_server_from_starting(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"ROWPORT_SCHEMA_DIR is .* not a directory"):
        ServerConfig.from_env({"ROWPORT_SCHEMA_DIR": str(tmp_path / "schemas-with-a-typo"), "ROWPORT_DEMO": "1"})
    (tmp_path / "schemas").mkdir()
    assert ServerConfig.from_env({"ROWPORT_SCHEMA_DIR": str(tmp_path / "schemas"), "ROWPORT_DEMO": "1"}).schemas == {}
