import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { createClient } from "./client";
import { ExpiryNotice } from "./components/common";
import { CHECK_EVERY_MS, expiryState, WARN_BEFORE_SECONDS, type Expiry } from "./expiry";
import { createT } from "./i18n";

const EXPIRES = 1_800_000_000; // Unix seconds
const before = (seconds: number) => (EXPIRES - seconds) * 1000;

describe("when the session's token runs out", () => {
  it("says nothing while more than five minutes are left, or when no expiry is known", () => {
    expect(expiryState(EXPIRES, before(3600))).toEqual({ state: "none" });
    expect(expiryState(EXPIRES, before(WARN_BEFORE_SECONDS))).toEqual({ state: "none" });
    // an API key or demo mode: the server sends no expires_at
    expect(expiryState(undefined, before(10))).toEqual({ state: "none" });
    expect(expiryState(null, before(10))).toEqual({ state: "none" });
    expect(expiryState(Number.NaN, before(10))).toEqual({ state: "none" });
    expect(expiryState(0, 1)).toEqual({ state: "none" });
  });

  it("gives the minutes left, rounded, once under five", () => {
    expect(expiryState(EXPIRES, before(299))).toEqual({ state: "soon", minutes: 5 });
    expect(expiryState(EXPIRES, before(200))).toEqual({ state: "soon", minutes: 3 });
    expect(expiryState(EXPIRES, before(89))).toEqual({ state: "soon", minutes: 1 });
    expect(expiryState(EXPIRES, before(60))).toEqual({ state: "soon", minutes: 1 });
    // under a minute is said in words, not as "0 minutes"
    expect(expiryState(EXPIRES, before(59))).toEqual({ state: "soon", minutes: 0 });
    expect(expiryState(EXPIRES, before(1))).toEqual({ state: "soon", minutes: 0 });
  });

  it("is over at the second it names, and after", () => {
    expect(expiryState(EXPIRES, before(0))).toEqual({ state: "expired" });
    expect(expiryState(EXPIRES, before(-86_400))).toEqual({ state: "expired" });
  });

  it("is looked at on a slow interval, not every second", () => {
    expect(CHECK_EVERY_MS).toBeGreaterThanOrEqual(15_000);
    expect(CHECK_EVERY_MS).toBeLessThan(60_000); // often enough for "under a minute" to be seen
  });
});

describe("the expiry notice", () => {
  const render = (expiry: Expiry, locale: "en" | "ro") => renderToStaticMarkup(createElement(ExpiryNotice, { expiry, t: createT(locale) }));

  it("is one calm line in English and Romanian, with the right plural", () => {
    expect(render({ state: "soon", minutes: 4 }, "en")).toBe(
      '<p class="rp-expiry" role="status">This import session ends in about 4 minutes. Finish the import before then, or it will have to be started again.</p>',
    );
    expect(render({ state: "soon", minutes: 1 }, "en")).toContain("in about 1 minute.");
    expect(render({ state: "soon", minutes: 0 }, "en")).toContain("ends in less than a minute. Finish the import now");
    expect(render({ state: "soon", minutes: 4 }, "ro")).toContain("Sesiunea de import se încheie în aproximativ 4 minute. Finalizează importul până atunci, altfel va trebui reluat.");
    expect(render({ state: "soon", minutes: 1 }, "ro")).toContain("în aproximativ 1 minut.");
    expect(render({ state: "soon", minutes: 0 }, "ro")).toContain("se încheie în mai puțin de un minut. Finalizează importul acum");
  });

  it("says plainly that the session expired and nothing more can be saved", () => {
    expect(render({ state: "expired" }, "en")).toBe(
      '<p class="rp-expiry rp-expiry-over" role="alert">This import session has expired. Nothing more can be saved; start the import again.</p>',
    );
    expect(render({ state: "expired" }, "ro")).toContain("Sesiunea de import a expirat. Nu se mai poate salva nimic; pornește importul din nou.");
  });

  it("is an empty live region while there is nothing to say, so the line is announced when it comes", () => {
    expect(render({ state: "none" }, "en")).toBe('<p class="rp-expiry" role="status"></p>');
  });

  it("counts minutes in Romanian", () => {
    const ro = createT("ro");
    expect([1, 2, 5].map((n) => ro.count("minutes", n))).toEqual(["1 minut", "2 minute", "5 minute"]);
  });
});

describe("the clock is looked at before each request", () => {
  it("through a hook the client calls for every attempt it sends", async () => {
    let seen = 0;
    const answers = [
      new Response(JSON.stringify({ error: { code: "busy", message: "busy" } }), { status: 503, headers: { "Retry-After": "1" } }),
      new Response(JSON.stringify({ id: "s", expires_at: EXPIRES }), { status: 200 }),
      new Response(JSON.stringify({ version: 2, counts: {}, edited: true }), { status: 200 }),
    ];
    const order: string[] = [];
    const client = createClient("http://x", "s", "t", {
      fetch: (async () => {
        order.push("sent");
        return answers.shift() as Response;
      }) as unknown as typeof fetch,
      sleep: async () => undefined,
      onRequest: () => {
        seen += 1;
        order.push("looked");
      },
    });
    const state = await client.getSession();
    expect(state.expires_at).toBe(EXPIRES);
    expect(seen).toBe(2); // the busy attempt and the one that went through
    await client.editCells([{ row: 1, field: "email", value: "a@b.co" }], 1);
    expect(seen).toBe(3);
    expect(order).toEqual(["looked", "sent", "looked", "sent", "looked", "sent"]);
  });
});
