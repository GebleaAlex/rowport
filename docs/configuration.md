# Running the server

Everything is set with environment variables (or the matching `ServerConfig` fields when you embed
the server in a Python application).

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `ROWPORT_API_KEYS` | none | Keys of your backend, comma-separated. Several keys let you rotate without downtime. Without any, the server only starts in demo mode. |
| `ROWPORT_SECRET` | derived from the API keys | Signs the browser's session tokens. Set it if you want open sessions to survive a key rotation. |
| `ROWPORT_DATA_DIR` | `rowport-data` | Where sessions and the audit log live. Share it between workers. |
| `ROWPORT_SCHEMA_DIR` | none | A directory of schema JSON files, each served under its `name` (or its file name). |
| `ROWPORT_ALLOW_INLINE_SCHEMAS` | `1` | Whether a caller with an API key may send the schema with the request. |
| `ROWPORT_CORS_ORIGINS` | none | Origins of the pages that embed the widget, comma-separated, when they differ from the server's. |
| `ROWPORT_SESSION_TTL_SECONDS` | `86400` | How long a session and its token live. Sessions untouched for longer are deleted. |
| `ROWPORT_MAX_FILE_MB` | `100` | Largest upload accepted. Enforced while the upload is being received. |
| `ROWPORT_MAX_ROWS` | `2000000` | Most data rows in one file. |
| `ROWPORT_MAX_COLUMNS` | `500` | Most columns in one file. |
| `ROWPORT_MAX_UNPACKED_MB` | `2048` | How large a workbook may become once unzipped, counting the text its cells refer to. Measured, not taken from what the file declares. |
| `ROWPORT_MAX_CELLS` | `50000000` | Rows times columns of the range a sheet uses. Stops a value in the last cell of a sheet from asking for a grid of billions. |
| `ROWPORT_WORKBOOK_FORMATS` | `xlsx,xls` | Workbook kinds accepted, by what the file is rather than what it is called. `xlsb` and `ods` can be added, but cannot be measured before they are opened: only for files you trust. |
| `ROWPORT_MAX_REQUEST_MB` | `8` | Largest request that is not a file upload. |
| `ROWPORT_MAX_CONCURRENT_JOBS` | `4` | Requests per worker allowed to hold a whole file in memory at once. |
| `ROWPORT_JOB_WAIT_SECONDS` | `10` | How long a request waits for such a slot before it gets `503 busy`. |
| `ROWPORT_WEBHOOK_URL` | none | Where committed rows are posted. |
| `ROWPORT_WEBHOOK_SECRET` | none | Signs webhook requests. |
| `ROWPORT_WEBHOOK_BATCH_ROWS` | `5000` | Rows per webhook request. |
| `ROWPORT_WEBHOOK_TIMEOUT_SECONDS` | `30` | Timeout of one webhook request. |
| `ROWPORT_BROWSER_MAY_DOWNLOAD_RESULT` | `0` | Lets a session token fetch the clean rows. Off by default: the result is for your backend. |
| `ROWPORT_DOCS` | `1` | Serve `/docs` and `/openapi.json`. |
| `ROWPORT_DEMO` | `0` | No authentication, any origin, a demo page at `/`. For a laptop only; refuses to start together with API keys. |

## Sizing

A request that reads, validates or rewrites a file holds that file in memory as columns of text,
typically one to three times the size of the CSV. `ROWPORT_MAX_CONCURRENT_JOBS` bounds how many do
so at once in each worker, so the memory to plan for is roughly

    workers × max concurrent jobs × 3 × largest file

Requests beyond that wait briefly and then receive `503 busy` with a `Retry-After` header; the
widget retries on its own. Paging through rows and listing issues read only what they return and
are not counted.

Run several workers (`uvicorn rowport.server.asgi:app --workers 4`) or several containers behind a
load balancer. No sticky sessions are needed: every request finds the session on disk.

## The container

The image runs as an unprivileged user (uid 10001), writes only to `/data`, and has a health check
on `/v1/health`. It needs nothing else, so it can be locked down:

```bash
docker run -d -p 8787:8787 \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  -v rowport-data:/data -v ./schemas:/schemas:ro \
  -e ROWPORT_API_KEYS=... -e ROWPORT_SCHEMA_DIR=/schemas \
  rowport
```

`/tmp` is where an upload waits while it is being received, before it is moved into its session;
with `--read-only` it has to be a `tmpfs` (memory) or a volume. For more workers, add
`uvicorn rowport.server.asgi:app --host 0.0.0.0 --port 8787 --workers 4` as the command.

## The data directory

* One sub-directory per session holds the upload, the rows as Parquet and the last validation. It
  is as sensitive as the files your users upload: put it on encrypted storage, and do not back it
  up longer than you would keep the uploads.
* Workers on different machines need the same directory: NFS, EFS, Azure Files or a Kubernetes
  volume with `ReadWriteMany`. The file system must support advisory locks (`flock`), which those do.
* Sessions are deleted when their TTL passes (checked when new sessions are created; `rowport
  purge` does it from cron). Your backend can delete one as soon as it has the rows:
  `DELETE /v1/sessions/{id}`.
* `audit.log` grows by one line per change. Rotate it with your usual tool, or collect the
  `rowport.audit` logger instead. With workers on several machines, collect the logger: appending
  to one file from several hosts over a network file system is not guaranteed to keep lines whole.
* The widget files under `/widget/` keep their names across versions, so they are served with
  `Cache-Control: no-cache` and an `ETag`: a browser asks whether its copy is current and gets a
  `304` when it is. After an upgrade no page keeps running the previous widget.

## In front of the server

rowport does not do these itself:

* **TLS.** Terminate it in your proxy or load balancer.
* **Rate limiting** per client or tenant.
* **Virus scanning** of uploads, if your policy requires it. Uploads are parsed, never executed.
* **Request timeouts.** Validation of a two-million-row file takes seconds, not minutes; a
  60-second proxy timeout is generous.

## Checklist before going live

- [ ] `ROWPORT_API_KEYS` set to long random values; `ROWPORT_DEMO` unset.
- [ ] `ROWPORT_CORS_ORIGINS` lists exactly the origins that embed the widget.
- [ ] The data directory is on shared, encrypted storage with enough room for
      `concurrent sessions × 2 × largest file`.
- [ ] Your backend creates sessions only for logged-in users, and puts the tenant and user in
      `metadata` (it comes back with the rows and is never shown to the browser).
- [ ] The webhook endpoint verifies `X-Rowport-Signature` and treats `X-Rowport-Delivery` as an
      idempotency key, or `on_commit` writes the rows in one database transaction.
- [ ] Limits (`ROWPORT_MAX_FILE_MB`, `ROWPORT_MAX_ROWS`) match what your product promises.
