# rowport (browser widget)

The import widget for a [rowport](https://github.com/GebleaAlex/rowport#readme) server: upload a CSV or Excel file, match its
columns to your fields, review and fix bad cells, import. The server does the parsing and
validation; the widget is the four screens in front of it. English and Romanian.

Your backend creates a session (`POST /v1/sessions` with its API key) and hands the page the
session `id` and `token`. The widget needs nothing else.

## Install

```bash
npm install rowport
```

React 18 or newer is a peer dependency of the React build. The web component bundles its own.

## React

```tsx
import { RowportImporter } from "rowport";
import "rowport/rowport.css";

<RowportImporter
  apiUrl="https://imports.example.com"
  sessionId={session.id}
  token={session.token}
  locale="en"            // "en" | "ro"
  theme="auto"           // "light" | "dark" | "auto"
  onComplete={({ sessionId, rows, skipped }) => refresh()}
  onCancel={() => close()} // optional; shows a Cancel button
  onError={({ code }) => startAgain()} // optional; the session expired or is gone
/>;
```

A rendering error inside the widget stays inside it (it shows a message and a retry) and does not
unmount your page. Passing a new `token` for the same session mid-import carries on where the
user is; a new `sessionId` starts over with that session.

A typed API client is exported too, for doing a step yourself:

```ts
import { createClient, RowportError } from "rowport";

const client = createClient(apiUrl, sessionId, token, { locale: "ro" });
const page = await client.getRows({ only: "invalid", limit: 200 });
await client.editCells([{ row: page.rows[0].row, field: "email", value: "a@b.co" }], page.version);
```

Failed requests throw `RowportError` with the server's `status`, `code` and `message` (the
message is the server's English text; the widget shows its own localized sentence per code).
A stale `version` (HTTP 409 `version_conflict`) is refreshed and retried by `editCells`.
`commit(allowInvalid, version)`, `setMapping(mapping, version)`, `setSource(choice, version)` and
`uploadFile(file, name, { version })` are refused instead, so that nothing is decided on a view
that another tab has made out of date; the widget then reads the session again and says so.
`replaceMany(field, [{ old, new }, ...])` changes several values of a field with one validation. A busy server (HTTP 503 `busy`) is retried after its `Retry-After`, three times by
default (`busyRetries`); `onBusy` tells you while a request is waiting, and `onRequest` is called
before every request. The token travels in the
`Authorization` header only, never in a URL.

## Web component (Vue, Angular, Svelte, Django or Rails templates, plain HTML)

One self-contained file; styles live in a shadow root, so nothing leaks either way.

```html
<script src="https://imports.example.com/widget/rowport.element.js"></script>

<rowport-importer
  api-url="https://imports.example.com"
  session-id="..."
  token="..."
  locale="ro"
  theme="auto"
></rowport-importer>

<script>
  const importer = document.querySelector("rowport-importer");
  importer.addEventListener("rowport:complete", (event) => console.log(event.detail));
  importer.addEventListener("rowport:cancel", () => importer.remove());
  importer.addEventListener("rowport:error", (event) => console.warn(event.detail.code));
</script>
```

The file is also in the package (`import "rowport/element"`, a side-effect import that defines
the element; it comes with types for `document.querySelector("rowport-importer")` and the
events), and every rowport server serves its own copy at `/widget/rowport.element.js`. Changing
`session-id` starts over with that session.

Every attribute is also a property: `apiUrl`, `sessionId`, `token`, `locale`, `theme`. Prefer the
property for the token: an attribute stays readable in the DOM (and in whatever records it),
a property is kept in memory only.

```js
importer.token = session.token;
importer.sessionId = session.id;
```

Several importers can be on one page; each has its own shadow root and session.

## Events

| React prop   | DOM event          | Detail                                                              |
| ------------ | ------------------ | ------------------------------------------------------------------- |
| `onComplete` | `rowport:complete` | `{ sessionId, rows, skipped, at }`: rows imported, rows left out, commit time (epoch seconds) |
| `onCancel`   | `rowport:cancel`   | `{ sessionId }` (the React callback gets no argument)               |
| `onError`    | `rowport:error`    | `{ sessionId, code, status, message }`: the import cannot go on. `code` is `unauthorized`, `forbidden` or `not_found` when the session expired, is not this token's or is gone (create a new one), `render_error` when the widget itself failed |

DOM events bubble and cross the shadow boundary. The clean rows themselves go to your backend
(callback, webhook or `GET /v1/sessions/{id}/result`), never through the browser.

Reloading the page is safe: the widget reads the session and resumes at the step it is in.

## Theming

Set any of these on the widget or an ancestor; unset ones fall back to the built-in light and
dark palettes.

| Variable         | What it colours                         | Default (light / dark) |
| ---------------- | --------------------------------------- | ---------------------- |
| `--rp-accent`    | Primary button, current step, focus     | `#2456d6` / `#7aa5ff`  |
| `--rp-accent-fg` | Text on the accent colour               | `#ffffff` / `#0b1220`  |
| `--rp-bg`        | Background                              | `#ffffff` / `#15181e`  |
| `--rp-fg`        | Text                                    | `#1b2130` / `#e7eaf0`  |
| `--rp-border`    | Borders and grid lines (text boxes and drop-downs get a darker outline, mixed from the text and background colours, so they stay visible) | `#d5dae3` / `#323946`  |
| `--rp-danger`    | Invalid cells, destructive actions      | `#c0262d` / `#ff8078`  |
| `--rp-radius`    | Corner radius                           | `8px`                  |
| `--rp-font`      | Font family                             | system UI font         |

```css
rowport-importer,
.rp-root {
  --rp-accent: #0f766e;
  --rp-radius: 4px;
}
```

`theme="auto"` follows `prefers-color-scheme`; `light` and `dark` force one. If you set colours
yourself and support both themes, set them per theme. All classes start with `rp-`. The layout
adapts to the width of the widget's container (from 360px), not of the window.

The built-in palettes keep text at 4.5:1 or better on every surface. Greys and tints are mixed
from `--rp-fg` and `--rp-bg`, so your own pair needs enough contrast between the two.

## What the widget takes from the server

Besides the steps themselves, the widget uses these parts of the session state. Each is optional:
without one, the widget falls back to what it did before the server had it.

| Field | What the widget does with it |
| --- | --- |
| `file.head`, `file.head_start` | Shows the first lines of the file as they are, numbered as in the file, and lets the user pick the header line (otherwise: a preview and a row drop-down) |
| `file.kind`, `file.encoding`, `file.delimiter`, `file.chosen` | For CSV files, a "The text looks wrong?" section to choose the encoding and the delimiter. It shows how the file was read and, from `chosen`, what the user pinned (also after a reload) |
| `limits.max_file_bytes`, `limits.max_rows` | Refuses a file that is too large before sending it, and states the limits |
| `limits.formats` | Offers only the kinds of file the server reads (otherwise: .csv, .tsv, .txt, .xlsx, .xlsm, .xls, .ods) |
| `edited` (in the state and in the answers to edits) | Warns that changing the column matching discards corrections only when there are some; applies all suggestions of an issue in one request |
| `expires_at` | One line of notice when the token has under five minutes left; once it has passed and the server confirms it, says that the session expired and nothing more can be saved. The clock is looked at every 30 seconds and before each request, not every second |
| `version` | Sent with every change of file, source, matching and with the import itself |

For a widget on another origin than the server, the server must expose `Retry-After` and
`Content-Disposition` to the page (`Access-Control-Expose-Headers`; rowport does). Without the
first, the widget waits 1, 2 and 4 seconds before retrying a busy server.

## Development

```bash
npm install
npm run dev        # the widget from source; expects a demo server on http://127.0.0.1:8787
npm run typecheck
npm test
npm run build      # dist/ + copies rowport.element.js and demo.html into ../src/rowport/server/static/
```

`rowport serve --demo --schema examples/customers.schema.json` then shows the demo page at `/`.
The server looks for the static folder when it starts, so restart it after the first build.
