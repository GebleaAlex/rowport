# The HTTP API

Everything the widget does goes through this API, so anything else can do it too. A running server
also describes its requests at `/docs` and `/openapi.json`; the answers are described here.

* JSON in, JSON out, UTF-8. The file upload is `multipart/form-data`.
* **Authentication:** `Authorization: Bearer <credential>` (or `X-API-Key`). The credential is
  either one of your backend's API keys, which may do everything, or a session token, which opens
  exactly one session and is what you hand to the browser.
* **Rows and columns are numbered from 0** in requests and answers (`row`, `column`, `header_row`).
  `number` is the line as the person sees it in their file, and is what messages quote.
* **`locale`** (`en`, `ro`) as a query parameter picks the language of issue messages and notes.
* **`version`** grows with every change to a session. Send the one you last saw with a change and a
  stale request is refused with `409 version_conflict` instead of overwriting newer work. Leaving it
  out skips the check.

## Errors

Every failure has the same shape, whatever caused it:

```json
{"error": {"code": "not_found", "message": "There is no such session; it may have expired."}}
```

Branch on `code`; `message` is English and meant for logs and developers.

| Status | `code` | When |
| --- | --- | --- |
| 401 | `unauthorized` | No credential, a wrong one, or an expired token |
| 403 | `forbidden` | A token used for another session, or for something only an API key may do |
| 404 | `not_found`, `unknown_schema` | No such session (it may have expired), route or schema name |
| 405 | `method_not_allowed` | |
| 409 | `version_conflict` | The session changed since the `version` you sent; read it again |
| 409 | `wrong_state` | The step does not apply yet, e.g. committing before the columns are mapped |
| 413 | `file_too_large`, `payload_too_large` | Over `ROWPORT_MAX_FILE_MB` or `ROWPORT_MAX_REQUEST_MB` |
| 422 | `invalid_request` | The request itself is malformed; `message` names the field |
| 422 | `invalid_schema` | The schema sent with the session is not a valid schema |
| 422 | `unreadable_file` | The upload cannot be read as a table, or exceeds a limit; `message` says why |
| 502 | `commit_failed` | Your `on_commit` function raised; nothing was imported |
| 503 | `busy` | Too many imports at once, or the session is being changed; retry after `Retry-After` |
| 500 | `internal` | A defect. It is logged on the server and never echoed |

A request that is too large is refused as soon as its length is known, and the connection is closed
without reading the rest. A client that waits for the server before sending (`Expect: 100-continue`,
as curl does) receives the `413`; one that sends regardless may see the connection closed instead.
Compare the file with `limits.max_file_bytes` before uploading, as the widget does.

## Session state

Most calls answer with the state of the session, which is everything needed to draw the current step:

```json
{
  "id": "cJLOvFr_DF36thkwxw6fkQ",
  "status": "review",
  "version": 3,
  "schema": {"name": "customers", "fields": [{"key": "name", "type": "string", "label": "Full name", "required": true}], "rules": []},
  "metadata": {"tenant": "acme"},
  "counts": {"rows": 1200, "invalid_rows": 146, "issues": 152},
  "edited": false,
  "file": {
    "name": "customers-messy.csv", "size": 88869, "kind": "csv",
    "sheet": null, "sheets": [],
    "header_row": 2, "first_row_number": 4,
    "headers": ["Full Name", "E-mail"],
    "rows": 1200,
    "preview": [["Florin Ionescu", "florin.ionescu0@example.com"]],
    "head": [["Customer export 2024", null], [null, null], ["Full Name", "E-mail"]],
    "head_start": 1,
    "encoding": "utf-8", "delimiter": ";",
    "chosen": {}
  },
  "mapping": {"name": 0, "email": 1},
  "suggestions": [{"field": "name", "column": 0, "confidence": 1.0, "reason": "name"}],
  "limits": {"max_file_bytes": 104857600, "max_rows": 2000000, "max_columns": 500, "formats": ["csv", "xlsx", "xls"]},
  "notes": [],
  "expires_at": 1796166009
}
```

| Field | Meaning |
| --- | --- |
| `status` | `empty` → `mapping` (a file is attached) → `review` (validated) → `committed` |
| `metadata` | What your backend attached when it created the session. Only shown to an API key |
| `expires_at` | When the token used for this request stops working (Unix seconds). Only for a token |
| `edited` | Whether the rows hold corrections that mapping the columns again would discard |
| `file.header_row` | Which row holds the column names, or `null` when the file has none |
| `file.first_row_number` | The line number, in the file, of the first data row |
| `file.head`, `file.head_start` | The first rows as they are in the file, for choosing the header row; `head_start` is the line number of `head[0]` |
| `file.preview` | The first data rows, under `headers` |
| `file.encoding`, `file.delimiter` | What a CSV file was read with |
| `file.chosen` | The subset of those that the user pinned rather than rowport detected |
| `mapping` | Field key → column, or `null` for a field left empty |
| `suggestions` | The proposed mapping, each with a confidence between 0 and 1 and the reason (`name`, `content`, `name+content`) |
| `notes` | From `review` on: what was assumed about whole columns, e.g. that `03/04/2024` is day first |
| `committed`, `delivery` | After a commit: the counts that were imported, and the state of the webhook delivery |

## Sessions

| Call | Who | Answer |
| --- | --- | --- |
| `POST /v1/sessions` | API key | `201`, the state plus `token` and `expires_at` |
| `GET /v1/sessions/{id}` | both | the state |
| `DELETE /v1/sessions/{id}` | both; API key only once committed | `204`; the upload and every derived file are gone |
| `POST /v1/sessions/{id}/token` | API key | `{"id", "token", "expires_at"}`, a fresh token for a session that exists |
| `GET /v1/schemas` | API key | `{"schemas": {name: schema}}`, the imports the server knows by name |
| `GET /v1/health` | anyone | `{"status": "ok", "version": "…"}` |

`POST /v1/sessions` takes `schema_name` (an import the server knows) or `schema` (the schema itself,
as `Schema.to_dict()` produces it), plus optional `metadata` and `ttl_seconds`.

## The steps

| Call | Body | Answer |
| --- | --- | --- |
| `PUT /v1/sessions/{id}/file?version=` | multipart, one part named `file` | the state, now `mapping` |
| `PUT /v1/sessions/{id}/source` | `sheet`, `header_row`, `delimiter`, `encoding`, `version`; all optional | the state, read again |
| `PUT /v1/sessions/{id}/mapping` | `{"mapping": {field: column or null}, "version"}` | the state, now `review` |
| `POST /v1/sessions/{id}/commit` | `{"allow_invalid": false, "version"}` | the state, now `committed` |
| `POST /v1/sessions/{id}/deliver` | none (API key) | the state; the webhook delivery is sent again |

`source`: `sheet` is a name or a position; `header_row` is a row, `"auto"` to have it found again, or
`null` for a file without column names; `delimiter` is one character and `encoding` a name such as
`cp1250`, and either is `"auto"` to go back to detection. What is left out stays as it is.

`commit` answers `409 wrong_state` while rows have issues, unless `allow_invalid` is true, in which
case only the valid rows are imported and `committed.skipped` counts the rest. Committing a committed session answers with it unchanged, so a retry is safe.

## Reviewing and fixing

`GET /v1/sessions/{id}/rows` takes `offset`, `limit` (up to 1000), `only` (`all`, `invalid`, `valid`),
and to narrow further `field`, `code` and `search`:

```json
{
  "total": 146, "offset": 0, "limit": 2,
  "rows": [
    {
      "row": 5, "number": 9,
      "values": {"name": "Carol Radu", "email": "carol.radu5example.com", "amount": "7.484,00"},
      "issues": {"email": {"code": "not_an_email", "message": "Must be an e-mail address, like name@example.com."}}
    }
  ],
  "version": 3,
  "counts": {"rows": 1200, "invalid_rows": 146, "issues": 152}
}
```

`values` are the cells as the person typed them, so that is what they correct. `row` identifies the
row in every other call and stays the same when rows around it are removed.

`GET /v1/sessions/{id}/issues` groups the issues so one correction can cover every occurrence:

```json
{
  "issues": [
    {
      "field": "country", "label": "Country", "code": "not_a_choice", "count": 38, "distinct": 3,
      "message": "Not one of the allowed values.",
      "values": [{"value": "Rumania", "count": 21, "suggestion": "RO"}]
    }
  ],
  "notes": [], "counts": {"rows": 1200, "invalid_rows": 146, "issues": 152}, "version": 3
}
```

| Call | Body | Answer |
| --- | --- | --- |
| `PATCH /v1/sessions/{id}/cells` | `{"edits": [{"row", "field", "value"}], "version"}` | `{"version", "counts", "edited"}` |
| `POST /v1/sessions/{id}/replace` | `{"field", "old", "new", "version"}`, or `"replacements": [{"old", "new"}]` for several values | the same, plus `changed` |
| `POST /v1/sessions/{id}/delete-rows` | `{"rows": [5, 9], "version"}`, or `{"invalid": true}` for every row that has an issue | the same, plus `removed` |

Every one of these validates the whole file again, rules and duplicates included, before it answers.
A `value` of `null` empties the cell. A `suggestion`, where a group has one, is the value to put in
the cell: send it as `new`.

## Files

| Call | Who | Gives |
| --- | --- | --- |
| `GET /v1/sessions/{id}/result?format=jsonl\|csv\|parquet` | API key (a token only with `ROWPORT_BROWSER_MAY_DOWNLOAD_RESULT`) | the valid rows of a committed import, typed |
| `GET /v1/sessions/{id}/rejected?format=xlsx\|csv` | both | the rows that still have issues, with a column saying what is wrong, to fix and upload again |

```json
{"name":"Florin Ionescu","email":"florin.ionescu0@example.com","country":"RO","signup":"2024-02-09","amount":"8532.90","active":true,"seats":1,"end":"2024-11-10"}
```

How each type arrives:

| Field type | JSON Lines and webhook | Parquet |
| --- | --- | --- |
| `string`, `email`, `url`, `choice` | string (a choice is its `value`) | string |
| `integer` | number | 64-bit integer |
| `number` | number | 64-bit float |
| `decimal` | **string**, such as `"8532.90"` | string |
| `boolean` | `true` / `false` | boolean |
| `date` | `"2024-02-09"` | date |
| `datetime` | `"2024-05-01T08:00:00"`, with a fraction only when there is one | timestamp, microseconds |

CSV carries the same text as JSON Lines. A `datetime` has no offset: a time the file gave with one
is converted to UTC (and a note says so), any other is as written.

A `decimal` stays text on purpose: it is the only form that every JSON parser and every database
driver reads back without rounding. Parse it with your language's decimal type.

## Webhook

With `ROWPORT_WEBHOOK_URL` set, a commit posts the rows in batches of `ROWPORT_WEBHOOK_BATCH_ROWS`,
then one closing event:

```json
{"session": "cJLO…", "metadata": {"tenant": "acme"}, "schema": "customers", "event": "import.rows", "batch": 1, "batches": 3, "rows": [{"name": "Florin Ionescu"}]}
{"session": "cJLO…", "metadata": {"tenant": "acme"}, "schema": "customers", "event": "import.completed", "rows": 1090, "skipped": 0, "at": 1796079683.78}
```

Headers on each request:

| Header | Value |
| --- | --- |
| `X-Rowport-Delivery` | `<session>:<batch>` or `<session>:completed`; the same on every attempt, so use it to ignore repeats |
| `X-Rowport-Timestamp` | Unix seconds when it was signed |
| `X-Rowport-Signature` | `sha256=` + hex of HMAC-SHA256 over `timestamp + "." + body` with `ROWPORT_WEBHOOK_SECRET` |

Answer with any 2xx. A network error, a 5xx, 408 or 429 is tried up to four times with a growing
pause; any other answer stops the delivery at once. The outcome is on the session as `delivery`
(`pending`, `delivered` or `failed` with the reason), and `POST …/deliver` sends it again. Redirects
are not followed.
