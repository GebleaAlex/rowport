# Security

## Reporting a problem

Please do not open a public issue for a vulnerability. Use GitHub's private reporting on this
repository (Security → Report a vulnerability). You will get an answer within a few days, and
credit in the release notes if you want it.

## What rowport defends against

rowport sits between files that strangers upload and your database, so it assumes the file, the
browser and the network are hostile, and that only your backend is trusted.

| Threat | What is done about it |
| --- | --- |
| A browser acting outside its import | The browser holds a signed, expiring token for one session. It cannot create sessions, read another session, list schemas, see the host's metadata or (by default) download the clean rows. Tokens are compared in constant time. |
| A leaked API key | Keys are only ever sent by your backend. Several can be active, so one can be rotated out. The audit log names which key did what, by a hash. |
| Oversized uploads | The size limit is enforced on the declared length and again while the body streams in, before anything is parsed or stored. Other requests have their own limit. |
| Files built to exhaust memory | Limits on rows and columns. An `.xlsx` is measured before it is opened: the bytes it really unzips to (not what its directory declares), the grid each sheet spans (one value in the last cell of a sheet asks for billions of cells), and the text its cells point at. That measure is an upper bound, not a guess: a cell counts unless it is explicitly empty, every part of the archive is measured whether or not it is listed as a sheet, and a workbook whose cells are spelt in a way that cannot be measured with certainty is refused. A single CSV line cannot declare more columns than the limit, a number cannot carry an exponent that would be written out in gigabytes, and the number of whole-file operations running at once is bounded. |
| A file that is not what its name says | The kind is read from the content. Only the workbook kinds listed in `ROWPORT_WORKBOOK_FORMATS` are opened; an HTML page saved as `.xls` is refused. |
| Malicious cell content | Cells are data from upload to delivery: never evaluated, never used as file names, paths, SQL or regular expressions. Search is a literal match. The widget renders cells as text. |
| Spreadsheet formula injection | The "rows with issues" download prefixes any cell that Excel would run (`=`, `+`, `-`, `@`, tab, carriage return) with an apostrophe. |
| Path traversal | Session ids are checked against a strict pattern; the uploaded file's name is kept only as a label, never as a path. |
| Leaking server internals | Errors have one shape and say what the user can act on. Unexpected errors are logged and answered with a generic message. Messages do not contain server paths. |
| Forged or replayed webhooks | Each request carries an HMAC of its timestamp and body. `verify_webhook` rejects a wrong signature or an old timestamp, and `X-Rowport-Delivery` identifies repeats. |
| A host that fails halfway | With `on_commit`, the session is only marked committed after your code returns; if it raises, nothing is committed and the user can retry. |
| Two changes at once | Changes to a session take an operating-system file lock and carry the version the client saw; a stale edit, mapping or upload is refused, not merged silently. |
| A webhook pointed somewhere else | The URL comes from the server's configuration, never from a request, and redirects are not followed. |
| Cached or sniffed responses | API responses are sent with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. |

## What you have to do

* Serve it over TLS and keep `ROWPORT_DEMO` off outside your own machine.
* Authenticate your own users before your backend creates a session for them.
* Treat the data directory like the uploads it contains.
* Verify webhook signatures, or use `on_commit` inside a database transaction.
* Add rate limiting and, if your policy asks for it, virus scanning in front of the server.

See [docs/configuration.md](docs/configuration.md) for the settings and a go-live checklist.

## Known limits

* Schemas sent inline come from a caller with an API key and are trusted: a `pattern` that Polars
  cannot run falls back to Python's regular expressions, which a hostile pattern could make slow.
  Disable inline schemas (`ROWPORT_ALLOW_INLINE_SCHEMAS=0`) if API-key holders are not all yours.
* A session's files are plain files. Encryption at rest is the storage's job.
* Because the measure of an `.xlsx` errs on the safe side, a few honest files are refused: one
  with formulas that were never calculated filled far below the data, or one written by a tool
  that puts comments or CDATA sections in its XML. The message says to open the file in Excel or
  LibreOffice and save it again, which fixes both.
* Only `.xlsx` can be measured before it is opened. An old `.xls` is bounded by the upload limit
  alone (it is not compressed, so it cannot grow much); `.xlsb` and `.ods` are compressed and
  cannot be measured, which is why they are off unless you list them.
* The result (`/result`, the webhook, `on_commit`) is data for a program and is delivered exactly
  as validated. If people will open it in a spreadsheet, neutralise formulas on your side, as the
  "rows with issues" file does.
* The browser's token is in the page that embeds the widget. It opens one import for a limited
  time, so keep `ROWPORT_SESSION_TTL_SECONDS` as short as an import realistically takes.
* Demo mode has no authentication at all and accepts any origin.
