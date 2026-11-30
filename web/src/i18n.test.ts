import { describe, expect, it } from "vitest";
import { RowportError } from "./client";
import { createT, megabytes, readableReason, sentence } from "./i18n";

const en = createT("en");
const ro = createT("ro");

describe("request errors in the user's language", () => {
  const codes: [status: number, code: string][] = [
    [0, "network"],
    [200, "bad_response"],
    [401, "unauthorized"],
    [403, "forbidden"],
    [404, "not_found"],
    [409, "wrong_state"],
    [409, "version_conflict"],
    [413, "file_too_large"],
    [413, "payload_too_large"],
    [422, "unreadable_file"],
    [422, "invalid_request"],
    [503, "busy"],
    [500, "internal"],
    [502, "commit_failed"],
    [500, "http_error"],
  ];

  it("has a sentence of its own for every code the server can send, in both languages", () => {
    const fallback = { en: en("error.title"), ro: ro("error.title") };
    for (const [status, code] of codes) {
      const error = new RowportError(status, code, code);
      const english = en.errorText(error).message;
      const romanian = ro.errorText(error).message;
      expect(english, code).not.toBe(fallback.en);
      expect(romanian, code).not.toBe(fallback.ro);
      expect(romanian, code).not.toBe(english);
      // the code itself is never what the user reads
      if (code.includes("_")) expect(english, code).not.toContain(code);
      expect(en.errorText(error).detail, code).toBeUndefined();
    }
  });

  it("uses Romanian letters with a comma below, never the cedilla look-alikes", () => {
    for (const [status, code] of codes) {
      expect(ro.error(new RowportError(status, code, code))).not.toMatch(/[\u015e\u015f\u0162\u0163]/);
    }
  });

  it("puts the server's own words under the sentence where they add something", () => {
    const refused = new RowportError(409, "wrong_state", "146 rows still have issues");
    expect(ro.errorText(refused)).toEqual({
      message: "Importul nu a putut face asta în starea în care se află.",
      detail: "146 rows still have issues.",
    });
    const host = new RowportError(502, "commit_failed", "the callback raised ValueError: duplicate key");
    expect(en.errorText(host)).toEqual({
      message: "The application could not save the rows, so nothing was imported. Try again.",
      detail: "The callback raised ValueError: duplicate key.",
    });
    expect(ro.error(host)).toMatch(/^Aplicația nu a putut salva rândurile.*duplicate key\.$/);
    expect(en.errorText(new RowportError(422, "invalid_request", "mapping: Field required"))).toEqual({
      message: "The server did not accept the request.",
      detail: "Mapping: Field required.",
    });
  });

  it("gives the lead sentence and, under it, the server's whole reason for a file that cannot be read", () => {
    const refused = new RowportError(422, "unreadable_file", ".ods workbooks are not accepted here; save the file as .xlsx or .csv");
    expect(en.errorText(refused)).toEqual({
      message: "The file could not be read.",
      detail: ".ods workbooks are not accepted here; save the file as .xlsx or .csv.",
    });
    expect(ro.errorText(refused).message).toBe("Fișierul nu a putut fi citit.");
    // what follows a colon is part of the reason and is kept
    expect(readableReason("the file could not be read: line 12 has a quote that is never closed")).toBe(
      "The file could not be read: line 12 has a quote that is never closed.",
    );
    expect(readableReason("the file has 1,200 columns; the limit is 500")).toBe("The file has 1,200 columns; the limit is 500.");
    // an older server's trace on further lines is still left out
    const traced = new RowportError(422, "unreadable_file", "the file is not a workbook\nContext:\n    0: C:\\data\\source.xlsx");
    expect(en.errorText(traced).detail).toBe("The file is not a workbook.");
  });

  it("says how large a file may be, with the number in the locale's notation", () => {
    const tooLarge = new RowportError(413, "file_too_large", "The file is larger than the 50 MB this server accepts.");
    expect(en.error(tooLarge)).toBe("The file is too large (limit 50 MB).");
    expect(ro.error(tooLarge)).toBe("Fișierul este prea mare (limita este de 50 MB).");
    expect(ro.error(new RowportError(413, "file_too_large", "The file is larger than the 2.5 MB this server accepts."))).toContain("2,5 MB");
    expect(en.error(new RowportError(413, "file_too_large", "too big"))).toBe("The file is larger than this server accepts.");
    expect(megabytes(50 * 1024 * 1024)).toBe(50);
    expect(megabytes(1_500_000)).toBe(1.4);
    expect(megabytes(10 * 1024)).toBe(0.0098); // never "limit 0 MB"
  });

  it("keeps an unknown code's message as detail and never shows the text of a programming error", () => {
    expect(ro.errorText(new RowportError(418, "teapot", "short and stout"))).toEqual({
      message: "Ceva nu a mers bine.",
      detail: "Short and stout.",
    });
    expect(en.error(new TypeError("Cannot read properties of undefined (reading 'rows')"))).toBe("Something went wrong.");
    expect(en.error("anything")).toBe("Something went wrong.");
    expect(en.error(new RowportError(500, "http_error", "x"))).toBe("The server answered with an error (HTTP 500).");
  });

  it("makes one tidy sentence of a server message", () => {
    expect(sentence("the session is busy; try again")).toBe("The session is busy; try again.");
    expect(sentence("Already a sentence.\nsecond line")).toBe("Already a sentence.");
    expect(sentence("   ")).toBe("");
    expect(sentence("x".repeat(500))).toHaveLength(301);
    expect(sentence("x".repeat(500)).endsWith("…")).toBe(true);
  });
});

describe("Romanian wording", () => {
  it("agrees verbs with one row and with several", () => {
    expect(ro.plural("review.importValid", 1, { rows: ro.count("validRows", 1) })).toBe("Se va importa 1 rând valid.");
    expect(ro.plural("review.importValid", 17, { rows: ro.count("validRows", 17) })).toBe("Se vor importa 17 rânduri valide.");
    expect(ro.plural("review.importValid", 20, { rows: ro.count("validRows", 20) })).toBe("Se vor importa 20 de rânduri valide.");
    expect(ro.plural("review.importSkipped", 1, { rows: ro.count("rows", 1) })).toMatch(/^1 rând are încă probleme și va fi lăsat deoparte/);
    expect(ro.plural("review.importSkipped", 3, { rows: ro.count("rows", 3) })).toMatch(/^3 rânduri au încă probleme și vor fi lăsate deoparte/);
    expect(en.plural("review.importSkipped", 1, { rows: en.count("rows", 1) })).toMatch(/^1 row still has issues/);
    expect(en.plural("review.importSkipped", 2, { rows: en.count("rows", 2) })).toMatch(/^2 rows still have issues/);
  });

  it("counts the other nouns too, with 'de' from twenty on", () => {
    expect(ro.count("values", 130)).toBe("130 de valori");
    expect(ro.count("columns", 1)).toBe("1 coloană");
    expect(ro.count("columns", 450)).toBe("450 de coloane");
    expect(ro.count("cells", 3)).toBe("3 celule");
    expect(ro.count("rowsImported", 21)).toBe("21 de rânduri importate");
    expect(ro.count("rowsSkipped", 1)).toBe("1 rând omis");
    expect(ro("review.moreValues", { shown: ro.n(25), total: ro.count("values", 1300) })).toBe(
      "Sunt afișate cele mai frecvente 25 din 1.300 de valori.",
    );
  });

  it("formats numbers per locale", () => {
    expect(en.n(1234567.5)).toBe("1,234,567.5");
    expect(ro.n(1234567.5)).toBe("1.234.567,5");
    expect(ro.n(1200)).toBe("1.200");
  });
});
