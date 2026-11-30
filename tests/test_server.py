from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from rowport import Schema
from rowport.server import ServerConfig, create_app, sign_session, verify_session, verify_webhook

KEY = "host-key-for-tests"
HOST = {"Authorization": f"Bearer {KEY}"}


@pytest.fixture
def committed() -> list[tuple[str, int]]:
    return []


@pytest.fixture
def client(tmp_path: Path, schema: Schema, committed: list[tuple[str, int]]) -> TestClient:
    config = ServerConfig(
        data_dir=tmp_path,
        secret="test-secret",
        api_keys=frozenset({KEY}),
        schemas={"customers": schema},
        max_file_bytes=64 * 1024,
        on_commit=lambda session, result: committed.append((session.id, result.valid_row_count)),
    )
    return TestClient(create_app(config))


def start(client: TestClient, **body: Any) -> tuple[str, dict[str, str]]:
    response = client.post("/v1/sessions", json=body or {"schema_name": "customers"}, headers=HOST)
    assert response.status_code == 201, response.text
    data = response.json()
    return data["id"], {"Authorization": f"Bearer {data['token']}"}


def test_the_whole_flow_as_a_browser(client: TestClient, messy_csv: bytes, committed: list[tuple[str, int]]) -> None:
    sid, browser = start(client, schema_name="customers", metadata={"tenant": "acme"})

    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("customers.csv", messy_csv)}, headers=browser).json()
    assert state["status"] == "mapping" and state["file"]["header_row"] == 2 and state["file"]["rows"] == 5
    assert {s["field"]: s["column"] for s in state["suggestions"]}["amount"] == 4

    state = client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser).json()
    assert state["status"] == "review" and state["counts"] == {"rows": 5, "invalid_rows": 4, "issues": 10}

    page = client.get(f"/v1/sessions/{sid}/rows", params={"only": "invalid", "locale": "ro"}, headers=browser).json()
    assert page["total"] == 4
    assert page["rows"][0]["issues"]["email"]["message"].startswith("Trebuie să fie o adresă de e-mail")

    issues = client.get(f"/v1/sessions/{sid}/issues", headers=browser).json()["issues"]
    assert [(i["field"], i["code"]) for i in issues][:3] == [
        ("name", "required"),
        ("email", "duplicate"),
        ("email", "not_an_email"),
    ]
    assert ("country", "not_a_choice", 1) in [(i["field"], i["code"], i["count"]) for i in issues]

    edit = {"edits": [{"row": 1, "field": "email", "value": "bob@example.com"}], "version": page["version"]}
    assert client.patch(f"/v1/sessions/{sid}/cells", json=edit, headers=browser).json()["counts"]["issues"] == 9
    assert client.patch(f"/v1/sessions/{sid}/cells", json=edit, headers=browser).status_code == 409  # stale version

    fixed = client.post(
        f"/v1/sessions/{sid}/replace", json={"field": "country", "old": "Rumania", "new": "RO"}, headers=browser
    ).json()
    assert fixed["changed"] == 1

    blocked = client.post(f"/v1/sessions/{sid}/commit", json={}, headers=browser)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "wrong_state"

    report = client.get(f"/v1/sessions/{sid}/rejected", params={"format": "csv"}, headers=browser)
    assert report.status_code == 200 and "Problems" in report.text

    done = client.post(f"/v1/sessions/{sid}/commit", json={"allow_invalid": True}, headers=browser).json()
    assert done["status"] == "committed" and done["committed"]["rows"] == 1 and done["committed"]["skipped"] == 4
    assert committed == [(sid, 1)]

    # the browser may not take the data out; the host may
    assert client.get(f"/v1/sessions/{sid}/result", headers=browser).status_code == 403
    rows = [json.loads(line) for line in client.get(f"/v1/sessions/{sid}/result", headers=HOST).text.splitlines()]
    assert rows == [
        {
            "name": "Ana Pop",
            "email": "ana@example.com",
            "country": "RO",
            "signup": "2024-12-31",
            "amount": "1234.50",
            "active": True,
            "seats": 3,
            "end": "2025-01-15",
        }
    ]
    audit = [
        json.loads(line)["action"] for line in (client.app.state.config.data_dir / "audit.log").read_text().splitlines()
    ]
    assert audit == ["create", "upload", "map", "edit", "replace", "download_rejected", "commit", "download_result"]
    assert "bob@example.com" not in (client.app.state.config.data_dir / "audit.log").read_text()


def test_who_may_do_what(client: TestClient, messy_csv: bytes) -> None:
    assert client.get("/v1/health").json()["status"] == "ok"
    assert client.post("/v1/sessions", json={"schema_name": "customers"}).status_code == 401
    assert (
        client.post("/v1/sessions", json={"schema_name": "customers"}, headers={"X-Api-Key": "wrong"}).status_code
        == 401
    )

    first, first_browser = start(client)
    second, _ = start(client)
    # a session token cannot create sessions, list schemas or open another session
    assert client.post("/v1/sessions", json={"schema_name": "customers"}, headers=first_browser).status_code == 403
    assert client.get("/v1/schemas", headers=first_browser).status_code == 403
    assert client.get(f"/v1/sessions/{second}", headers=first_browser).status_code == 403
    assert client.get(f"/v1/sessions/{first}", headers=first_browser).status_code == 200
    assert client.get("/v1/sessions/nope", headers=HOST).status_code == 404
    assert client.get("/v1/sessions/..%2F..%2Fetc", headers=HOST).status_code == 404


def test_tokens_expire_and_cannot_be_forged() -> None:
    token, expires = sign_session("s3cret", "abc", 60, now=1000)
    assert expires == 1060
    assert verify_session("s3cret", token, now=1059) == "abc"
    assert verify_session("s3cret", token, now=1061) is None
    assert verify_session("other", token, now=1000) is None
    assert verify_session("s3cret", token.replace(".abc.", ".abd."), now=1000) is None
    assert verify_session("s3cret", "garbage") is None


def test_inline_schemas_limits_and_bad_input(client: TestClient) -> None:
    sid, browser = start(client, schema={"fields": [{"key": "n", "type": "integer"}]})
    assert client.post("/v1/sessions", json={"schema": {"fields": [{"key": "1bad"}]}}, headers=HOST).status_code == 422
    assert client.post("/v1/sessions", json={"schema_name": "nope"}, headers=HOST).status_code == 404

    too_big = client.put(
        f"/v1/sessions/{sid}/file", files={"file": ("x.csv", b"n\n" + b"1\n" * 60_000)}, headers=browser
    )
    assert too_big.status_code == 413 and too_big.json()["error"]["code"] == "file_too_large"

    not_a_table = client.put(
        f"/v1/sessions/{sid}/file", files={"file": ("x.xlsx", b"PK\x03\x04 nope")}, headers=browser
    )
    assert not_a_table.status_code == 422 and not_a_table.json()["error"]["code"] == "unreadable_file"

    assert client.get(f"/v1/sessions/{sid}/rows", headers=browser).status_code == 409  # nothing to review yet
    assert client.delete(f"/v1/sessions/{sid}", headers=browser).status_code == 204
    assert client.get(f"/v1/sessions/{sid}", headers=HOST).status_code == 404


def test_the_webhook_gets_signed_batches(tmp_path: Path, schema: Schema, monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[tuple[dict[str, Any], str]] = []
    deliveries: list[str] = []

    class FakeResponse:
        status_code = 200

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None: ...
        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *_exc: Any) -> None: ...
        def post(self, url: str, content: bytes, headers: dict[str, str]) -> FakeResponse:
            assert url == "https://host.example/hooks/import"
            stamp = headers["X-Rowport-Timestamp"]
            expected = "sha256=" + hmac.new(b"hook-secret", stamp.encode() + b"." + content, hashlib.sha256).hexdigest()
            assert headers["X-Rowport-Signature"] == expected
            assert verify_webhook("hook-secret", content, headers["X-Rowport-Signature"], stamp)
            deliveries.append(headers["X-Rowport-Delivery"])
            received.append((json.loads(content), headers["X-Rowport-Signature"]))
            return FakeResponse()

    import httpx

    monkeypatch.setattr(httpx, "Client", FakeClient)
    config = ServerConfig(
        data_dir=tmp_path,
        api_keys=frozenset({KEY}),
        schemas={"customers": schema},
        webhook_url="https://host.example/hooks/import",
        webhook_secret="hook-secret",
        webhook_batch_rows=2,
    )
    client = TestClient(create_app(config))
    sid, browser = start(client, schema_name="customers", metadata={"tenant": "acme"})
    content = "Full Name,E-mail\n" + "".join(f"P{i},p{i}@example.com\n" for i in range(5))
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("x.csv", content.encode())}, headers=browser).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    client.post(f"/v1/sessions/{sid}/commit", json={}, headers=browser)

    events = [body for body, _ in received]
    assert [e["event"] for e in events] == ["import.rows"] * 3 + ["import.completed"]
    assert [len(e["rows"]) for e in events[:3]] == [2, 2, 1] and events[0]["metadata"] == {"tenant": "acme"}
    assert events[0]["rows"][0]["email"] == "p0@example.com" and events[3]["rows"] == 5
    assert client.get(f"/v1/sessions/{sid}", headers=HOST).json()["delivery"]["state"] == "delivered"


def test_demo_mode_needs_no_key(tmp_path: Path, schema: Schema) -> None:
    client = TestClient(create_app(ServerConfig(data_dir=tmp_path, demo=True, schemas={"customers": schema})))
    assert client.post("/v1/sessions", json={"schema_name": "customers"}).status_code == 201
    assert "post" in client.get("/openapi.json").json()["paths"]["/v1/sessions"]


def test_messages_that_reach_the_browser_are_finished_and_private(client: TestClient, messy_csv: bytes) -> None:
    sid, browser = start(client)
    state = client.put(f"/v1/sessions/{sid}/file", files={"file": ("c.csv", messy_csv)}, headers=browser).json()
    client.put(f"/v1/sessions/{sid}/mapping", json={"mapping": state["mapping"]}, headers=browser)
    for locale in ("en", "ro"):
        issues = client.get(f"/v1/sessions/{sid}/issues", params={"locale": locale}, headers=browser).json()["issues"]
        rows = client.get(f"/v1/sessions/{sid}/rows", params={"locale": locale}, headers=browser).json()["rows"]
        messages = [i["message"] for i in issues] + [c["message"] for r in rows for c in r["issues"].values()]
        assert messages and not [m for m in messages if "{" in m]

    other, other_browser = start(client)
    broken = client.put(
        f"/v1/sessions/{other}/file", files={"file": ("x.xlsx", b"PK\x03\x04 not a workbook")}, headers=other_browser
    )
    text = broken.json()["error"]["message"]
    assert broken.status_code == 422 and other not in text and "sessions" not in text and "\\" not in text
