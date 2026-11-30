# Contributing

Bug reports with a small file that reproduces the problem are the most useful thing you can send.
Remove anything private from it first.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate      # .venv\Scripts\activate on Windows
pip install -e ".[dev]"
cd web && npm install
```

## Before you open a pull request

```bash
pytest
ruff check src tests && ruff format --check src tests
mypy
cd web && npm run typecheck && npm test && npm run build
```

* A fix comes with a test that fails without it.
* A new issue code needs a sentence in both catalogues in `src/rowport/messages.py`.
* If the README shows it, `tests/test_readme.py` runs it. Keep them in step.
* Anything that guesses (delimiters, date order, decimal marks) must decide per column, never per
  cell, and leave a note when the column does not settle the question.

## Layout

* `src/rowport/schema.py`, `reader.py`, `mapping.py`, `engine.py`: the engine. No web dependencies.
* `src/rowport/session.py`, `export.py`: an import as a directory on disk.
* `src/rowport/server/`: the HTTP API.
* `web/`: the widget. Its build is copied into `src/rowport/server/static/`.
