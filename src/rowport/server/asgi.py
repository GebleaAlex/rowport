"""``uvicorn rowport.server.asgi:app``: the server configured from ``ROWPORT_*`` variables."""

from __future__ import annotations

from .app import create_app

app = create_app()
