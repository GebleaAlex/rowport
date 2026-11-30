"""How long each step of an import takes on a large file.

    python benchmarks/bench.py            # 1,000,000 rows
    python benchmarks/bench.py 200000

The file is the example customer export, generated on the fly with the same share of bad rows.
Timings are wall-clock on whatever machine runs this; the README says which machine produced the
published numbers.
"""

from __future__ import annotations

import platform
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "examples"))

from make_samples import SCHEMA, messy_rows

import rowport
from rowport import ImportSession


def main() -> None:
    rows = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "customers.csv"
        started = time.perf_counter()
        path.write_text("\n".join(messy_rows(rows)) + "\n", encoding="utf-8", newline="\n")
        size = path.stat().st_size / 1e6
        print(f"rowport {rowport.__version__}, Python {platform.python_version()}, {platform.machine()}")
        print(f"file: {rows:,} rows, 8 columns, {size:.0f} MB (generated in {time.perf_counter() - started:.1f}s)\n")

        session = ImportSession.create(Path(scratch) / "sessions", SCHEMA)
        timings: list[tuple[str, float]] = []

        def step(name: str, action):  # noqa: ANN001, ANN202
            start = time.perf_counter()
            out = action()
            timings.append((name, time.perf_counter() - start))
            return out

        step("read file, find header, suggest mapping", lambda: session.load_file(path))
        step("map and validate every cell", lambda: session.set_mapping(session.meta["mapping"]))
        counts = dict(session.meta["counts"])
        step("fetch a page of 200 rows with issues", lambda: session.page(only="invalid", limit=200))
        step("fetch a page of 200 rows from the middle", lambda: session.page(offset=rows // 2, limit=200))
        step("summarise issues for the side panel", session.issue_summary)
        step("replace one misspelt value everywhere", lambda: session.replace("country", "Rumania", "Romania"))
        step("edit one cell", lambda: session.edit_cells([{"row": 5, "field": "email", "value": "x@example.com"}]))
        step("drop the rows that still have issues", lambda: session.delete_rows(invalid=True))
        result = step("commit", session.commit)
        step("write the clean rows as Parquet", lambda: result.write(Path(scratch) / "clean.parquet"))

        width = max(len(name) for name, _ in timings)
        for name, seconds in timings:
            print(f"{name:<{width}}  {seconds:7.2f} s")
        print(f"\n{counts['rows']:,} rows, {counts['invalid_rows']:,} with issues, {counts['issues']:,} bad cells")
        print(f"{result.valid_row_count:,} clean rows delivered")


if __name__ == "__main__":
    main()
