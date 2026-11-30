/** Shapes of the rowport HTTP API, as the server sends them. */

export type Locale = "en" | "ro";
export type Theme = "light" | "dark" | "auto";
export type SessionStatus = "empty" | "mapping" | "review" | "committed";

export interface SchemaChoice {
  value: string;
  label?: string;
  aliases?: string[];
}

export interface SchemaField {
  key: string;
  type: string;
  label?: string;
  required?: boolean;
  unique?: boolean;
  description?: string;
  example?: string;
  choices?: SchemaChoice[];
  [option: string]: unknown;
}

export interface Schema {
  name?: string;
  fields: SchemaField[];
  rules?: unknown[];
}

export interface Counts {
  rows: number;
  invalid_rows: number;
  issues: number;
}

export interface FileInfo {
  name: string;
  size: number;
  kind: string;
  sheet: string | null;
  sheets: string[];
  /** 0-based row of the column names, or null when the file has none. */
  header_row: number | null;
  /** The line of the first data row in the user's file (1-based). */
  first_row_number: number;
  headers: string[];
  rows: number;
  preview: (string | null)[][];
  /**
   * Up to 20 rows of the file exactly as read, before the header row is applied. `head[i]` is
   * line `head_start + i` of the file; `header_row` is an index into it. Older servers do not send it.
   */
  head?: (string | null)[][];
  /** The file line (or Excel row) of `head[0]`. 1 when left out. */
  head_start?: number;
  /** The encoding and delimiter the file was read with, detected or chosen. */
  encoding: string | null;
  delimiter: string | null;
  /**
   * Only what the user pinned with `PUT /source`, e.g. `{ encoding: "cp1250" }`; `{}` when
   * everything is detected. Older servers do not send it.
   */
  chosen?: { encoding?: string; delimiter?: string };
}

export interface Suggestion {
  field: string;
  column: number | null;
  confidence: number;
  reason: "name" | "content" | "name+content" | "none" | (string & {});
}

/** Field key to the index of the file column that feeds it, or null for "don't import". */
export type Mapping = Record<string, number | null>;

export interface Note {
  field: string;
  code: string;
  assumed: string;
  message: string;
}

export interface CommittedSummary {
  at: number;
  rows: number;
  skipped: number;
}

/** What the server accepts. Older servers do not send it. */
export interface Limits {
  max_file_bytes?: number;
  max_rows?: number;
  max_columns?: number;
  /** Kinds of file accepted: "csv" (also .tsv and .txt), "xlsx" (also .xlsm), "xls", "xlsb", "ods". */
  formats?: string[];
}

export interface SessionState {
  id: string;
  status: SessionStatus;
  version: number;
  schema: Schema;
  /** The host's own bookkeeping; only sent to the host's backend, never to a browser token. */
  metadata?: Record<string, unknown>;
  counts: Counts;
  /**
   * Cells were edited or replaced, or rows removed, since the last mapping. Sending a mapping
   * again discards those changes. Older servers do not send it.
   */
  edited?: boolean;
  file: FileInfo | null;
  mapping?: Mapping;
  suggestions?: Suggestion[];
  notes?: Note[];
  committed?: CommittedSummary;
  limits?: Limits;
  /** When the browser's token runs out, in Unix seconds. Absent for an API key and in demo mode. */
  expires_at?: number;
}

export interface CellIssue {
  code: string;
  message: string;
  suggestion?: string;
}

export interface Row {
  /** Stable id of the row inside the session; use it for edits. */
  row: number;
  /** The line in the user's file; show this one. */
  number: number;
  values: Record<string, string | null>;
  issues: Record<string, CellIssue>;
}

export interface RowsQuery {
  offset?: number;
  limit?: number;
  only?: "all" | "invalid" | "valid";
  field?: string | null;
  code?: string | null;
  search?: string | null;
}

export interface RowsPage {
  total: number;
  offset: number;
  limit: number;
  rows: Row[];
  version: number;
  counts: Counts;
}

export interface IssueValue {
  value: string | null;
  count: number;
  suggestion?: string;
}

export interface IssueGroup {
  field: string;
  label: string;
  code: string;
  count: number;
  distinct: number;
  message: string;
  values: IssueValue[];
}

export interface IssuesResponse {
  issues: IssueGroup[];
  notes: Note[];
  counts: Counts;
  version: number;
}

export interface CellEdit {
  row: number;
  field: string;
  value: string | null;
}

export interface Mutation {
  version: number;
  counts: Counts;
  /** Whether the session now holds corrections a new mapping would discard. Older servers do not send it. */
  edited?: boolean;
}

export interface SourceChoice {
  /** Left out: stay on the current sheet. */
  sheet?: string | number | null;
  /** Index into `file.head`, null for "no header row". Left out or "auto": find it again. */
  header_row?: number | "auto" | null;
  /** CSV only: one character, or "auto". Left out: keep what was used. */
  delimiter?: string;
  /** CSV only: such as "cp1250", or "auto". Left out: keep what was used. */
  encoding?: string;
}

export interface ReplacePair {
  old: string | null;
  new: string | null;
}
