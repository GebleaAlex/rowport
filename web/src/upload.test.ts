import { describe, expect, it } from "vitest";
import { RowportError } from "./client";
import { columnName, inline } from "./text";
import type { FileInfo } from "./types";
import {
  delimiterName,
  encodingName,
  exceedsLimit,
  fileLimit,
  headLine,
  headWidth,
  lineNumber,
  pinned,
  rawHead,
  refusedForSize,
} from "./upload";

const MB = 1024 * 1024;

describe("the upload size limit", () => {
  it("is checked before anything is sent, when the server told us one", () => {
    expect(exceedsLimit(51 * MB, { max_file_bytes: 50 * MB })).toBe(true);
    expect(exceedsLimit(50 * MB, { max_file_bytes: 50 * MB })).toBe(false);
    expect(fileLimit({ max_file_bytes: 50 * MB, max_rows: 1000 })).toBe(50 * MB);
  });

  it("is not guessed when the server did not send one (older servers)", () => {
    expect(exceedsLimit(900 * MB, undefined)).toBe(false);
    expect(exceedsLimit(900 * MB, {})).toBe(false);
    expect(fileLimit({ max_file_bytes: 0 })).toBeNull();
    expect(fileLimit({ max_file_bytes: Number.NaN })).toBeNull();
  });

  it("recognises a refusal for size: a 413, or a cut connection on a file over the limit", () => {
    const limits = { max_file_bytes: 50 * MB };
    const network = new RowportError(0, "network", "Could not reach the server.");
    expect(refusedForSize(new RowportError(413, "file_too_large", "x"), 10, limits)).toBe(true);
    expect(refusedForSize(new RowportError(413, "payload_too_large", "x"), 10, undefined)).toBe(true);
    expect(refusedForSize(new RowportError(413, "http_error", "x"), 10, undefined)).toBe(true);
    // the server may reset the connection mid-transfer instead of answering 413
    expect(refusedForSize(network, 51 * MB, limits)).toBe(true);
    // a small file and a dead connection is just a dead connection: keep the retry
    expect(refusedForSize(network, 1 * MB, limits)).toBe(false);
    expect(refusedForSize(network, 900 * MB, undefined)).toBe(false);
    expect(refusedForSize(new RowportError(422, "unreadable_file", "x"), 51 * MB, limits)).toBe(false);
    expect(refusedForSize(new Error("boom"), 51 * MB, limits)).toBe(false);
  });
});

describe("the first lines of the file", () => {
  const file = (head: unknown): FileInfo =>
    ({ name: "a.csv", size: 1, kind: "csv", sheet: null, sheets: [], header_row: 2, first_row_number: 4, headers: ["A", "B"], rows: 1, preview: [], head, encoding: null, delimiter: null }) as FileInfo;

  it("are used when the server sends them, and ignored when it does not or sends nonsense", () => {
    expect(rawHead(file([["Export", null], ["A", "B"]]))).toHaveLength(2);
    expect(rawHead(file(undefined))).toBeNull();
    expect(rawHead(file(null))).toBeNull();
    expect(rawHead(file([]))).toBeNull();
    expect(rawHead(file("abc"))).toBeNull();
    expect(rawHead(file([["a"], "b"]))).toBeNull();
  });

  it("are skipped above the header row, the header on it, data below", () => {
    expect([0, 1, 2, 3].map((line) => headLine(line, 2))).toEqual(["skipped", "skipped", "header", "data"]);
    expect([0, 1].map((line) => headLine(line, null))).toEqual(["data", "data"]);
    expect(headLine(0, 0)).toBe("header");
  });

  it("are numbered as in the user's file: from head_start, not from 1", () => {
    expect([0, 1, 2].map((index) => lineNumber({ head_start: 1 }, index))).toEqual([1, 2, 3]);
    // an Excel sheet whose used range starts on row 5
    expect([0, 1, 2].map((index) => lineNumber({ head_start: 5 }, index))).toEqual([5, 6, 7]);
    expect(lineNumber({}, 3)).toBe(4);
    expect(lineNumber({ head_start: 0 }, 0)).toBe(1);
    expect(lineNumber({ head_start: Number.NaN }, 0)).toBe(1);
  });

  it("are as wide as the longest of them", () => {
    expect(headWidth([["title"], ["a", "b", "c"], []])).toBe(3);
    expect(headWidth([["a"]], ["A", "B"])).toBe(2);
    expect(headWidth([[]])).toBe(0);
  });
});

describe("how a CSV file was read", () => {
  it("recognises the encodings the server names", () => {
    expect(["utf-8", "utf-8-sig", "UTF8", "utf_8"].map(encodingName)).toEqual(["utf8", "utf8", "utf8", "utf8"]);
    expect(["cp1250", "windows-1250", "Windows1250"].map(encodingName)).toEqual(["cp1250", "cp1250", "cp1250"]);
    expect(encodingName("cp1252")).toBe("cp1252");
    expect(["utf-16", "utf-16-le", "utf-16-be", "utf_16_le"].map(encodingName)).toEqual(["utf16", "utf16", "utf16", "utf16"]);
    expect(encodingName("shift_jis")).toBeNull();
    expect(encodingName(null)).toBeNull();
  });

  it("shows in the drop-downs what the server says is pinned, and 'detect' for the rest", () => {
    expect(pinned({ chosen: { encoding: "cp1250" } }, "encoding")).toBe("cp1250");
    expect(pinned({ chosen: { encoding: "cp1250" } }, "delimiter")).toBe("auto");
    expect(pinned({ chosen: {} }, "encoding")).toBe("auto");
    expect(pinned({ chosen: { delimiter: "\t" } }, "delimiter")).toBe("\t");
    expect(pinned({ chosen: { delimiter: ";", encoding: "utf-16" } }, "delimiter")).toBe(";");
    // the server's name for an encoding need not be the option's value
    expect(pinned({ chosen: { encoding: "utf-8" } }, "encoding")).toBe("utf-8-sig");
    expect(pinned({ chosen: { encoding: "windows-1252" } }, "encoding")).toBe("cp1252");
    expect(pinned({ chosen: { encoding: "utf-16-le" } }, "encoding")).toBe("utf-16");
    // pinned through the API to something the widget does not offer: kept as it is
    expect(pinned({ chosen: { encoding: "shift_jis" } }, "encoding")).toBe("shift_jis");
    expect(pinned({ chosen: { delimiter: "^" } }, "delimiter")).toBe("^");
    expect(pinned({ chosen: { encoding: "auto" } }, "encoding")).toBe("auto");
  });

  it("does not guess what is pinned when the server does not say (older servers)", () => {
    expect(pinned({}, "encoding")).toBeNull();
    expect(pinned({ chosen: undefined }, "delimiter")).toBeNull();
  });

  it("recognises the delimiters", () => {
    expect([",", ";", "\t", "|"].map(delimiterName)).toEqual(["comma", "semicolon", "tab", "pipe"]);
    expect(delimiterName("^")).toBeNull();
    expect(delimiterName(null)).toBeNull();
  });
});

describe("file content inside our sentences", () => {
  it("loses direction overrides and control characters", () => {
    expect(inline("invoice‮xcod.exe")).toBe("invoicexcod.exe");
    expect(inline("⁦a⁩‏b﻿")).toBe("ab");
    expect(inline("a\u0000b\u0007c")).toBe("abc");
  });

  it("stays on one line and within a length", () => {
    expect(inline("  two\nlines\tand   spaces ")).toBe("two lines and spaces");
    const long = inline("x".repeat(300));
    expect(long).toHaveLength(80);
    expect(long.endsWith("…")).toBe(true);
    expect(inline("x".repeat(80))).toBe("x".repeat(80));
    // cut between characters, not inside a surrogate pair
    expect(inline("😀".repeat(100), 10)).toBe(`${"😀".repeat(9)}…`);
    expect(inline(null)).toBe("");
  });

  it("keeps markup as text: it is escaped where it is shown, not rewritten here", () => {
    expect(inline('<img src=x onerror="alert(1)">')).toBe('<img src=x onerror="alert(1)">');
  });

  it("names a column without a name by its position", () => {
    const unnamed = (n: number) => `Column ${n}`;
    expect(columnName("E-mail", 1, unnamed)).toBe("E-mail");
    expect(columnName("", 1, unnamed)).toBe("Column 2");
    expect(columnName("  ‮ ", 4, unnamed)).toBe("Column 5");
    expect(columnName(null, 0, unnamed)).toBe("Column 1");
  });
});
