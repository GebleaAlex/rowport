"""Server settings, from Python or from the environment."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..engine import Result
from ..schema import Schema
from ..session import ImportSession
from .auth import derive_secret

CommitHook = Callable[[ImportSession, Result], Any]


@dataclass(slots=True)
class ServerConfig:
    """How a rowport server behaves.

    ``api_keys`` belong to the host application's backend. With none set the server refuses to
    create sessions unless ``demo`` is on, which is meant for trying it out on a laptop.

    ``secret`` signs the browser's session tokens. Left empty it is derived from the API keys, so
    several workers agree without more configuration; set it to keep open sessions valid while
    keys are rotated.

    ``schemas`` are imports the server knows by name. ``allow_inline_schemas`` also lets a caller
    with an API key send a schema with the request, which is how non-Python hosts use it.

    Delivery of the clean rows: ``on_commit`` is called in-process (when the server is embedded in
    a Python application), ``webhook_url`` receives them in signed batches, and the host can always
    fetch them from ``/v1/sessions/{id}/result``.
    """

    data_dir: Path = Path("rowport-data")
    secret: str = ""
    api_keys: frozenset[str] = frozenset()
    demo: bool = False
    schemas: dict[str, Schema] = field(default_factory=dict)
    allow_inline_schemas: bool = True
    cors_origins: tuple[str, ...] = ()
    max_file_bytes: int = 100 * 1024 * 1024
    max_rows: int = 2_000_000
    max_columns: int = 500
    max_unpacked_bytes: int = 2 * 1024 * 1024 * 1024
    max_cells: int = 50_000_000  # rows x columns of a sheet's used range
    # workbook kinds accepted; .xlsb and .ods cannot be measured before they are opened, so they are opt-in
    workbook_formats: tuple[str, ...] = ("xlsx", "xls")
    lock_wait_seconds: float = 2.0  # how long a change waits for another change to the same session
    max_request_bytes: int = 8 * 1024 * 1024  # any request that is not a file upload
    max_concurrent_jobs: int = 4  # requests allowed to hold a whole file in memory at once
    job_wait_seconds: float = 10.0  # how long a request waits for a slot before 503
    docs: bool = True  # serve /docs and /openapi.json
    session_ttl_seconds: int = 24 * 3600
    on_commit: CommitHook | None = None
    webhook_url: str | None = None
    webhook_secret: str | None = None
    webhook_batch_rows: int = 5000
    webhook_timeout_seconds: float = 30.0
    browser_may_download_result: bool = False

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.api_keys = frozenset(self.api_keys)
        self.cors_origins = tuple(self.cors_origins)
        self.workbook_formats = tuple(f.lower().lstrip(".") for f in self.workbook_formats)
        unknown = set(self.workbook_formats) - {"xlsx", "xls", "xlsb", "ods"}
        if unknown:
            raise ValueError(f"unknown workbook format {sorted(unknown)[0]!r}; use xlsx, xls, xlsb or ods")
        if self.demo and self.api_keys:
            raise ValueError("demo mode turns authentication off; do not combine it with API keys")
        if not self.secret:
            self.secret = derive_secret(self.api_keys)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ServerConfig:
        """Read ``ROWPORT_*`` variables. Schemas come from ``ROWPORT_SCHEMA_DIR`` (one JSON file each)."""
        e = os.environ if env is None else env
        schemas: dict[str, Schema] = {}
        schema_dir = e.get("ROWPORT_SCHEMA_DIR")
        if schema_dir:
            # a mistyped path would otherwise start a server that knows no imports and says nothing
            if not Path(schema_dir).is_dir():
                raise ValueError(f"ROWPORT_SCHEMA_DIR is {schema_dir!r}, which is not a directory")
            for path in sorted(Path(schema_dir).glob("*.json")):
                loaded = Schema.load(path)
                schemas[loaded.name or path.stem] = loaded
        return cls(
            data_dir=Path(e.get("ROWPORT_DATA_DIR", "rowport-data")),
            secret=e.get("ROWPORT_SECRET", ""),
            api_keys=frozenset(k.strip() for k in e.get("ROWPORT_API_KEYS", "").split(",") if k.strip()),
            demo=_flag(e.get("ROWPORT_DEMO")),
            schemas=schemas,
            allow_inline_schemas=_flag(e.get("ROWPORT_ALLOW_INLINE_SCHEMAS", "1")),
            cors_origins=tuple(o.strip() for o in e.get("ROWPORT_CORS_ORIGINS", "").split(",") if o.strip()),
            max_file_bytes=int(e.get("ROWPORT_MAX_FILE_MB", "100")) * 1024 * 1024,
            max_rows=int(e.get("ROWPORT_MAX_ROWS", "2000000")),
            max_columns=int(e.get("ROWPORT_MAX_COLUMNS", "500")),
            max_unpacked_bytes=int(e.get("ROWPORT_MAX_UNPACKED_MB", "2048")) * 1024 * 1024,
            max_cells=int(e.get("ROWPORT_MAX_CELLS", "50000000")),
            workbook_formats=tuple(
                f.strip() for f in e.get("ROWPORT_WORKBOOK_FORMATS", "xlsx,xls").split(",") if f.strip()
            ),
            max_request_bytes=int(e.get("ROWPORT_MAX_REQUEST_MB", "8")) * 1024 * 1024,
            max_concurrent_jobs=int(e.get("ROWPORT_MAX_CONCURRENT_JOBS", "4")),
            job_wait_seconds=float(e.get("ROWPORT_JOB_WAIT_SECONDS", "10")),
            docs=_flag(e.get("ROWPORT_DOCS", "1")),
            session_ttl_seconds=int(e.get("ROWPORT_SESSION_TTL_SECONDS", str(24 * 3600))),
            webhook_url=e.get("ROWPORT_WEBHOOK_URL") or None,
            webhook_secret=e.get("ROWPORT_WEBHOOK_SECRET") or None,
            webhook_batch_rows=int(e.get("ROWPORT_WEBHOOK_BATCH_ROWS", "5000")),
            webhook_timeout_seconds=float(e.get("ROWPORT_WEBHOOK_TIMEOUT_SECONDS", "30")),
            browser_may_download_result=_flag(e.get("ROWPORT_BROWSER_MAY_DOWNLOAD_RESULT")),
        )


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")
