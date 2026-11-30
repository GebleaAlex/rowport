/**
 * Text that comes from the user's file (cell values, column names, the file name) is shown in two
 * ways. Inside its own element it is shown as it is, and CSS (`unicode-bidi: isolate`) keeps any
 * direction marks in it from reordering the text around. When it goes *into one of our sentences*
 * (a label, an option, an announcement) there is no element to contain it, so it is cleaned here.
 */

/** Controls, and the marks that reorder or hide the text around them (bidi embeddings, overrides, isolates, BOM). */
const HIDDEN = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f‎‏‪-‮⁦-⁩﻿]/g;

/**
 * A value from the file made fit to sit inside a sentence: no control or direction marks, on one
 * line, and not longer than `max` characters (the rest becomes "…").
 */
export function inline(text: string | null | undefined, max = 80): string {
  const clean = (text ?? "").replace(HIDDEN, "").replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  // by code point, so an emoji or other astral character at the cut is not split in half
  const points = Array.from(clean);
  return points.length <= max ? clean : `${points.slice(0, max - 1).join("").trimEnd()}…`;
}

/** The name to show for a column of the file; a column without one is called by its position. */
export function columnName(header: string | null | undefined, index: number, unnamed: (n: number) => string, max = 60): string {
  return inline(header, max) || unnamed(index + 1);
}
