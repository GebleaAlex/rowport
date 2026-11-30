import { useEffect, useId, useRef, useState, type DragEvent, type MouseEvent } from "react";
import { isAbort, type RowportClient } from "../client";
import { ErrorBanner, focusIfLost, formatBytes, Spinner, useMounted } from "../components/common";
import { megabytes, type Translator } from "../i18n";
import { acceptedExtensions, isAcceptedFile } from "../mapping";
import { inline } from "../text";
import type { FileInfo, SessionState, SourceChoice } from "../types";
import {
  DELIMITERS,
  delimiterName,
  ENCODINGS,
  encodingName,
  exceedsLimit,
  fileLimit,
  headLine,
  headWidth,
  lineNumber,
  pinned,
  rawHead,
  refusedForSize,
} from "../upload";

interface Props {
  client: RowportClient;
  t: Translator;
  session: SessionState;
  onSession: (state: SessionState) => void;
  onNext: () => void;
  /** Told of every failed request; true when the importer deals with it itself (nothing to show here). */
  onFailure: (error: unknown) => boolean;
}

type Uploading = { name: string; fraction: number };
type Failure = { error: unknown; retry?: () => void };

const HEADER_ROW_CHOICES = 15;
/** Columns drawn in the previews. A file may have hundreds; the rest are counted, not drawn. */
const PREVIEW_COLUMNS = 50;

export function UploadStep({ client, t, session, onSession, onNext, onFailure }: Props) {
  const file = session.file;
  const limits = session.limits;
  const [replacing, setReplacing] = useState(false);
  const [uploading, setUploading] = useState<Uploading | null>(null);
  const [dragging, setDragging] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [updating, setUpdating] = useState(false);
  // how the user asked for a CSV file to be read. The server says what is pinned (`file.chosen`),
  // also after a reload; this is only for a server that does not, and then starts at "auto".
  const [reading, setReading] = useState({ encoding: "auto", delimiter: "auto" });
  // the version the page shows goes with every change, so a change made on a stale view is refused
  const versionRef = useRef(session.version);
  versionRef.current = session.version;
  const inputRef = useRef<HTMLInputElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  // state is a render behind: two drops or two clicks in one tick must not start two requests
  const uploadingRef = useRef(false);
  const updatingRef = useRef(false);
  const dragDepth = useRef(0);
  const mounted = useMounted();
  const titleId = useId();
  const sheetId = useId();
  const headerId = useId();
  const noHeaderId = useId();
  const encodingId = useId();
  const delimiterId = useId();
  const extensions = acceptedExtensions(limits?.formats);

  useEffect(() => () => abortRef.current?.abort(), []);

  const showDropzone = !file || replacing || uploading !== null;
  const limit = fileLimit(limits);

  function tooLarge(): string {
    return limit === null ? t("error.file_too_large_plain") : t("error.file_too_large", { limit: t.n(megabytes(limit)) });
  }

  async function upload(chosen: File) {
    if (uploadingRef.current) return;
    if (!isAcceptedFile(chosen.name, extensions)) {
      setFailure({ error: t("upload.badType", { name: inline(chosen.name, 120), extensions: extensions.join(", ") }) });
      return;
    }
    // the server would refuse it after the whole file has travelled: say so now
    if (exceedsLimit(chosen.size, limits)) {
      setFailure({ error: tooLarge() });
      return;
    }
    uploadingRef.current = true;
    setFailure(null);
    setUploading({ name: chosen.name, fraction: 0 });
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const state = await client.uploadFile(chosen, chosen.name, {
        signal: controller.signal,
        version: versionRef.current,
        onProgress: (fraction) => setUploading({ name: chosen.name, fraction }),
      });
      setReplacing(false);
      setReading({ encoding: "auto", delimiter: "auto" });
      onSession(state);
    } catch (error) {
      if (isAbort(error)) return;
      if (onFailure(error)) return;
      // sending the same file again cannot help when its size is the problem
      if (refusedForSize(error, chosen.size, limits)) setFailure({ error: tooLarge() });
      else setFailure({ error, retry: () => void upload(chosen) });
    } finally {
      uploadingRef.current = false;
      if (abortRef.current === controller) abortRef.current = null;
      if (mounted.current) {
        setUploading(null);
        // the button or the progress that had focus is gone
        requestAnimationFrame(() => focusIfLost(titleRef.current));
      }
    }
  }

  function pick(files: FileList | null) {
    if (!files || files.length === 0) return;
    if (files.length > 1) {
      setFailure({ error: t("upload.oneFile") });
      return;
    }
    const first = files[0];
    if (first) void upload(first);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    if (!uploadingRef.current) pick(event.dataTransfer.files);
  }

  async function changeSource(choice: SourceChoice) {
    if (updatingRef.current) return;
    updatingRef.current = true;
    setUpdating(true);
    setFailure(null);
    try {
      onSession(await client.setSource(choice, versionRef.current));
      // only now is it how the file is read; a refused choice leaves the drop-downs as they were
      if (choice.encoding !== undefined || choice.delimiter !== undefined) {
        setReading((now) => ({ encoding: choice.encoding ?? now.encoding, delimiter: choice.delimiter ?? now.delimiter }));
      }
    } catch (error) {
      if (!onFailure(error) && mounted.current) setFailure({ error, retry: () => void changeSource(choice) });
    } finally {
      updatingRef.current = false;
      if (mounted.current) setUpdating(false);
    }
  }

  const percent = uploading ? Math.round(uploading.fraction * 100) : 0;
  const parsing = uploading !== null && uploading.fraction >= 1;
  const head = file ? rawHead(file) : null;
  const encodingChoice = (file && pinned(file, "encoding")) ?? reading.encoding;
  const delimiterChoice = (file && pinned(file, "delimiter")) ?? reading.delimiter;

  return (
    <section className="rp-step-body" aria-labelledby={titleId}>
      <h2 id={titleId} ref={titleRef} className="rp-title" tabIndex={-1} data-step-title>
        {t("upload.title")}
      </h2>

      {showDropzone && (
        <div
          className={`rp-dropzone${dragging && !uploading ? " rp-dropzone-active" : ""}${uploading ? " rp-dropzone-busy" : ""}`}
          onDragEnter={(event) => {
            event.preventDefault();
            dragDepth.current += 1;
            setDragging(true);
          }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={() => {
            dragDepth.current = Math.max(0, dragDepth.current - 1);
            if (dragDepth.current === 0) setDragging(false);
          }}
          onDrop={onDrop}
        >
          <input
            ref={inputRef}
            type="file"
            className="rp-visually-hidden"
            tabIndex={-1}
            aria-hidden="true"
            accept={extensions.join(",")}
            onChange={(event) => {
              pick(event.target.files);
              event.target.value = "";
            }}
          />
          {uploading ? (
            <div className="rp-upload-progress">
              {/* the sentence is announced once; the percentage belongs to the progress bar */}
              <p className="rp-dropzone-lead">
                <span aria-live="polite">{t(parsing ? "upload.reading" : "upload.uploading", { name: inline(uploading.name, 120) })}</span>
                {!parsing && <span aria-hidden="true"> {percent}%</span>}
              </p>
              <div
                className={`rp-progress${parsing ? " rp-progress-indeterminate" : ""}`}
                role="progressbar"
                aria-label={t("upload.progress")}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={parsing ? undefined : percent}
                aria-valuetext={parsing ? undefined : `${percent}%`}
              >
                <span style={{ width: `${parsing ? 100 : percent}%` }} />
              </div>
              <button type="button" className="rp-btn rp-btn-small" onClick={() => abortRef.current?.abort()}>
                {t("cancel")}
              </button>
            </div>
          ) : (
            <>
              <UploadIcon />
              <p className="rp-dropzone-lead">{dragging ? t("upload.dropActive") : t("upload.drop")}</p>
              <p className="rp-muted">{t("upload.or")}</p>
              <button type="button" className="rp-btn rp-btn-primary" onClick={() => inputRef.current?.click()}>
                {t("upload.choose")}
              </button>
              <p className="rp-muted rp-small">
                {t("upload.accepted", { extensions: extensions.join(", ") })}
                {limit !== null && (
                  <>
                    <br />
                    {limits?.max_rows
                      ? t("upload.limitRows", { size: formatBytes(limit, t), rows: t.count("rows", limits.max_rows) })
                      : t("upload.limit", { size: formatBytes(limit, t) })}
                  </>
                )}
              </p>
            </>
          )}
        </div>
      )}

      {failure && <ErrorBanner error={failure.error} onRetry={failure.retry} t={t} />}

      {showDropzone && file && !uploading && (
        <div className="rp-actions">
          <button type="button" className="rp-btn" onClick={() => setReplacing(false)}>
            {t("upload.keep")}
          </button>
        </div>
      )}

      {!showDropzone && file && (
        <>
          <div className="rp-file">
            <div className="rp-file-info">
              <strong className="rp-file-name">{file.name}</strong>
              <span className="rp-muted">
                {formatBytes(file.size, t)} · {t.count("rows", file.rows)} · {t.count("columns", file.headers.length)}
              </span>
            </div>
            <button
              type="button"
              className="rp-btn"
              onClick={() => {
                setFailure(null);
                setReplacing(true);
              }}
            >
              {t("upload.replace")}
            </button>
          </div>

          {/* controls stay enabled while the file is read again (a disabled control drops focus); a second change is ignored */}
          <div className="rp-source" aria-busy={updating}>
            {file.sheets.length > 1 && (
              <div className="rp-field-inline">
                <label htmlFor={sheetId}>{t("upload.sheet")}</label>
                <select
                  id={sheetId}
                  className="rp-select"
                  value={file.sheet ?? ""}
                  aria-disabled={updating}
                  onChange={(event) => void changeSource({ sheet: event.target.value, header_row: "auto" })}
                >
                  {file.sheets.map((name) => (
                    <option key={name} value={name}>
                      {inline(name, 60)}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {!head && (
              <div className="rp-field-inline">
                <label htmlFor={headerId}>{t("upload.headerRow")}</label>
                <select
                  id={headerId}
                  className="rp-select"
                  value={file.header_row === null ? "" : String(file.header_row)}
                  disabled={file.header_row === null}
                  aria-disabled={updating}
                  onChange={(event) => void changeSource({ sheet: file.sheet, header_row: Number(event.target.value) })}
                >
                  {file.header_row === null && <option value="">–</option>}
                  {headerRowOptions(file.header_row).map((row) => (
                    <option key={row} value={row}>
                      {t("upload.rowN", { n: row + 1 })}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <label className="rp-check" htmlFor={noHeaderId}>
              <input
                id={noHeaderId}
                type="checkbox"
                checked={file.header_row === null}
                aria-disabled={updating}
                onChange={(event) => void changeSource({ sheet: file.sheet, header_row: event.target.checked ? null : "auto" })}
              />
              <span>{t("upload.noHeader")}</span>
            </label>
            <button
              type="button"
              className="rp-btn rp-btn-link"
              aria-disabled={updating}
              onClick={() => void changeSource({ sheet: file.sheet, header_row: "auto" })}
            >
              {t("upload.detect")}
            </button>
            <span className="rp-source-status" role="status">
              {updating ? (
                <>
                  <Spinner /> {t("upload.updating")}
                </>
              ) : head ? (
                file.header_row === null ? (
                  t("upload.headerNone")
                ) : (
                  t("upload.headerOn", { n: lineNumber(file, file.header_row) })
                )
              ) : null}
            </span>
          </div>

          {file.kind === "csv" && (
            <details className="rp-reading">
              <summary>{t("upload.textWrong")}</summary>
              <div className="rp-reading-body">
                <p className="rp-muted rp-small">{t("upload.textWrongHint")}</p>
                <div className="rp-source">
                  <div className="rp-field-inline">
                    <label htmlFor={encodingId}>{t("upload.encoding")}</label>
                    <select
                      id={encodingId}
                      className="rp-select"
                      value={encodingChoice}
                      aria-disabled={updating}
                      onChange={(event) => void changeSource({ sheet: file.sheet, encoding: event.target.value })}
                    >
                      <option value="auto">{t("upload.detect")}</option>
                      {ENCODINGS.map(([value, name]) => (
                        <option key={value} value={value}>
                          {t(`encoding.${name}`)}
                        </option>
                      ))}
                      {/* pinned through the API to something not in the list: show it rather than pretend */}
                      {encodingChoice !== "auto" && !ENCODINGS.some(([value]) => value === encodingChoice) && (
                        <option value={encodingChoice}>{inline(encodingChoice, 40)}</option>
                      )}
                    </select>
                  </div>
                  <div className="rp-field-inline">
                    <label htmlFor={delimiterId}>{t("upload.delimiter")}</label>
                    <select
                      id={delimiterId}
                      className="rp-select"
                      value={delimiterChoice}
                      aria-disabled={updating}
                      onChange={(event) => void changeSource({ sheet: file.sheet, delimiter: event.target.value })}
                    >
                      <option value="auto">{t("upload.detect")}</option>
                      {DELIMITERS.map(([value, name]) => (
                        <option key={value} value={value}>
                          {t(`delimiter.${name}`)}
                        </option>
                      ))}
                      {delimiterChoice !== "auto" && !DELIMITERS.some(([value]) => value === delimiterChoice) && (
                        <option value={delimiterChoice}>“{inline(delimiterChoice, 8)}”</option>
                      )}
                    </select>
                  </div>
                </div>
                <p className="rp-muted rp-small" role="status">
                  {t("upload.readAs", { encoding: readEncoding(file, t), delimiter: readDelimiter(file, t) })}
                </p>
              </div>
            </details>
          )}

          {head ? (
            <HeadTable
              t={t}
              file={file}
              head={head}
              updating={updating}
              onPick={(line) => void changeSource({ sheet: file.sheet, header_row: line })}
            />
          ) : (
            <Preview t={t} file={file} updating={updating} />
          )}

          <div className="rp-actions">
            <span className="rp-actions-spacer" />
            <button type="button" className="rp-btn rp-btn-primary" disabled={updating || file.headers.length === 0} onClick={onNext}>
              {t("continue")}
            </button>
          </div>
        </>
      )}
    </section>
  );
}

/** The encoding the file was read with, as people call it; an unfamiliar one by the server's own name. */
function readEncoding(file: FileInfo, t: Translator): string {
  const name = encodingName(file.encoding);
  return name ? t(`encoding.${name}`) : inline(file.encoding, 40) || "–";
}

function readDelimiter(file: FileInfo, t: Translator): string {
  const name = delimiterName(file.delimiter);
  return name ? t(`delimiter.${name}`) : file.delimiter ? `“${inline(file.delimiter, 8)}”` : "–";
}

/** How many of `total` columns are drawn, and the line that says how many are not. */
function shownColumns(total: number, t: Translator) {
  const shown = Math.min(total, PREVIEW_COLUMNS);
  const more =
    total > shown ? (
      <p className="rp-muted rp-small">
        {t("upload.moreColumns", { columns: t.count("columns", total - shown) })}
      </p>
    ) : null;
  return { shown, more };
}

interface HeadProps {
  t: Translator;
  file: FileInfo;
  head: (string | null)[][];
  updating: boolean;
  onPick: (line: number) => void;
}

/**
 * The first lines of the file as they are, before any is taken as the header. Every line has a
 * button (its number) that makes it the header row; clicking anywhere on the line does the same.
 */
function HeadTable({ t, file, head, updating, onPick }: HeadProps) {
  const { shown, more } = shownColumns(headWidth(head, file.headers), t);
  const columns = Array.from({ length: shown }, (_, index) => index);
  const hint = t(file.header_row === null ? "upload.headHintNoHeader" : "upload.headHint");

  function onLineClick(event: MouseEvent, line: number) {
    // the button in the line handles itself; a text selection is not a click
    if ((event.target as HTMLElement).closest("button")) return;
    if (typeof window !== "undefined" && window.getSelection()?.toString()) return;
    if (line !== file.header_row) onPick(line);
  }

  return (
    <div className="rp-preview">
      <h3 className="rp-subtitle">{t("upload.headTitle")}</h3>
      <p className="rp-muted rp-small">{hint}</p>
      <div className={`rp-table-wrap rp-head-wrap${updating ? " rp-dimmed" : ""}`} tabIndex={0} role="group" aria-label={t("upload.headTitle")}>
        <table className="rp-table rp-head-table">
          <thead>
            <tr className="rp-preview-plain">
              <th scope="col" className="rp-table-num">
                {t("upload.line")}
              </th>
              {columns.map((column) => (
                <th key={column} scope="col">
                  <span className="rp-visually-hidden">{t("upload.columnN", { n: column + 1 })}</span>
                  <span aria-hidden="true">{column + 1}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {head.map((line, index) => {
              const kind = headLine(index, file.header_row);
              // the number the line has in the user's file; the server is told its place in `head`
              const number = lineNumber(file, index);
              return (
                <tr key={index} className={`rp-head-line rp-head-${kind}`} onClick={(event) => onLineClick(event, index)}>
                  <th scope="row" className="rp-table-num">
                    {kind === "header" && <span className="rp-badge rp-badge-accent">{t("upload.headerBadge")}</span>}
                    {kind === "skipped" && <span className="rp-visually-hidden">{t("upload.headSkipped")} </span>}
                    <button
                      type="button"
                      className="rp-head-pick"
                      aria-pressed={kind === "header"}
                      aria-label={t("upload.headUse", { n: number })}
                      aria-disabled={updating}
                      onClick={() => {
                        if (kind !== "header") onPick(index);
                      }}
                    >
                      {number}
                    </button>
                  </th>
                  {columns.map((column) => (
                    <td key={column}>{line[column] ?? ""}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {more}
    </div>
  );
}

/** What older servers give us: the header as the server applied it, and the first data rows. */
function Preview({ t, file, updating }: { t: Translator; file: FileInfo; updating: boolean }) {
  const { shown, more } = shownColumns(file.headers.length, t);
  const headers = file.headers.slice(0, shown);
  return (
    <div className="rp-preview">
      <h3 className="rp-subtitle">{t("upload.preview")}</h3>
      <p className="rp-muted rp-small">{t(file.header_row === null ? "upload.previewHintNoHeader" : "upload.previewHint")}</p>
      <div className={`rp-table-wrap${updating ? " rp-dimmed" : ""}`} tabIndex={0} role="group" aria-label={t("upload.preview")}>
        <table className="rp-table">
          <thead>
            <tr className={file.header_row === null ? "rp-preview-plain" : "rp-preview-header"}>
              <th scope="col" className="rp-table-num">
                {file.header_row === null ? (
                  <span className="rp-visually-hidden">{t("upload.line")}</span>
                ) : (
                  <>
                    <span className="rp-badge rp-badge-accent">{t("upload.headerBadge")}</span>
                    <span className="rp-table-line">{file.header_row + 1}</span>
                  </>
                )}
              </th>
              {headers.map((header, index) => (
                <th key={index} scope="col">
                  {header || t("upload.columnN", { n: index + 1 })}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {file.preview.map((row, index) => (
              <tr key={index}>
                <th scope="row" className="rp-table-num">
                  <span className="rp-table-line">{file.first_row_number + index}</span>
                </th>
                {headers.map((_, column) => (
                  <td key={column}>{row[column] ?? ""}</td>
                ))}
              </tr>
            ))}
            {file.preview.length === 0 && (
              <tr>
                <td colSpan={headers.length + 1} className="rp-muted">
                  {t("upload.emptyFile")}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {more}
    </div>
  );
}

function headerRowOptions(current: number | null): number[] {
  const rows = Array.from({ length: HEADER_ROW_CHOICES }, (_, index) => index);
  if (current !== null && current >= HEADER_ROW_CHOICES) rows.push(current);
  return rows;
}

function UploadIcon() {
  return (
    <svg className="rp-dropzone-icon" viewBox="0 0 48 48" width="44" height="44" aria-hidden="true" focusable="false">
      <path
        d="M24 31V13m0 0l-7 7m7-7l7 7M10 31v4a3 3 0 003 3h22a3 3 0 003-3v-4"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
