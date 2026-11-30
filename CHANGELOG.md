# Changelog

## 0.1.0

First release.

* Engine: schemas with ten field types and cross-field rules; CSV and Excel reading with header,
  delimiter and encoding detection; column matching by name and by content; per-column detection of
  the decimal mark and of day-first dates; exact decimals; choice matching with suggestions; issues
  per cell, with messages in English and Romanian.
* Sessions: an import kept on disk, with cell edits, bulk replace, row deletion, optimistic
  versioning and a cross-process lock.
* Server: HTTP API with API keys for the host and signed session tokens for the browser; delivery
  by callback, signed webhook or download; rejected-rows report; audit log; limits and expiry.
* Widget: React component and `<rowport-importer>` custom element for the four import steps.
* `rowport check`, `rowport serve` and `rowport purge` commands (also as `python -m rowport`),
  Docker image, benchmark script.
* Hardening before release: workbooks are measured before they are opened, with an upper bound
  that holds for every XML spelling of a cell; the kind of a file is
  read from its content; uploads, mappings and source choices carry the session version; the
  upload limit is enforced while the bytes arrive; one error shape; bounded concurrency with
  `503 busy`; timestamps written as ISO 8601 in every text format.
