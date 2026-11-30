import type { FileInfo, Mapping, Schema, SchemaField, SessionStatus, Suggestion } from "./types";

export type Step = "upload" | "match" | "review" | "done";
export const STEPS: readonly Step[] = ["upload", "match", "review", "done"];

/** Where to resume after a reload. */
export function stepForStatus(status: SessionStatus | string): Step {
  switch (status) {
    case "mapping":
      return "match";
    case "review":
      return "review";
    case "committed":
      return "done";
    default:
      return "upload";
  }
}

/**
 * The step to show after the session was read again. The user may be on an earlier step than the
 * session's status implies (back on Upload or Match while it is in review) and stays there; a step
 * the session is not at yet, or is past for good, gives way to the one it is at.
 */
export function stepAfterSync(current: Step | null, status: SessionStatus | string): Step {
  const reached = stepForStatus(status);
  if (current === null || reached === "done") return reached;
  return STEPS.indexOf(current) <= STEPS.indexOf(reached) ? current : reached;
}

/**
 * Does the session hold corrections after this change? The server says so in its answer; one
 * that does not is taken to have them, since something was just changed.
 */
export function editedAfter(answer: { edited?: unknown }): boolean {
  return typeof answer.edited === "boolean" ? answer.edited : true;
}

/** A mapping with one entry per schema field; columns the file does not have become null. */
export function completeMapping(schema: Schema, mapping: Mapping | undefined, columnCount: number): Mapping {
  const out: Mapping = {};
  const seen = new Set<number>();
  for (const field of schema.fields) {
    const column = mapping?.[field.key];
    const usable = typeof column === "number" && column >= 0 && column < columnCount && !seen.has(column);
    out[field.key] = usable ? column : null;
    if (usable) seen.add(column);
  }
  return out;
}

/**
 * Point `field` at `column`. A column feeds one field only: when another field already uses it,
 * the two swap, so that field takes whatever `field` had before (possibly nothing).
 */
export function assignColumn(mapping: Mapping, field: string, column: number | null): Mapping {
  const next: Mapping = { ...mapping };
  const previous = mapping[field] ?? null;
  if (column !== null) {
    for (const [other, used] of Object.entries(mapping)) {
      if (other !== field && used === column) next[other] = previous;
    }
  }
  next[field] = column;
  return next;
}

/** Do two mappings send the same column to every field? A missing entry counts as "don't import". */
export function sameMapping(a: Mapping, b: Mapping): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const key of keys) if ((a[key] ?? null) !== (b[key] ?? null)) return false;
  return true;
}

/** Which field uses each column: the lookup `fieldUsing` does, for every column at once. */
export function columnUsers(mapping: Mapping): Map<number, string> {
  const users = new Map<number, string>();
  for (const [field, column] of Object.entries(mapping)) {
    if (column !== null && column !== undefined && !users.has(column)) users.set(column, field);
  }
  return users;
}

/** The field that currently uses `column`, if any. */
export function fieldUsing(mapping: Mapping, column: number): string | null {
  for (const [field, used] of Object.entries(mapping)) if (used === column) return field;
  return null;
}

export function unmatchedRequired(schema: Schema, mapping: Mapping): SchemaField[] {
  return schema.fields.filter((f) => f.required && (mapping[f.key] ?? null) === null);
}

/** File columns no field uses, as [index, header]. */
export function unusedColumns(headers: string[], mapping: Mapping): { index: number; header: string }[] {
  const used = new Set(Object.values(mapping).filter((c): c is number => c !== null));
  return headers.map((header, index) => ({ index, header })).filter((c) => !used.has(c.index));
}

export type MatchKind = "name" | "content" | "manual" | "none";

/** How the current choice for a field came about: the server's guess, or the user's own pick. */
export function matchKind(suggestions: Suggestion[] | undefined, field: string, column: number | null): MatchKind {
  if (column === null) return "none";
  const suggestion = suggestions?.find((s) => s.field === field);
  if (!suggestion || suggestion.column !== column) return "manual";
  if (suggestion.reason === "content") return "content";
  if (suggestion.reason === "none") return "manual";
  return "name";
}

/** Up to `limit` distinct non-empty values of a column, taken from the preview rows. */
export function sampleValues(preview: FileInfo["preview"], column: number | null, limit = 3): string[] {
  if (column === null) return [];
  const out: string[] = [];
  for (const row of preview) {
    const value = row[column]?.trim();
    if (value && !out.includes(value)) out.push(value);
    if (out.length >= limit) break;
  }
  return out;
}

export function fieldLabel(field: SchemaField): string {
  return field.label || field.key;
}

/** What a server that does not say (`limits.formats`) is assumed to read. */
export const ACCEPTED_EXTENSIONS: readonly string[] = [".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".ods"];

/** File extensions behind each kind the server names in `limits.formats`. */
const EXTENSIONS_OF: Record<string, readonly string[]> = {
  csv: [".csv", ".tsv", ".txt"],
  xlsx: [".xlsx", ".xlsm"],
  xls: [".xls"],
  xlsb: [".xlsb"],
  ods: [".ods"],
};

/**
 * The extensions to offer for the kinds of file a server accepts, in the order it lists them.
 * Kinds this version does not know are skipped: nothing is offered that the server did not name.
 */
export function acceptedExtensions(formats: readonly string[] | undefined): readonly string[] {
  if (!Array.isArray(formats)) return ACCEPTED_EXTENSIONS;
  const out: string[] = [];
  for (const kind of formats) {
    for (const extension of EXTENSIONS_OF[String(kind).toLowerCase()] ?? []) {
      if (!out.includes(extension)) out.push(extension);
    }
  }
  // a list was given but names nothing known: text files are the one kind every server reads
  return out.length ? out : (EXTENSIONS_OF.csv ?? ACCEPTED_EXTENSIONS);
}

export function isAcceptedFile(name: string, extensions: readonly string[] = ACCEPTED_EXTENSIONS): boolean {
  const lower = name.toLowerCase();
  return extensions.some((ext) => lower.endsWith(ext));
}
