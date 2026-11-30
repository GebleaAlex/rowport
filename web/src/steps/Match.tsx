import { useId, useMemo, useRef, useState } from "react";
import type { RowportClient } from "../client";
import { ErrorBanner, Spinner, useMounted } from "../components/common";
import type { Translator } from "../i18n";
import {
  assignColumn,
  columnUsers,
  completeMapping,
  fieldLabel,
  matchKind,
  sameMapping,
  sampleValues,
  unmatchedRequired,
  unusedColumns,
  type MatchKind,
} from "../mapping";
import { columnName, inline } from "../text";
import type { FileInfo, Mapping, SessionState } from "../types";

interface Props {
  client: RowportClient;
  t: Translator;
  session: SessionState;
  file: FileInfo;
  onSession: (state: SessionState) => void;
  onBack: () => void;
  /** Go on to Review without sending anything: the rows there are already checked with this matching. */
  onForward: () => void;
  /** Told of every failed request; true when the importer deals with it itself (nothing to show here). */
  onFailure: (error: unknown) => boolean;
}

const KIND_LABEL: Record<MatchKind, "match.byName" | "match.byContent" | "match.manual" | "match.none"> = {
  name: "match.byName",
  content: "match.byContent",
  manual: "match.manual",
  none: "match.none",
};

export function MatchStep({ client, t, session, file, onSession, onBack, onForward, onFailure }: Props) {
  const { schema, suggestions } = session;
  const [initial] = useState<Mapping>(() => completeMapping(schema, session.mapping, file.headers.length));
  const [mapping, setMapping] = useState<Mapping>(initial);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const [announcement, setAnnouncement] = useState("");
  const savingRef = useRef(false);
  const mounted = useMounted();
  const baseId = useId();
  const titleId = `${baseId}-title`;

  const labels = useMemo(() => new Map(schema.fields.map((f) => [f.key, inline(fieldLabel(f))])), [schema]);
  // column names come from the file: cleaned and shortened before they go into options and sentences
  const columns = useMemo(
    () => file.headers.map((header, index) => columnName(header, index, (n) => t("upload.columnN", { n }))),
    [file.headers, t],
  );
  const users = useMemo(() => columnUsers(mapping), [mapping]);
  const missing = unmatchedRequired(schema, mapping);
  const unused = unusedColumns(file.headers, mapping);
  const nothingMatched = Object.values(mapping).every((column) => column === null);
  // back from Review: the rows there were checked with `initial`
  const reviewed = session.status === "review";
  const unchanged = sameMapping(mapping, initial);
  // sending a mapping starts the review again from the file. Worth a warning only if that throws
  // work away; a server that does not say whether anything was corrected is assumed to have edits.
  const losesEdits = reviewed && !unchanged && (session.edited ?? true);

  function choose(field: string, column: number | null) {
    const other = column === null ? null : (users.get(column) ?? null);
    const next = assignColumn(mapping, field, column);
    setMapping(next);
    if (other && other !== field && column !== null) {
      const vars = { column: columns[column] ?? "", field: labels.get(field) ?? field, other: labels.get(other) ?? other };
      setAnnouncement(t(next[other] === null ? "match.unmatchedOther" : "match.swapped", vars));
    } else {
      setAnnouncement("");
    }
  }

  async function submit() {
    if (savingRef.current) return;
    // sending the same matching again would check the file from scratch and drop every correction
    if (reviewed && unchanged) {
      onForward();
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setFailure(null);
    try {
      onSession(await client.setMapping(mapping, session.version));
    } catch (error) {
      const handled = onFailure(error);
      if (mounted.current) {
        if (!handled) setFailure(error);
        setSaving(false);
      }
    } finally {
      savingRef.current = false;
    }
  }

  return (
    <section className="rp-step-body" aria-labelledby={titleId}>
      <h2 id={titleId} className="rp-title" tabIndex={-1} data-step-title>
        {t("match.title")}
      </h2>
      <p className="rp-muted rp-intro">{t("match.intro")}</p>

      <div className="rp-match" role="list">
        <div className="rp-match-head" aria-hidden="true">
          <span>{t("match.field")}</span>
          <span>{t("match.column")}</span>
          <span>{t("match.samples")}</span>
        </div>
        {schema.fields.map((field, position) => {
          const column = mapping[field.key] ?? null;
          const kind = matchKind(suggestions, field.key, column);
          const samples = sampleValues(file.preview, column);
          const selectId = `${baseId}-f${position}`;
          const warn = kind === "none" && field.required;
          return (
            <div key={field.key} className={`rp-match-row${warn ? " rp-match-row-warn" : ""}`} role="listitem">
              <div className="rp-match-field">
                <label htmlFor={selectId} className="rp-match-label">
                  {fieldLabel(field)}
                  {field.required && (
                    <span className="rp-required" aria-hidden="true">
                      *
                    </span>
                  )}
                </label>
                <span className="rp-match-meta">
                  <span className="rp-type">{t.type(field.type)}</span>
                  {field.required && <span className="rp-badge rp-badge-required">{t("match.required")}</span>}
                </span>
                {(field.description || field.example) && (
                  <span className="rp-muted rp-small">
                    {field.description}
                    {field.description && field.example ? " " : ""}
                    {field.example ? t("match.example", { example: field.example }) : ""}
                  </span>
                )}
              </div>

              <div className="rp-match-choice">
                <select
                  id={selectId}
                  className="rp-select"
                  value={column === null ? "" : String(column)}
                  disabled={saving}
                  aria-required={field.required || undefined}
                  aria-describedby={`${selectId}-kind`}
                  onChange={(event) => choose(field.key, event.target.value === "" ? null : Number(event.target.value))}
                >
                  <option value="">{t("match.dontImport")}</option>
                  {columns.map((name, index) => {
                    const user = users.get(index);
                    return (
                      <option key={index} value={index}>
                        {user && user !== field.key ? t("match.usedBy", { column: name, field: labels.get(user) ?? user }) : name}
                      </option>
                    );
                  })}
                </select>
                <span id={`${selectId}-kind`} className={`rp-kind rp-kind-${warn ? "missing" : kind}`}>
                  <span className="rp-kind-dot" aria-hidden="true" />
                  {t(KIND_LABEL[kind])}
                </span>
              </div>

              <div className="rp-match-samples">
                <span className="rp-only-narrow rp-muted rp-small">{t("match.samples")}: </span>
                {column === null ? (
                  <span className="rp-muted">–</span>
                ) : samples.length ? (
                  samples.map((value, index) => (
                    <span key={index} className="rp-sample" title={inline(value, 300)}>
                      {value}
                    </span>
                  ))
                ) : (
                  <span className="rp-muted rp-small">{t("match.noSamples")}</span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <p className="rp-visually-hidden" aria-live="polite">
        {announcement}
      </p>
      {announcement && (
        <p className="rp-banner rp-banner-info" aria-hidden="true">
          {announcement}
        </p>
      )}

      {missing.length > 0 && (
        <p className="rp-banner rp-banner-warn" role="status">
          <WarnIcon />
          <span className="rp-banner-text">{t("match.requiredMissing", { fields: missing.map((f) => inline(fieldLabel(f))).join(", ") })}</span>
        </p>
      )}

      {losesEdits && (
        <p className="rp-banner rp-banner-warn" role="status">
          <WarnIcon />
          <span className="rp-banner-text">{t("match.recheck")}</span>
        </p>
      )}

      <div className="rp-unused">
        {unused.length > 0 ? (
          <>
            <span className="rp-muted">{t("match.unused")}</span>
            <ul className="rp-chips">
              {unused.map((column) => (
                <li key={column.index} className="rp-chip">
                  <span className="rp-chip-text">{column.header || columns[column.index]}</span>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <span className="rp-muted">{t("match.allUsed")}</span>
        )}
      </div>

      <ErrorBanner error={failure} onRetry={() => void submit()} t={t} />

      <div className="rp-actions">
        <button type="button" className="rp-btn" onClick={onBack} disabled={saving}>
          {t("back")}
        </button>
        <span className="rp-actions-spacer" />
        {nothingMatched && <span className="rp-muted rp-small">{t("match.nothing")}</span>}
        <button type="button" className="rp-btn rp-btn-primary" onClick={() => void submit()} disabled={saving || nothingMatched} aria-busy={saving}>
          {saving && <Spinner />}
          {saving ? t("match.checking", { rows: t.count("rows", file.rows) }) : t("continue")}
        </button>
      </div>
    </section>
  );
}

function WarnIcon() {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false" className="rp-banner-icon">
      <path d="M8 1.8L15 14H1L8 1.8z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M8 6.5v3.5M8 12v.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
