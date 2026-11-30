/** Decisions of the Upload step that need no DOM: the size check and the raw "first lines" table. */

import { RowportError } from "./client";
import type { FileInfo, Limits } from "./types";

/** The server's upload limit in bytes, when it told us one that makes sense. */
export function fileLimit(limits: Limits | undefined): number | null {
  const bytes = limits?.max_file_bytes;
  return typeof bytes === "number" && Number.isFinite(bytes) && bytes > 0 ? bytes : null;
}

export function exceedsLimit(size: number, limits: Limits | undefined): boolean {
  const limit = fileLimit(limits);
  return limit !== null && size > limit;
}

/**
 * Was this upload refused for its size? Either the server said so (413), or the file is over the
 * known limit and the connection broke: a server may cut an oversized upload off mid-transfer
 * instead of reading all of it to answer properly.
 */
export function refusedForSize(error: unknown, size: number, limits: Limits | undefined): boolean {
  if (!(error instanceof RowportError)) return false;
  if (error.code === "file_too_large" || error.code === "payload_too_large" || error.status === 413) return true;
  return error.code === "network" && exceedsLimit(size, limits);
}

export type HeadLine = "skipped" | "header" | "data";

/** What a line of the raw file is, given where the column names are (null: the file has none). */
export function headLine(index: number, headerRow: number | null): HeadLine {
  if (headerRow === null) return "data";
  return index < headerRow ? "skipped" : index === headerRow ? "header" : "data";
}

/** The raw first lines of the file, if this server sends them and they are usable. */
export function rawHead(file: FileInfo): (string | null)[][] | null {
  const head = file.head;
  if (!Array.isArray(head) || head.length === 0 || !head.every(Array.isArray)) return null;
  return head;
}

/** The number a line of `file.head` has in the user's file (or the Excel row): what to show next to it. */
export function lineNumber(file: Pick<FileInfo, "head_start">, index: number): number {
  const start = file.head_start;
  return (typeof start === "number" && Number.isFinite(start) && start >= 1 ? Math.floor(start) : 1) + index;
}

/** Text encodings offered when a CSV file reads wrong: [value sent to the server, name]. */
export const ENCODINGS = [
  ["utf-8-sig", "utf8"], // reads UTF-8 with or without a byte-order mark
  ["cp1250", "cp1250"],
  ["cp1252", "cp1252"],
  ["utf-16", "utf16"],
] as const;

/** Delimiters offered: [character sent to the server, name]. */
export const DELIMITERS = [
  [",", "comma"],
  [";", "semicolon"],
  ["\t", "tab"],
  ["|", "pipe"],
] as const;

export type EncodingName = (typeof ENCODINGS)[number][1];
export type DelimiterName = (typeof DELIMITERS)[number][1];

/** Which of the offered encodings the server's name for one is (Python codec names vary), or null. */
export function encodingName(encoding: string | null | undefined): EncodingName | null {
  const name = (encoding ?? "").toLowerCase().replace(/[\s_]/g, "-");
  if (/^utf-?8(-sig)?$/.test(name)) return "utf8";
  if (/^(cp|windows-?)1250$/.test(name)) return "cp1250";
  if (/^(cp|windows-?)1252$/.test(name)) return "cp1252";
  if (/^utf-?16(-?[lb]e)?$/.test(name)) return "utf16";
  return null;
}

export function delimiterName(delimiter: string | null | undefined): DelimiterName | null {
  return DELIMITERS.find(([character]) => character === delimiter)?.[1] ?? null;
}

/**
 * What the encoding or delimiter drop-down should show, from what the server says the user
 * pinned (`file.chosen`): the value of the matching option, "auto" when nothing is pinned, the
 * pinned value itself when it is not one of the options (set through the API). Null when the
 * server does not say (older servers): the page then only knows what was chosen since it loaded.
 */
export function pinned(file: Pick<FileInfo, "chosen">, what: "encoding" | "delimiter"): string | null {
  const chosen = file.chosen;
  if (typeof chosen !== "object" || chosen === null) return null;
  const value = chosen[what];
  if (typeof value !== "string" || value === "" || value === "auto") return "auto";
  if (what === "delimiter") return value;
  const name = encodingName(value);
  return ENCODINGS.find(([, known]) => known === name)?.[0] ?? value;
}

/** How many columns the raw table needs: lines of a file need not be equally long. */
export function headWidth(head: (string | null)[][], headers: string[] = []): number {
  return head.reduce((widest, line) => Math.max(widest, line.length), headers.length);
}
