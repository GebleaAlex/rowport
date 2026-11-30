"""A complete host application in one file: what integrating rowport looks like.

    pip install "rowport[server]"
    python examples/host_app.py          # then open http://127.0.0.1:8000

The host keeps the API key. Its page asks the host for a session, the host creates one on the
rowport server (mounted here under /imports, but it could be another machine) and passes the
session token to the browser. When the user commits, ``save`` receives the clean rows.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from rowport import Schema
from rowport.server import ServerConfig, create_app

API_KEY = "a-secret-only-the-host-knows"
schema = Schema.load(Path(__file__).parent / "customers.schema.json")
customers: list[dict[str, object]] = []  # stands in for your database


def save(session, result) -> None:  # noqa: ANN001
    tenant = session.meta["metadata"]["tenant"]
    customers.extend({"tenant": tenant, **row} for row in result.rows())
    print(f"saved {result.valid_row_count} customers for {tenant}; {len(customers)} in total")


app = FastAPI()
app.mount(
    "/imports",
    create_app(ServerConfig(api_keys={API_KEY}, secret="change-me", schemas={"customers": schema}, on_commit=save)),
)


@app.post("/api/import-sessions")
async def start_import() -> dict[str, object]:
    """Called by the host's own page. A real application checks the user's login here."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://host") as rowport:
        response = await rowport.post(
            "/imports/v1/sessions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={"schema_name": "customers", "metadata": {"tenant": "acme"}},
        )
    response.raise_for_status()
    body = response.json()
    return {"id": body["id"], "token": body["token"]}


@app.get("/api/customers")
def list_customers() -> dict[str, object]:
    return {"count": len(customers), "first": customers[:5]}


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return """<!doctype html>
<meta charset="utf-8"><title>Customers</title>
<body style="font-family: system-ui; max-width: 1100px; margin: 2rem auto; padding: 0 1rem">
<h1>Customers</h1>
<p><button id="start">Import customers</button> <span id="count"></span></p>
<div id="importer"></div>
<script src="/imports/widget/rowport.element.js"></script>
<script>
  const show = async () => {
    const data = await (await fetch("/api/customers")).json();
    document.querySelector("#count").textContent = data.count + " customers in the database";
  };
  document.querySelector("#start").addEventListener("click", async () => {
    const session = await (await fetch("/api/import-sessions", { method: "POST" })).json();
    const element = document.createElement("rowport-importer");
    element.setAttribute("api-url", "/imports");
    element.setAttribute("session-id", session.id);
    element.setAttribute("token", session.token);
    element.addEventListener("rowport:complete", show);
    document.querySelector("#importer").replaceChildren(element);
  });
  show();
</script>
</body>"""


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
