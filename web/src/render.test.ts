/**
 * What the steps draw for a given session, rendered to a string (no browser needed). This is
 * where content from the user's file meets markup, so it is also where escaping is checked.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RowportError, type RowportClient } from "./client";
import { ErrorBanner } from "./components/common";
import { groupMessage } from "./components/IssuePanel";
import { createT } from "./i18n";
import { MatchStep } from "./steps/Match";
import { UploadStep } from "./steps/Upload";
import type { FileInfo, SessionState } from "./types";

const client = {} as RowportClient; // nothing is requested while rendering
const nothing = () => undefined;
const unhandled = () => false;
const HOSTILE = '<img src=x onerror="alert(1)">';

function session(file: Partial<FileInfo>, extra: Partial<SessionState> = {}): SessionState {
  return {
    id: "s",
    status: "mapping",
    version: 2,
    schema: {
      fields: [
        { key: "name", type: "string", label: "Full name", required: true },
        { key: "email", type: "email", label: "E-mail" },
      ],
    },
    metadata: {},
    counts: { rows: 2, invalid_rows: 0, issues: 0 },
    file: {
      name: "customers.csv",
      size: 2048,
      kind: "csv",
      sheet: null,
      sheets: [],
      header_row: 2,
      first_row_number: 4,
      headers: ["Full Name", "E-mail"],
      rows: 2,
      preview: [
        ["Ana Pop", "ana@example.com"],
        [HOSTILE, "bob@example.com"],
      ],
      encoding: "utf-8",
      delimiter: ";",
      ...file,
    },
    mapping: { name: 0, email: 1 },
    suggestions: [],
    ...extra,
  };
}

function upload(state: SessionState, locale: "en" | "ro" = "en"): string {
  return renderToStaticMarkup(
    createElement(UploadStep, { client, t: createT(locale), session: state, onSession: nothing, onNext: nothing, onFailure: unhandled }),
  );
}

const head = [["Customer export 2024", null], [null, null], ["Full Name", "E-mail"], ["Ana Pop", "ana@example.com"], [HOSTILE, "bob@example.com"]];

describe("Upload: the first lines of the file", () => {
  it("shows the raw lines with their numbers and marks the detected header row", () => {
    const html = upload(session({ head }));
    expect(html).toContain("First lines of your file");
    const lines = html.match(/<tr class="rp-head-line[^"]*"/g) ?? [];
    expect(lines).toEqual([
      '<tr class="rp-head-line rp-head-skipped"',
      '<tr class="rp-head-line rp-head-skipped"',
      '<tr class="rp-head-line rp-head-header"',
      '<tr class="rp-head-line rp-head-data"',
      '<tr class="rp-head-line rp-head-data"',
    ]);
    // every line can be made the header from the keyboard; the current one says so
    expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(html.match(/aria-pressed="false"/g)).toHaveLength(4);
    expect(html).toContain('aria-label="Line 3: use as the header row"');
    expect(html).toContain("Column names are on line 3.");
    expect(html).toContain("Customer export 2024");
    // the picker replaces the row drop-down of older servers
    expect(html).not.toContain("Column names are on</label>");
    expect(html).toContain("My file has no header row");
    expect(html).toContain("Detect automatically");
  });

  it("numbers the lines as the file does when the table starts further down (head_start)", () => {
    // an Excel sheet whose first used row is 5: head[2] is row 7 of the sheet, and still index 2 for the server
    const html = upload(session({ head, head_start: 5, kind: "excel", sheet: "Sheet1", sheets: ["Sheet1"], encoding: null, delimiter: null }));
    expect(html).toContain('aria-label="Line 7: use as the header row"');
    expect(html).toContain("Column names are on line 7.");
    expect(html).toMatch(/aria-pressed="true"[^>]*>7<\/button>/);
    expect(html).toMatch(/aria-pressed="false"[^>]*>5<\/button>/);
    expect(html).not.toMatch(/>1<\/button>/);
  });

  it("offers encoding and delimiter for a CSV file, showing how it was read, and not for a workbook", () => {
    const csv = upload(session({ head, encoding: "cp1250", delimiter: ";" }));
    expect(csv).toContain("<summary>The text looks wrong?</summary>");
    expect(csv).toContain("Read as: Windows-1250 (Central European) · Semicolon (;)");
    for (const option of ["Detect automatically", "UTF-8", "Windows-1252 (Western European)", "UTF-16", "Comma (,)", "Tab", "Vertical bar (|)"]) {
      expect(csv).toContain(`${option}</option>`);
    }
    expect(csv).toContain('<option value="utf-8-sig">UTF-8</option>');
    expect(upload(session({ head, encoding: "utf-8", delimiter: "\t" }), "ro")).toContain("Citit ca: UTF-8 · Tab");
    // an encoding or delimiter we have no name for is shown as the server calls it
    expect(upload(session({ head, encoding: "shift_jis", delimiter: "^" }))).toContain("Read as: shift_jis · “^”");
    const workbook = upload(session({ head, kind: "excel", sheet: "Sheet1", sheets: ["Sheet1"], encoding: null, delimiter: null }));
    expect(workbook).not.toContain("The text looks wrong?");
  });

  it("shows the pinned encoding and delimiter after a reload, and 'Detect automatically' otherwise", () => {
    const selected = (html: string) => (html.match(/<option value="[^"]*" selected="">[^<]*<\/option>/g) ?? []).join(" ");
    // what a freshly loaded page gets from the server: cp1250 pinned, the delimiter detected
    const pinnedEncoding = upload(session({ head, encoding: "cp1250", delimiter: ";", chosen: { encoding: "cp1250" } }));
    expect(selected(pinnedEncoding)).toBe(
      '<option value="cp1250" selected="">Windows-1250 (Central European)</option> <option value="auto" selected="">Detect automatically</option>',
    );
    // nothing pinned: both say detect, even though the file was read as cp1250 with semicolons
    const detected = upload(session({ head, encoding: "cp1250", delimiter: ";", chosen: {} }));
    expect(selected(detected)).toBe(
      '<option value="auto" selected="">Detect automatically</option> <option value="auto" selected="">Detect automatically</option>',
    );
    expect(detected).toContain("Read as: Windows-1250 (Central European) · Semicolon (;)");
    const both = upload(session({ head, encoding: "utf-8", delimiter: "\t", chosen: { encoding: "utf-8", delimiter: "\t" } }), "ro");
    expect(selected(both)).toBe('<option value="utf-8-sig" selected="">UTF-8</option> <option value="\t" selected="">Tab</option>');
    // pinned to something the lists do not have: shown as an option of its own
    const odd = upload(session({ head, encoding: "shift_jis", delimiter: "^", chosen: { encoding: "shift_jis", delimiter: "^" } }));
    expect(selected(odd)).toBe('<option value="shift_jis" selected="">shift_jis</option> <option value="^" selected="">“^”</option>');
    // an older server says nothing about it: detect, until the user chooses on this page
    expect(selected(upload(session({ head, encoding: "cp1250", delimiter: ";" })))).toBe(
      '<option value="auto" selected="">Detect automatically</option> <option value="auto" selected="">Detect automatically</option>',
    );
  });

  it("offers only the kinds of file the server accepts", () => {
    const empty = { ...session({}), file: null, status: "empty" as const };
    const usual = upload({ ...empty, limits: { formats: ["csv", "xlsx", "xls"] } });
    expect(usual).toContain('accept=".csv,.tsv,.txt,.xlsx,.xlsm,.xls"');
    expect(usual).toContain("Accepted files: .csv, .tsv, .txt, .xlsx, .xlsm, .xls");
    expect(usual).not.toContain(".ods");
    expect(usual).not.toContain(".xlsb");
    expect(upload({ ...empty, limits: { formats: ["csv", "xlsx", "xls", "ods"] } }, "ro")).toContain(
      "Fișiere acceptate: .csv, .tsv, .txt, .xlsx, .xlsm, .xls, .ods",
    );
  });

  it("says so when the file has no header row", () => {
    const html = upload(session({ head, header_row: null, headers: ["Column 1", "Column 2"] }), "ro");
    expect(html).not.toContain("rp-head-header");
    expect(html).toContain("Fără rând de antet: coloanele sunt numerotate.");
    expect(html).toMatch(/<input[^>]*type="checkbox"[^>]*checked=""/);
    expect(html).toContain('aria-label="Linia 1: folosește-o ca rând de antet"');
  });

  it("falls back to the server's preview when the server sends no head", () => {
    const html = upload(session({}));
    expect(html).not.toContain("rp-head-line");
    expect(html).toContain("rp-preview-header");
    expect(html).toContain("Column names are on</label>");
    expect(html).toContain("Preview");
    expect(html).toContain("Ana Pop");
  });

  it("draws file content as text, in both tables", () => {
    for (const html of [upload(session({ head })), upload(session({}))]) {
      expect(html).not.toContain("<img");
      expect(html).toContain("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;");
    }
  });

  it("draws a limited number of columns of a very wide file and counts the rest", () => {
    const wide = Array.from({ length: 500 }, (_, index) => `c${index}`);
    const html = upload(session({ head: [wide, wide], headers: wide, header_row: 0 }));
    expect(html.match(/<td/g)).toHaveLength(100);
    expect(html).toContain("Not shown here: 450 columns.");
  });

  it("states the server's limits next to the file types, when it knows them", () => {
    const empty = { ...session({}), file: null, status: "empty" as const };
    expect(upload(empty)).not.toContain("Up to");
    expect(upload({ ...empty, limits: { max_file_bytes: 50 * 1024 * 1024 } })).toContain("Up to 50 MB.");
    expect(upload({ ...empty, limits: { max_file_bytes: 50 * 1024 * 1024, max_rows: 1_000_000 } }, "ro")).toContain(
      "Cel mult 50 MB și 1.000.000 de rânduri.",
    );
  });
});

describe("Match: column names from the file", () => {
  function match(state: SessionState): string {
    return renderToStaticMarkup(
      createElement(MatchStep, {
        client,
        t: createT("en"),
        session: state,
        file: state.file as FileInfo,
        onSession: nothing,
        onBack: nothing,
        onForward: nothing,
        onFailure: unhandled,
      }),
    );
  }

  it("are escaped, stripped of direction overrides, shortened, and named by position when empty", () => {
    const headers = [HOSTILE, "", "evil‮liame", "x".repeat(300)];
    const html = match(session({ headers }, { mapping: { name: null, email: null } }));
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;</option>");
    expect(html).toContain(">Column 2</option>");
    expect(html).toContain(">evilliame</option>");
    expect(html).not.toContain("‮</option>");
    expect(html).not.toMatch(/x{61}[^<]*<\/option>/);
    // in its own element the name is shown whole: CSS isolates its direction and cuts it with an ellipsis
    expect(html).toContain(`<span class="rp-chip-text">${"x".repeat(300)}</span>`);
    // ids come from positions, never from keys or values
    expect(html).not.toMatch(/id="[^"]*(name|email|img)[^"]*"/);
  });

  it("copes with a schema of 40 fields and a file of 500 columns", () => {
    const fields = Array.from({ length: 40 }, (_, index) => ({ key: `f${index}`, type: "string", label: `Field ${index}` }));
    const headers = Array.from({ length: 500 }, (_, index) => `Column header ${index}`);
    const state = session({ headers }, { schema: { fields }, mapping: Object.fromEntries(fields.map((f, index) => [f.key, index])) });
    const html = match(state);
    expect(html.match(/<select/g)).toHaveLength(40);
    expect(html).toContain("Column header 499");
    expect(html).toContain("Column header 3 (used by Field 3)");
  });

  it("does not warn about lost corrections while the matching is the one already checked", () => {
    const reviewed = session({}, { status: "review" });
    expect(match(reviewed)).not.toContain("Corrections you made");
    expect(match(session({}))).not.toContain("Corrections you made");
  });
});

describe("issue summaries", () => {
  const group = { field: "email", label: "E-mail", count: 2, distinct: 2, values: [] };

  it("are shown as the server wrote them, braces included", () => {
    const t = createT("en");
    expect(groupMessage({ ...group, code: "pattern", message: "Must look like {name}@example.com." }, t)).toBe("Must look like {name}@example.com.");
    expect(groupMessage({ ...group, code: "duplicate", message: "Repeats a value from an earlier row." }, t)).toBe(
      "Repeats a value from an earlier row.",
    );
    // only an older server's unfinished "duplicate" summary is reworded
    expect(groupMessage({ ...group, code: "duplicate", message: "Same as row {row}." }, t)).toBe("Repeats a value from an earlier row.");
  });
});

describe("ErrorBanner", () => {
  it("shows the localized sentence, the server's detail under it, and a retry", () => {
    const error = new RowportError(502, "commit_failed", `host says ${HOSTILE}`);
    const html = renderToStaticMarkup(createElement(ErrorBanner, { error, t: createT("ro"), onRetry: nothing }));
    expect(html).toContain('role="alert"');
    expect(html).toContain("Aplicația nu a putut salva rândurile");
    expect(html).toContain('<span class="rp-banner-detail">Host says &lt;img');
    expect(html).not.toContain("<img");
    expect(html).toContain("Încearcă din nou</button>");
  });

  it("has no retry when none would help, and draws nothing without an error", () => {
    const t = createT("en");
    expect(renderToStaticMarkup(createElement(ErrorBanner, { error: "The file is too large (limit 50 MB).", t }))).not.toContain("<button");
    expect(renderToStaticMarkup(createElement(ErrorBanner, { error: null, t }))).toBe("");
  });
});
