"""Command line: check a file against a schema, or run the server."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__, check
from .messages import describe, describe_note
from .reader import ReadError, read_table
from .schema import Schema, SchemaError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rowport", description="Spreadsheet imports with column mapping and validation."
    )
    parser.add_argument("--version", action="version", version=f"rowport {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    c = commands.add_parser("check", help="validate a CSV or Excel file against a schema")
    c.add_argument("file", type=Path)
    c.add_argument("--schema", type=Path, required=True, help="the schema as a JSON file")
    c.add_argument("--sheet", help="sheet name, for workbooks with several")
    c.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN", help="override the column matching")
    c.add_argument("--out", type=Path, help="write the valid rows here (.csv, .jsonl or .parquet)")
    c.add_argument("--locale", default="en", help="language of the messages (en, ro)")
    c.add_argument("--limit", type=int, default=20, help="how many issues to print")

    s = commands.add_parser("serve", help="run the HTTP server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument(
        "--data-dir", type=Path, help="where sessions are kept (default: ROWPORT_DATA_DIR or ./rowport-data)"
    )
    s.add_argument("--schema", action="append", default=[], type=Path, help="a schema JSON file to serve by its name")
    s.add_argument("--demo", action="store_true", help="no API key needed, and a demo page at /; for local use only")
    s.add_argument("--workers", type=int, default=1)

    p = commands.add_parser("purge", help="delete sessions older than the TTL")
    p.add_argument("--data-dir", type=Path, help="default: ROWPORT_DATA_DIR or ./rowport-data")
    p.add_argument("--ttl-seconds", type=int, help="default: ROWPORT_SESSION_TTL_SECONDS or one day")

    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        # messages contain accented letters; a Windows console or a pipe may not be UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if args.command == "check":
            return _check(args)
        if args.command == "serve":
            return _serve(args)
        return _purge(args)
    except (SchemaError, ReadError, OSError, ValueError) as exc:
        print(f"rowport: {exc}", file=sys.stderr)
        return 2


def _check(args: argparse.Namespace) -> int:
    schema = Schema.load(args.schema)
    if args.out and args.out.suffix.lower() not in (".csv", ".jsonl", ".ndjson", ".parquet"):
        raise ValueError(f"cannot write {args.out.name}; use a name ending in .csv, .jsonl or .parquet")
    if not args.file.is_file():
        raise FileNotFoundError(f"{args.file} is not a file")
    headers = read_table(args.file, sheet=args.sheet).headers if args.map else []
    mapping: dict[str, int | str | None] = {}
    for pair in args.map:
        key, _, column = pair.partition("=")
        # a header is taken by its name first, so a column called 2024 can be named; else by position
        mapping[key] = column if column in headers else int(column) if column.isdigit() else (column or None)
    result = check(args.file, schema, mapping=mapping, sheet=args.sheet)
    labels = {f.key: f.title for f in schema.fields}
    print(f"{result.row_count:,} rows: {result.valid_row_count:,} valid, {result.invalid_row_count:,} with issues")
    for note in result.notes:
        print("note:", describe_note(note.code, labels[note.field], note.assumed, locale=args.locale))
    for row, key, code, value, detail in result.issues.head(args.limit).iter_rows():
        message = describe(
            code,
            schema[key],
            detail=detail,
            first_row_number=result.first_row_number,
            labels=labels,
            locale=args.locale,
        )
        print(f"  row {row + result.first_row_number}, {labels[key]}: {message} (got {value!r})")
    if result.issues.height > args.limit:
        print(f"  ... and {result.issues.height - args.limit:,} more")
    if args.out:
        result.write(args.out)
        print(f"wrote {result.valid_row_count:,} valid rows to {args.out}")
    return 0 if result.is_valid else 1


def _serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from .server import ServerConfig, create_app
    except ImportError:
        print('rowport: the server needs extra packages: pip install "rowport[server]"', file=sys.stderr)
        return 2
    config = ServerConfig.from_env()
    if args.data_dir:
        config.data_dir = args.data_dir
    if args.demo:
        config.demo = True
    for path in args.schema:
        schema = Schema.load(path)
        config.schemas[schema.name or path.stem] = schema
    if not config.api_keys and not config.demo:
        print("rowport: set ROWPORT_API_KEYS, or pass --demo to try it locally without keys", file=sys.stderr)
        return 2
    if args.workers > 1:
        print("rowport: for several workers run: uvicorn rowport.server.asgi:app --workers N", file=sys.stderr)
        return 2
    uvicorn.run(create_app(config), host=args.host, port=args.port, log_level="info")
    return 0


def _purge(args: argparse.Namespace) -> int:
    from .server import purge_expired

    data_dir = args.data_dir or Path(os.environ.get("ROWPORT_DATA_DIR", "rowport-data"))
    ttl = args.ttl_seconds or int(os.environ.get("ROWPORT_SESSION_TTL_SECONDS", str(24 * 3600)))
    if not (data_dir / "sessions").is_dir():
        print(f"no sessions in {data_dir}")
        return 0
    removed = purge_expired(data_dir / "sessions", ttl)
    print(f"removed {removed} sessions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
