import { memo, useId, useState } from "react";
import type { Translator } from "../i18n";
import { inline } from "../text";
import type { IssueGroup, IssueValue, SchemaField } from "../types";
import { CheckIcon, ErrorBanner } from "./common";

export interface GroupKey {
  field: string;
  code: string;
}

interface Props {
  t: Translator;
  issues: IssueGroup[] | null;
  error: unknown;
  onRetry: () => void;
  fields: SchemaField[];
  selected: GroupKey | null;
  onSelect: (group: GroupKey | null) => void;
  busy: boolean;
  onReplace: (field: string, oldValue: string | null, newValue: string | null) => void;
  onApplyAll: (group: IssueGroup) => void;
}

/**
 * Older servers left an unfilled placeholder in the summary of "duplicate" groups; say that
 * one in our own words. Any other message is shown as it comes, braces and all.
 */
export function groupMessage(group: IssueGroup, t: Translator): string {
  return group.code === "duplicate" && /\{\w+\}/.test(group.message) ? t("review.duplicate") : group.message;
}

export const IssuePanel = memo(function IssuePanel({ t, issues, error, onRetry, fields, selected, onSelect, busy, onReplace, onApplyAll }: Props) {
  const baseId = useId();
  if (error && !issues) return <ErrorBanner error={error} onRetry={onRetry} t={t} />;
  if (!issues) {
    return (
      <ul className="rp-issues" aria-hidden="true">
        {Array.from({ length: 6 }, (_, index) => (
          <li key={index} className="rp-issue rp-issue-skeleton">
            <span className="rp-skeleton" style={{ width: "40%" }} />
            <span className="rp-skeleton" style={{ width: "75%" }} />
          </li>
        ))}
      </ul>
    );
  }
  if (issues.length === 0) {
    return (
      <>
        {error !== null && error !== undefined && <ErrorBanner error={error} onRetry={onRetry} t={t} />}
        <p className="rp-issues-empty">
          <span className="rp-ok-dot">
            <CheckIcon />
          </span>
          {t("review.noIssues")}
        </p>
      </>
    );
  }
  return (
    <>
      {error !== null && error !== undefined && <ErrorBanner error={error} onRetry={onRetry} t={t} />}
      <ul className="rp-issues">
        {issues.map((group, position) => {
          const open = selected?.field === group.field && selected.code === group.code;
          // ids are made from positions, never from field keys, codes or cell values: those may hold anything
          const panelId = `${baseId}-g${position}`;
          return (
            <li key={`${group.field}|${group.code}`} className={`rp-issue${open ? " rp-issue-open" : ""}`}>
              <button
                type="button"
                className="rp-issue-head"
                aria-expanded={open}
                aria-controls={open ? panelId : undefined}
                onClick={() => onSelect(open ? null : { field: group.field, code: group.code })}
              >
                <span className="rp-issue-text">
                  <span className="rp-issue-field">{group.label}</span>
                  <span className="rp-issue-message">{groupMessage(group, t)}</span>
                </span>
                <span className="rp-count">{t.n(group.count)}</span>
              </button>
              {open && (
                <IssueValues
                  key={`${group.field}|${group.code}`}
                  id={panelId}
                  t={t}
                  group={group}
                  field={fields.find((f) => f.key === group.field)}
                  busy={busy}
                  onReplace={onReplace}
                  onApplyAll={onApplyAll}
                />
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
});

interface ValuesProps {
  id: string;
  t: Translator;
  group: IssueGroup;
  field: SchemaField | undefined;
  busy: boolean;
  onReplace: Props["onReplace"];
  onApplyAll: Props["onApplyAll"];
}

function IssueValues({ id, t, group, field, busy, onReplace, onApplyAll }: ValuesProps) {
  // what the user typed, by offending value; untouched inputs show the server's suggestion
  const [typed, setTyped] = useState<Record<string, string>>({});
  const suggestions = group.values.filter((value) => value.suggestion);
  const choices = field?.type === "choice" ? (field.choices ?? []) : [];
  const keyOf = (value: IssueValue) => (value.value === null ? "\u0000" : `v:${value.value}`);

  return (
    <div id={id} className="rp-issue-values">
      {suggestions.length > 0 && (
        // not `disabled` while busy: a disabled button drops keyboard focus; the click is ignored instead
        <button
          type="button"
          className="rp-btn rp-btn-small rp-apply-all"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onApplyAll(group);
          }}
        >
          {t("review.applyAll", { n: suggestions.length })}
        </button>
      )}
      <ul>
        {group.values.map((value, position) => {
          const key = keyOf(value);
          const replacement = typed[key] ?? value.suggestion ?? "";
          const shown = value.value === null || value.value === "" ? t("empty") : value.value;
          const inputId = `${id}-v${position}`;
          const unchanged = replacement === (value.value ?? "") || (choices.length > 0 && replacement === "");
          return (
            <li key={key} className="rp-value">
              <div className="rp-value-what">
                <span className={`rp-value-text${value.value ? "" : " rp-muted"}`} title={inline(shown, 600)}>
                  {shown}
                </span>
                <span className="rp-muted rp-small">{t("review.times", { n: t.n(value.count) })}</span>
              </div>
              <form
                className="rp-value-fix"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!unchanged && !busy) onReplace(group.field, value.value, replacement === "" ? null : replacement);
                }}
              >
                <label htmlFor={inputId} className="rp-visually-hidden">
                  {t("review.replaceLabel", { value: inline(shown, 60) })}
                </label>
                {choices.length > 0 ? (
                  <select
                    id={inputId}
                    className="rp-select rp-select-small"
                    value={replacement}
                    onChange={(event) => setTyped({ ...typed, [key]: event.target.value })}
                  >
                    <option value="">{t("review.replaceWith")}…</option>
                    {choices.map((choice) => (
                      <option key={choice.value} value={choice.value}>
                        {choice.label ? `${choice.label} (${choice.value})` : choice.value}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id={inputId}
                    className="rp-input rp-input-small"
                    value={replacement}
                    placeholder={t("review.replaceWith")}
                    onChange={(event) => setTyped({ ...typed, [key]: event.target.value })}
                  />
                )}
                <button type="submit" className="rp-btn rp-btn-small" disabled={unchanged} aria-disabled={busy}>
                  {t("review.apply")}
                </button>
              </form>
            </li>
          );
        })}
      </ul>
      {group.distinct > group.values.length && (
        <p className="rp-muted rp-small">
          {t("review.moreValues", { shown: t.n(group.values.length), total: t.count("values", group.distinct) })}
        </p>
      )}
    </div>
  );
}
