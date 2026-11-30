import { describe, expect, it } from "vitest";
import { createT, pluralForm } from "./i18n";
import {
  acceptedExtensions,
  assignColumn,
  columnUsers,
  completeMapping,
  editedAfter,
  fieldUsing,
  isAcceptedFile,
  matchKind,
  sameMapping,
  sampleValues,
  stepAfterSync,
  stepForStatus,
  unmatchedRequired,
  unusedColumns,
} from "./mapping";
import type { Schema, Suggestion } from "./types";

const schema: Schema = {
  name: "customers",
  fields: [
    { key: "name", type: "string", label: "Full name", required: true },
    { key: "email", type: "email", label: "E-mail", required: true },
    { key: "country", type: "choice" },
  ],
};
const headers = ["Full Name", "E-mail", "Country", "Notes"];

describe("mapping state", () => {
  it("resumes at the step the session status implies", () => {
    expect(["empty", "mapping", "review", "committed", "???"].map(stepForStatus)).toEqual([
      "upload",
      "match",
      "review",
      "done",
      "upload",
    ]);
  });

  it("keeps the user's step after a re-read unless the session is not there, or is finished", () => {
    expect(stepAfterSync("upload", "mapping")).toBe("upload");
    expect(stepAfterSync("upload", "review")).toBe("upload");
    expect(stepAfterSync("match", "review")).toBe("match");
    expect(stepAfterSync("review", "review")).toBe("review");
    // another tab chose another file or header row: the review is gone
    expect(stepAfterSync("review", "mapping")).toBe("match");
    expect(stepAfterSync("match", "empty")).toBe("upload");
    // imported elsewhere: nothing left to do on any step
    expect(stepAfterSync("upload", "committed")).toBe("done");
    expect(stepAfterSync("review", "committed")).toBe("done");
    expect(stepAfterSync(null, "review")).toBe("review");
  });

  it("takes 'edited' from the server's answer to a change, and assumes it when the answer does not say", () => {
    expect(editedAfter({ edited: true })).toBe(true);
    // e.g. a replacement that matched nothing in a session with no corrections yet
    expect(editedAfter({ edited: false })).toBe(false);
    // an older server: something was just changed, so there is something to lose
    expect(editedAfter({})).toBe(true);
    expect(editedAfter({ edited: "yes" })).toBe(true);
  });

  it("completes a server mapping: one entry per field, impossible columns dropped", () => {
    expect(completeMapping(schema, { name: 0, email: 9 }, headers.length)).toEqual({ name: 0, email: null, country: null });
    expect(completeMapping(schema, undefined, headers.length)).toEqual({ name: null, email: null, country: null });
    // the same column twice: the first field keeps it
    expect(completeMapping(schema, { name: 1, email: 1 }, headers.length)).toEqual({ name: 1, email: null, country: null });
  });

  it("assigns a free column and clears one", () => {
    const start = { name: 0, email: null, country: null };
    expect(assignColumn(start, "email", 1)).toEqual({ name: 0, email: 1, country: null });
    expect(assignColumn(start, "name", null)).toEqual({ name: null, email: null, country: null });
    expect(start).toEqual({ name: 0, email: null, country: null }); // not mutated
  });

  it("swaps when the column already feeds another field", () => {
    const start = { name: 0, email: 1, country: 2 };
    expect(assignColumn(start, "name", 1)).toEqual({ name: 1, email: 0, country: 2 });
    // the taker had nothing: the other field ends up unmatched
    expect(assignColumn({ name: null, email: 1, country: 2 }, "name", 1)).toEqual({ name: 1, email: null, country: 2 });
    const next = assignColumn(start, "country", 0);
    expect(new Set(Object.values(next)).size).toBe(3); // still one field per column
  });

  it("finds who uses a column, required fields left out and columns not imported", () => {
    const mapping = { name: null, email: 1, country: 2 };
    expect(fieldUsing(mapping, 2)).toBe("country");
    expect(fieldUsing(mapping, 0)).toBeNull();
    expect(unmatchedRequired(schema, mapping).map((f) => f.key)).toEqual(["name"]);
    expect(unusedColumns(headers, mapping)).toEqual([
      { index: 0, header: "Full Name" },
      { index: 3, header: "Notes" },
    ]);
  });

  it("knows when the matching is the one already checked, and who uses each column", () => {
    const checked = { name: 0, email: 1, country: null };
    expect(sameMapping(checked, { email: 1, name: 0, country: null })).toBe(true);
    expect(sameMapping(checked, { name: 0, email: 1 })).toBe(true); // a missing field is "don't import"
    expect(sameMapping(checked, { name: 0, email: 2, country: null })).toBe(false);
    expect(sameMapping(checked, { name: 0, email: 1, country: 3 })).toBe(false);
    expect([...columnUsers({ name: 0, email: 1, country: null })]).toEqual([
      [0, "name"],
      [1, "email"],
    ]);
  });

  it("says how a match came about", () => {
    const suggestions: Suggestion[] = [
      { field: "name", column: 0, confidence: 1, reason: "name" },
      { field: "email", column: 1, confidence: 0.8, reason: "name+content" },
      { field: "country", column: 2, confidence: 0.6, reason: "content" },
    ];
    expect(matchKind(suggestions, "name", 0)).toBe("name");
    expect(matchKind(suggestions, "email", 1)).toBe("name");
    expect(matchKind(suggestions, "country", 2)).toBe("content");
    expect(matchKind(suggestions, "country", 3)).toBe("manual");
    expect(matchKind(suggestions, "country", null)).toBe("none");
    expect(matchKind(undefined, "name", 0)).toBe("manual");
  });

  it("samples distinct, non-empty values of a column", () => {
    const preview = [
      ["Ana", "RO"],
      ["Bob", null],
      ["Ana", " RO "],
      ["Cy", "DE"],
      ["Di", "FR"],
    ];
    expect(sampleValues(preview, 0)).toEqual(["Ana", "Bob", "Cy"]);
    expect(sampleValues(preview, 1, 2)).toEqual(["RO", "DE"]);
    expect(sampleValues(preview, null)).toEqual([]);
    expect(sampleValues(preview, 7)).toEqual([]);
  });

  it("accepts spreadsheets by extension, whatever the case", () => {
    expect(["a.csv", "A.XLSX", "b.tsv", "c.txt", "d.xlsm", "e.xls", "f.ods"].every((name) => isAcceptedFile(name))).toBe(true);
    expect(["a.pdf", "csv", "b.xlsx.zip"].some((name) => isAcceptedFile(name))).toBe(false);
  });

  it("offers the extensions of the kinds the server accepts, and no others", () => {
    const usual = acceptedExtensions(["csv", "xlsx", "xls"]);
    expect(usual).toEqual([".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls"]);
    expect(isAcceptedFile("book.ods", usual)).toBe(false);
    expect(isAcceptedFile("book.xlsb", usual)).toBe(false);
    expect(isAcceptedFile("Book.XLSM", usual)).toBe(true);
    expect(acceptedExtensions(["csv", "xlsx", "xls", "xlsb", "ods"])).toEqual([".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"]);
    expect(acceptedExtensions(["csv"])).toEqual([".csv", ".tsv", ".txt"]);
    // a kind this version has not heard of is not guessed at
    expect(acceptedExtensions(["CSV", "numbers", "csv"])).toEqual([".csv", ".tsv", ".txt"]);
    // a server that does not say: what the widget always offered
    expect(acceptedExtensions(undefined)).toContain(".ods");
    expect(acceptedExtensions([])).toEqual([".csv", ".tsv", ".txt"]);
  });
});

describe("strings", () => {
  it("counts rows in English and Romanian", () => {
    const en = createT("en");
    const ro = createT("ro");
    expect([1, 2, 1200].map((n) => en.count("rows", n))).toEqual(["1 row", "2 rows", "1,200 rows"]);
    expect([1, 2, 19, 20, 101, 119, 146, 1200].map((n) => ro.count("rows", n))).toEqual([
      "1 rând",
      "2 rânduri",
      "19 rânduri",
      "20 de rânduri",
      "101 rânduri",
      "119 rânduri",
      "146 de rânduri",
      "1.200 de rânduri",
    ]);
    expect(pluralForm("ro", 0)).toBe(1);
  });

  it("fills placeholders and names field types", () => {
    expect(createT("en")("review.import", { rows: "3 rows" })).toBe("Import 3 rows");
    // a value that looks like a placeholder is not expanded a second time
    expect(createT("en")("match.usedBy", { column: "{field}", field: "E-mail" })).toBe("{field} (used by E-mail)");
    expect(createT("en").type("decimal")).toBe("Decimal");
    expect(createT("en").type("geo")).toBe("geo");
  });
});
