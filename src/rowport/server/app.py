"""The HTTP API: everything the widget does, and everything a host in another language needs.

Handlers are plain functions, so FastAPI runs them on its thread pool; the heavy work is in
Polars, which releases the GIL. State lives in the session directory, never in the process, so any
worker can serve any request.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictInt
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__
from ..engine import iso_timestamps
from ..export import REPORT_FORMATS, RESULT_FORMATS, write_rejected, write_result
from ..reader import ReadError
from ..schema import Schema, SchemaError
from ..session import BadInput, ImportSession, SessionBusy, SessionError, SessionGone, VersionConflict
from .auth import key_matches, key_name, sign_session, sign_webhook, verify_session
from .config import ServerConfig

log = logging.getLogger("rowport")
audit_log = logging.getLogger("rowport.audit")
_STATIC = Path(__file__).parent / "static"
_MULTIPART_OVERHEAD = 1024 * 1024  # boundaries and headers around the file in an upload request
_CELL = 32_767  # the longest text Excel itself allows in a cell

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
AsgiApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        self.status, self.code, self.message, self.headers = status, code, message, headers


class Caller(BaseModel):
    """Who is asking: the host's backend (``session`` is ``None``) or a browser tied to one session."""

    name: str
    session: str | None = None
    expires_at: int | None = None  # of a browser's token

    @property
    def is_host(self) -> bool:
        return self.session is None


class CreateSession(BaseModel):
    schema_name: str | None = Field(default=None, max_length=200, description="An import the server knows by name.")
    schema_: dict[str, Any] | None = Field(default=None, alias="schema", description="Or the schema itself.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Returned to the host with the result. Never sent to the browser.",
    )
    ttl_seconds: int | None = Field(default=None, ge=60)


class SourceChoice(BaseModel):
    sheet: str | StrictInt | None = Field(default=None, description="Left out: stay on the current sheet.")
    # the bound belongs to the number alone: on the whole field it is also applied to "auto"
    header_row: Annotated[int, Field(strict=True, ge=0)] | Literal["auto"] | None = "auto"
    delimiter: str | None = Field(
        default=None, max_length=4, description='One character, or "auto". Left out: keep what was used.'
    )
    encoding: str | None = Field(
        default=None, max_length=40, description='Such as "cp1250", or "auto". Left out: keep what was used.'
    )
    version: int | None = None


class MappingChoice(BaseModel):
    mapping: dict[str, StrictInt | None]
    version: int | None = None


class CellEdit(BaseModel):
    row: StrictInt = Field(ge=0, lt=2**32)
    field: str = Field(max_length=200)
    value: str | None = Field(default=None, max_length=_CELL)


class CellEdits(BaseModel):
    edits: list[CellEdit] = Field(max_length=10_000)
    version: int | None = None


class Pair(BaseModel):
    old: str | None = Field(default=None, max_length=_CELL)
    new: str | None = Field(default=None, max_length=_CELL)


class Replacement(BaseModel):
    field: str = Field(max_length=200)
    old: str | None = Field(default=None, max_length=_CELL)
    new: str | None = Field(default=None, max_length=_CELL)
    replacements: list[Pair] | None = Field(
        default=None, max_length=1000, description="Several values at once, instead of 'old' and 'new'."
    )
    version: int | None = None


class RowDeletion(BaseModel):
    rows: list[int] = Field(default_factory=list, max_length=100_000)
    invalid: bool = False
    version: int | None = None


class TokenRequest(BaseModel):
    ttl_seconds: int | None = Field(default=None, ge=60)


class Commit(BaseModel):
    allow_invalid: bool = False
    version: int | None = None


def create_app(config: ServerConfig | None = None) -> FastAPI:
    """Build the server. Mount it in a larger application, or run it with ``rowport serve``."""
    cfg = config or ServerConfig.from_env()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    sessions_dir = cfg.data_dir / "sessions"
    sessions_dir.mkdir(exist_ok=True)
    audit_lock = threading.Lock()
    jobs = threading.BoundedSemaphore(max(1, cfg.max_concurrent_jobs))
    if cfg.demo:
        log.warning("rowport is in demo mode: no authentication, any origin. Do not expose this server.")
    if cfg.webhook_url and not cfg.webhook_secret:
        log.warning("rowport has a webhook but no ROWPORT_WEBHOOK_SECRET: deliveries are not signed.")

    app = FastAPI(
        title="rowport",
        version=__version__,
        description="Spreadsheet imports: upload, map columns, review and fix, receive clean rows.",
        docs_url="/docs" if cfg.docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if cfg.docs else None,
    )
    app.state.config = cfg
    # outermost first: refuse oversized bodies before anything reads them
    app.add_middleware(_Headers)
    app.add_middleware(
        _BodyLimit,
        upload_bytes=cfg.max_file_bytes + _MULTIPART_OVERHEAD,
        other_bytes=cfg.max_request_bytes,
        upload_message=_too_large(cfg),
    )
    if cfg.cors_origins or cfg.demo:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins) or ["*"],
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["Content-Disposition", "Retry-After"],
        )

    # -- every failure has the same shape: {"error": {"code", "message"}} -----------------------

    @app.exception_handler(ApiError)
    def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return _problem(exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(VersionConflict)
    def _conflict(_request: Request, exc: VersionConflict) -> JSONResponse:
        return _problem(409, "version_conflict", str(exc))

    @app.exception_handler(SessionBusy)
    def _busy(_request: Request, exc: SessionBusy) -> JSONResponse:
        return _problem(503, "busy", str(exc), {"Retry-After": "1"})

    @app.exception_handler(BadInput)
    def _bad_input(_request: Request, exc: BadInput) -> JSONResponse:
        return _problem(422, "invalid_request", str(exc))

    @app.exception_handler(SessionGone)
    def _gone(_request: Request, exc: SessionGone) -> JSONResponse:
        return _problem(404, "not_found", "There is no such session; it may have expired.")

    @app.exception_handler(SessionError)
    def _state(_request: Request, exc: SessionError) -> JSONResponse:
        return _problem(409, "wrong_state", str(exc))

    @app.exception_handler(ReadError)
    def _unreadable(_request: Request, exc: ReadError) -> JSONResponse:
        return _problem(422, "unreadable_file", str(exc))

    @app.exception_handler(SchemaError)
    def _bad_schema(_request: Request, exc: SchemaError) -> JSONResponse:
        return _problem(422, "invalid_schema", str(exc))

    @app.exception_handler(RequestValidationError)
    def _invalid(_request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
        return _problem(
            422, "invalid_request", f"{where}: {first.get('msg', 'invalid')}" if where else "Invalid request."
        )

    @app.exception_handler(StarletteHTTPException)
    def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large"}
        code = getattr(exc, "code", None) or codes.get(exc.status_code, "invalid_request")
        return _problem(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    def _crash(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return _problem(500, "internal", "Something went wrong on the server. It has been logged.")

    # -- who is calling -------------------------------------------------------------------------

    def caller(
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> Caller:
        credential = x_api_key
        if credential is None and authorization and authorization.lower().startswith("bearer "):
            credential = authorization[7:].strip()
        if credential:
            if cfg.api_keys and key_matches(credential, cfg.api_keys):
                return Caller(name=key_name(credential))
            session_id = verify_session(cfg.secret, credential)
            if session_id is not None:
                return Caller(name="browser", session=session_id, expires_at=int(credential.split(".")[2]))
            raise ApiError(401, "unauthorized", "The API key or session token is not valid, or the token has expired.")
        if cfg.demo:
            return Caller(name="demo")
        raise ApiError(401, "unauthorized", "Send an API key or a session token in the Authorization header.")

    def host(who: Caller = Depends(caller)) -> Caller:
        if not who.is_host:
            raise ApiError(403, "forbidden", "This needs the host application's API key, not a session token.")
        return who

    def opened(session_id: str, who: Caller = Depends(caller)) -> ImportSession:
        if who.session is not None and who.session != session_id:
            raise ApiError(403, "forbidden", "This token opens a different session.")
        try:
            return ImportSession.open(sessions_dir, session_id)
        except KeyError:
            raise ApiError(404, "not_found", "There is no such session; it may have expired.") from None

    def audit(session_id: str, action: str, who: str, **detail: Any) -> None:
        """One line per change: who did what to which session. Never cell contents."""
        line = json.dumps({"at": round(time.time(), 3), "session": session_id, "action": action, "by": who, **detail})
        audit_log.info(line)
        with audit_lock, (cfg.data_dir / "audit.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    @contextlib.contextmanager
    def heavy() -> Iterator[None]:
        """Admit one more piece of work that loads a whole file, or say the server is busy.

        Each such request can hold a file's worth of memory, so their number is bounded rather than
        left to however many requests happen to arrive at once.
        """
        if not jobs.acquire(timeout=cfg.job_wait_seconds):
            raise ApiError(
                503, "busy", "The server is busy with other imports; try again shortly.", {"Retry-After": "2"}
            )
        try:
            yield
        finally:
            jobs.release()

    def state(session: ImportSession, locale: str | None, who: Caller) -> dict[str, Any]:
        out = session.describe()
        if not who.is_host:
            del out["metadata"]  # the host's own bookkeeping (tenant, user) is not the browser's business
            out["expires_at"] = who.expires_at  # so the page can warn before its token runs out
        out["limits"] = {
            "max_file_bytes": cfg.max_file_bytes,
            "max_rows": cfg.max_rows,
            "max_columns": cfg.max_columns,
            "formats": ["csv", *cfg.workbook_formats],
        }
        if session.status in ("review", "committed"):
            out["notes"] = session.notes(locale=locale)
        if "delivery" in session.meta:
            out["delivery"] = session.meta["delivery"]
        return out

    def changed_state(session: ImportSession) -> dict[str, Any]:
        """What a correction changes, without sending the whole state again."""
        return {"version": session.version, "counts": session.meta["counts"], "edited": session.edited}

    # -- service --------------------------------------------------------------------------------

    @app.get("/v1/health", tags=["service"])
    async def health() -> dict[str, str]:  # async: answered on the event loop, even when every worker thread is busy
        return {"status": "ok", "version": __version__}

    @app.get("/v1/schemas", tags=["service"])
    def schemas(_who: Caller = Depends(host)) -> dict[str, Any]:
        """The imports this server knows by name."""
        return {"schemas": {name: s.to_dict() for name, s in cfg.schemas.items()}}

    # -- sessions -------------------------------------------------------------------------------

    @app.post("/v1/sessions", status_code=201, tags=["sessions"])
    def create_session(body: CreateSession, who: Caller = Depends(host)) -> dict[str, Any]:
        """Start an import. Returns the session and a token to hand to the browser."""
        if body.schema_ is not None:
            if not cfg.allow_inline_schemas:
                raise ApiError(403, "forbidden", "This server only accepts schemas it knows by name.")
            schema = Schema.from_dict(body.schema_)
        elif body.schema_name is not None:
            if body.schema_name not in cfg.schemas:
                raise ApiError(404, "unknown_schema", f"There is no schema named {body.schema_name!r}.")
            schema = cfg.schemas[body.schema_name]
        else:
            raise ApiError(422, "invalid_request", "Send either 'schema_name' or 'schema'.")
        _purge_expired(sessions_dir, cfg.session_ttl_seconds)
        session = ImportSession.create(
            sessions_dir,
            schema,
            metadata=body.metadata,
            limits={
                "max_rows": cfg.max_rows,
                "max_columns": cfg.max_columns,
                "max_unpacked_bytes": cfg.max_unpacked_bytes,
                "max_cells": cfg.max_cells,
                "formats": list(cfg.workbook_formats),
            },
        )
        ttl = min(body.ttl_seconds or cfg.session_ttl_seconds, cfg.session_ttl_seconds)
        token, expires = sign_session(cfg.secret, session.id, ttl)
        audit(session.id, "create", who.name, schema=schema.name)
        return {**state(session, None, who), "token": token, "expires_at": expires}

    @app.get("/v1/sessions/{session_id}", tags=["sessions"])
    def read_session(
        session: ImportSession = Depends(opened), who: Caller = Depends(caller), locale: str | None = None
    ) -> dict[str, Any]:
        return state(session, locale, who)

    @app.delete("/v1/sessions/{session_id}", status_code=204, tags=["sessions"])
    def delete_session(session: ImportSession = Depends(opened), who: Caller = Depends(caller)) -> Response:
        """Remove the session and every file in it, including the upload.

        The browser may abandon an import this way. Once the import is committed, only the host may
        delete it: the rows may not have reached it yet.
        """
        if session.status == "committed" and not who.is_host:
            raise ApiError(403, "forbidden", "A committed import can only be deleted by the host application.")
        session.delete()
        audit(session.id, "delete", who.name)
        return Response(status_code=204)

    @app.put("/v1/sessions/{session_id}/file", tags=["steps"])
    def upload(
        file: UploadFile = File(...),
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        locale: str | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Step 1: attach the file. The answer includes the detected header row and a suggested mapping."""
        # a random name, not the clock: on some systems two uploads in the same 15 ms read the same time
        scratch = session.directory / f"upload-{secrets.token_hex(8)}.tmp"
        size = 0
        try:
            with scratch.open("wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > cfg.max_file_bytes:
                        raise ApiError(413, "file_too_large", _too_large(cfg))
                    out.write(chunk)
            name = Path(file.filename or "upload.csv").name[:255] or "upload.csv"
            with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
                session.load_file(scratch, filename=name, move=True, expected_version=version)
        finally:
            scratch.unlink(missing_ok=True)
        audit(session.id, "upload", who.name, bytes=size, rows=session.meta["counts"]["rows"])
        return state(session, locale, who)

    @app.put("/v1/sessions/{session_id}/source", tags=["steps"])
    def choose_source(
        body: SourceChoice,
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        locale: str | None = None,
    ) -> dict[str, Any]:
        """Pick another sheet, or say which row holds the column names."""
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            session.set_source(
                sheet=body.sheet,
                header_row=body.header_row,
                delimiter=body.delimiter,
                encoding=body.encoding,
                expected_version=body.version,
            )
        audit(session.id, "source", who.name, rows=session.meta["counts"]["rows"])
        return state(session, locale, who)

    @app.put("/v1/sessions/{session_id}/mapping", tags=["steps"])
    def choose_mapping(
        body: MappingChoice,
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        locale: str | None = None,
    ) -> dict[str, Any]:
        """Step 2: say which column feeds each field. Validates every row and moves to review."""
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            session.set_mapping(body.mapping, expected_version=body.version)
        audit(session.id, "map", who.name, **session.meta["counts"])
        return state(session, locale, who)

    @app.get("/v1/sessions/{session_id}/rows", tags=["review"])
    def rows(
        session: ImportSession = Depends(opened),
        offset: int = Query(0, ge=0, le=2**40),
        limit: int = Query(100, ge=1, le=1000),
        only: str = Query("all", pattern="^(all|invalid|valid)$"),
        field: str | None = Query(None, max_length=200),
        code: str | None = Query(None, max_length=50),
        search: str | None = Query(None, max_length=200),
        locale: str | None = None,
    ) -> dict[str, Any]:
        """A window of rows as the user sees them, with the issue of each cell."""
        page = session.page(offset=offset, limit=limit, only=only, field=field, code=code, search=search, locale=locale)
        return {**page, "version": session.version, "counts": session.meta["counts"]}

    @app.get("/v1/sessions/{session_id}/issues", tags=["review"])
    def issues(session: ImportSession = Depends(opened), locale: str | None = None) -> dict[str, Any]:
        """Issues grouped by field and kind, with the values behind them, for fixing in bulk."""
        return {
            "issues": session.issue_summary(locale=locale),
            "notes": session.notes(locale=locale),
            "counts": session.meta["counts"],
            "version": session.version,
        }

    @app.patch("/v1/sessions/{session_id}/cells", tags=["review"])
    def edit_cells(
        body: CellEdits, session: ImportSession = Depends(opened), who: Caller = Depends(caller)
    ) -> dict[str, Any]:
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            session.edit_cells([e.model_dump() for e in body.edits], expected_version=body.version)
        audit(session.id, "edit", who.name, cells=len(body.edits), **session.meta["counts"])
        return changed_state(session)

    @app.post("/v1/sessions/{session_id}/replace", tags=["review"])
    def replace(
        body: Replacement, session: ImportSession = Depends(opened), who: Caller = Depends(caller)
    ) -> dict[str, Any]:
        """Change every cell of a field that holds one value into another."""
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            pairs = [(p.old, p.new) for p in body.replacements] if body.replacements else [(body.old, body.new)]
            _result, changed = session.replace_many(body.field, pairs, expected_version=body.version)
        audit(session.id, "replace", who.name, field=body.field, cells=changed, **session.meta["counts"])
        return {"changed": changed, **changed_state(session)}

    @app.post("/v1/sessions/{session_id}/delete-rows", tags=["review"])
    def delete_rows(
        body: RowDeletion, session: ImportSession = Depends(opened), who: Caller = Depends(caller)
    ) -> dict[str, Any]:
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            _result, removed = session.delete_rows(body.rows, invalid=body.invalid, expected_version=body.version)
        audit(session.id, "delete_rows", who.name, removed=removed, **session.meta["counts"])
        return {"removed": removed, **changed_state(session)}

    @app.post("/v1/sessions/{session_id}/commit", tags=["steps"])
    def commit(
        body: Commit,
        background: BackgroundTasks,
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        locale: str | None = None,
    ) -> dict[str, Any]:
        """Step 3: finish. The clean rows go to the host by callback or webhook, and stay fetchable.

        Safe to repeat: committing a committed session returns it unchanged.
        """
        hook = cfg.on_commit
        with heavy(), session.locked(wait_seconds=cfg.lock_wait_seconds):
            if session.status == "committed":
                return state(session, locale, who)
            try:
                session.commit(
                    allow_invalid=body.allow_invalid,
                    expected_version=body.version,
                    before=(lambda result: hook(session, result)) if hook is not None else None,
                )
            except SessionError:
                raise
            except Exception:
                # the host's own code failed; the session is still in review, so nothing is half-imported
                log.exception("on_commit failed for session %s", session.id)
                raise ApiError(
                    502, "commit_failed", "The application could not save the imported rows. Nothing was imported."
                ) from None
            if cfg.webhook_url:
                session.meta["delivery"] = {"state": "pending", "since": time.time()}
                session._save()
        audit(session.id, "commit", who.name, **session.meta["committed"])
        if cfg.webhook_url:
            background.add_task(_deliver, cfg, sessions_dir, session.id)
        return state(session, locale, who)

    @app.post("/v1/sessions/{session_id}/token", tags=["sessions"])
    def renew_token(
        body: TokenRequest, session: ImportSession = Depends(opened), who: Caller = Depends(host)
    ) -> dict[str, Any]:
        """A fresh browser token for a session that exists, e.g. when the user comes back the next day."""
        ttl = min(body.ttl_seconds or cfg.session_ttl_seconds, cfg.session_ttl_seconds)
        token, expires = sign_session(cfg.secret, session.id, ttl)
        audit(session.id, "token", who.name)
        return {"id": session.id, "token": token, "expires_at": expires}

    @app.post("/v1/sessions/{session_id}/deliver", tags=["steps"])
    def deliver_again(
        background: BackgroundTasks, session: ImportSession = Depends(opened), who: Caller = Depends(host)
    ) -> dict[str, Any]:
        """Send a committed import to the webhook again, after a failed or interrupted delivery."""
        if session.status != "committed":
            raise ApiError(409, "wrong_state", "The import has not been committed yet.")
        if not cfg.webhook_url:
            raise ApiError(409, "wrong_state", "This server has no webhook configured.")
        with session.locked(wait_seconds=cfg.lock_wait_seconds):
            session.meta["delivery"] = {"state": "pending", "since": time.time()}
            session._save()
        audit(session.id, "redeliver", who.name)
        background.add_task(_deliver, cfg, sessions_dir, session.id)
        return state(session, None, who)

    # -- files out ------------------------------------------------------------------------------

    @app.get("/v1/sessions/{session_id}/result", tags=["files"])
    def result(
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        format: str = Query("jsonl", pattern="^(jsonl|csv|parquet)$"),
    ) -> Response:
        """The clean, typed rows of a committed import. For the host's backend."""
        if not who.is_host and not cfg.browser_may_download_result:
            raise ApiError(403, "forbidden", "The result is for the host application's API key.")
        if session.status != "committed":
            raise ApiError(409, "wrong_state", "The import has not been committed yet.")
        with heavy():
            path = write_result(session, format)
        audit(session.id, "download_result", who.name, format=format)
        return FileResponse(path, media_type=RESULT_FORMATS[format], filename=f"import-{session.id}.{format}")

    @app.get("/v1/sessions/{session_id}/rejected", tags=["files"])
    def rejected(
        session: ImportSession = Depends(opened),
        who: Caller = Depends(caller),
        format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
        locale: str | None = None,
    ) -> Response:
        """The rows that still have issues, with a column explaining each, to fix and re-upload."""
        if session.status not in ("review", "committed"):
            raise ApiError(409, "wrong_state", "The import has not been validated yet.")
        with heavy():
            path = write_rejected(session, format, locale=locale)
        audit(session.id, "download_rejected", who.name, format=format)
        return FileResponse(path, media_type=REPORT_FORMATS[format], filename=f"rejected-rows.{format}")

    # -- the widget, served for convenience -----------------------------------------------------

    @app.get("/widget/{name}", include_in_schema=False)
    def widget(name: str, request: Request) -> Response:
        target = _STATIC / Path(name).name
        if not target.is_file():
            raise ApiError(404, "not_found", "The widget is not built into this installation.")
        # the file keeps its name across versions, so a browser asks each time whether its copy is
        # still the current one; after an upgrade nobody runs yesterday's widget against today's API
        stat = target.stat()
        headers = {"Cache-Control": "no-cache", "ETag": f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'}
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return FileResponse(target, headers=headers)

    if cfg.demo:

        @app.get("/", include_in_schema=False)
        def demo() -> Response:
            if not (_STATIC / "demo.html").is_file():
                raise ApiError(404, "not_found", "The demo page is not built: run `npm run build` in web/.")
            return FileResponse(_STATIC / "demo.html")

    return app


# -- middleware ---------------------------------------------------------------------------------


class _TooLarge(StarletteHTTPException):
    """Raised from inside the body stream; an HTTPException so FastAPI's body parser lets it through."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(413, message)
        self.code = code


class _BodyLimit:
    """Refuse a request body that is too large before, or while, it is being received.

    Without this the multipart parser would write a 50 GB upload to disk before any handler had
    the chance to object.
    """

    def __init__(self, app: AsgiApp, *, upload_bytes: int, other_bytes: int, upload_message: str) -> None:
        self.app, self.upload_bytes, self.other_bytes, self.upload_message = (
            app,
            upload_bytes,
            other_bytes,
            upload_message,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_upload = scope["method"] == "PUT" and scope["path"].endswith("/file")
        limit = self.upload_bytes if is_upload else self.other_bytes
        code = "file_too_large" if is_upload else "payload_too_large"
        message = self.upload_message if is_upload else "The request is too large."
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await _problem(413, code, message, {"Connection": "close"})(scope, receive, send)
            return
        received = 0
        started = False

        async def counted() -> Message:
            nonlocal received
            event = await receive()
            if event["type"] == "http.request":
                received += len(event.get("body", b""))
                if received > limit:
                    raise _TooLarge(code, message)
            return event

        async def tracked(event: Message) -> None:
            nonlocal started
            started = started or event["type"] == "http.response.start"
            await send(event)

        try:
            await self.app(scope, counted, tracked)
        except _TooLarge:
            if not started:
                await _problem(413, code, message, {"Connection": "close"})(scope, receive, send)


class _Headers:
    """Headers every response should carry: answers hold people's data and must not be cached or sniffed."""

    def __init__(self, app: AsgiApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        private = "/v1/" in scope["path"]

        async def with_headers(event: Message) -> None:
            if event["type"] == "http.response.start":
                headers = list(event.get("headers", []))
                present = {name.lower() for name, _ in headers}
                extra = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]
                if private:
                    extra.append((b"cache-control", b"no-store"))
                headers.extend((name, value) for name, value in extra if name not in present)
                event["headers"] = headers
            await send(event)

        await self.app(scope, receive, with_headers)


# -- helpers -----------------------------------------------------------------------------------


def _problem(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}}, headers=headers)


def _too_large(cfg: ServerConfig) -> str:
    return f"The file is larger than the {cfg.max_file_bytes // (1024 * 1024)} MB this server accepts."


_last_purge = 0.0


def _purge_expired(sessions_dir: Path, ttl_seconds: int, *, every_seconds: float = 300.0) -> int:
    """Remove sessions untouched for longer than the TTL. Cheap enough to piggyback on creation."""
    global _last_purge
    now = time.time()
    if now - _last_purge < every_seconds:
        return 0
    _last_purge = now
    return purge_expired(sessions_dir, ttl_seconds, now=now)


def purge_expired(sessions_dir: Path, ttl_seconds: int, *, now: float | None = None) -> int:
    import shutil

    moment = now if now is not None else time.time()
    cutoff = moment - ttl_seconds
    removed = 0
    for directory in sessions_dir.iterdir():
        meta = directory / "meta.json"
        try:
            if not directory.is_dir():
                continue
            # a directory without its state yet is a session another worker is creating right now
            stamp = meta.stat().st_mtime if meta.exists() else directory.stat().st_mtime + ttl_seconds - 60
            if stamp < cutoff:
                shutil.rmtree(directory, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def _deliver(cfg: ServerConfig, sessions_dir: Path, session_id: str) -> None:
    """POST the clean rows to the host's webhook in batches, each signed, then a closing event."""
    import httpx

    try:
        session = ImportSession.open(sessions_dir, session_id)
    except KeyError:
        return  # deleted before delivery started
    try:
        frame = iso_timestamps(session.result().valid())
        size = max(1, cfg.webhook_batch_rows)
        batches = max(1, -(-frame.height // size))
        base = {"session": session.id, "metadata": session.meta["metadata"], "schema": session.schema.name}
        with httpx.Client(timeout=cfg.webhook_timeout_seconds, follow_redirects=False) as client:
            for index in range(batches):
                rows = frame.slice(index * size, size).write_json()
                head = json.dumps({**base, "event": "import.rows", "batch": index + 1, "batches": batches})
                _post(client, cfg, (head[:-1] + ',"rows":' + rows + "}").encode(), f"{session.id}:{index + 1}")
            done = {**base, "event": "import.completed", "rows": frame.height, **session.meta["committed"]}
            _post(client, cfg, json.dumps(done).encode(), f"{session.id}:completed")
        outcome: dict[str, Any] = {"state": "delivered", "batches": batches, "at": time.time()}
    except Exception as exc:
        log.warning("webhook delivery failed for session %s: %s", session_id, exc)
        outcome = {"state": "failed", "error": str(exc)[:300], "at": time.time()}
    # nobody is waiting for this answer, so it can wait its turn: an outcome that is not recorded
    # would leave the import "pending" for ever
    with contextlib.suppress(KeyError, SessionBusy), session.locked(wait_seconds=max(cfg.lock_wait_seconds, 60.0)):
        session.meta["delivery"] = outcome
        session._save()


def _post(client: Any, cfg: ServerConfig, body: bytes, delivery: str, *, attempts: int = 4) -> None:
    failure = "not sent"
    for attempt in range(attempts):
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"rowport/{__version__}",
            "X-Rowport-Delivery": delivery,  # the same for every attempt, so the receiver can drop repeats
        }
        if cfg.webhook_secret:
            headers.update(sign_webhook(cfg.webhook_secret, body))
        try:
            response = client.post(cfg.webhook_url, content=body, headers=headers)
        except Exception as exc:
            failure = str(exc)
        else:
            if response.status_code < 300:
                return
            failure = f"the webhook answered {response.status_code}"
            if response.status_code < 500 and response.status_code not in (408, 429):
                break  # our request is wrong; sending it again will not help
        if attempt < attempts - 1:
            time.sleep(min(2.0**attempt, 10.0))
    raise RuntimeError(failure)
