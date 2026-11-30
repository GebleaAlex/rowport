import { describe, expect, it, vi } from "vitest";
import { busyDelay, createClient, errorFromResponse, isAbort, parseRetryAfter, RowportError, safeFilename } from "./client";

type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };

/** A fetch that answers from a queue and records what it was asked. */
function fakeFetch(answers: (Response | Error | ((call: Call) => Response))[]) {
  const calls: Call[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = init?.body;
    const call: Call = {
      url: String(input),
      method: init?.method ?? "GET",
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: typeof raw === "string" ? JSON.parse(raw) : raw,
    };
    calls.push(call);
    const answer = answers.shift();
    if (!answer) throw new Error(`unexpected request ${call.method} ${call.url}`);
    if (answer instanceof Error) throw answer;
    return typeof answer === "function" ? answer(call) : answer;
  });
  return { fetcher: fetcher as unknown as typeof fetch, calls };
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

const problem = (status: number, code: string, message: string) => json({ error: { code, message } }, status);

describe("requests", () => {
  it("sends the token and the locale, and encodes the session id", async () => {
    const { fetcher, calls } = fakeFetch([json({ id: "a/b", status: "empty" })]);
    const client = createClient("https://api.example.com/", "a/b", "tok", { fetch: fetcher, locale: "ro" });
    const state = await client.getSession();
    expect(state.status).toBe("empty");
    expect(calls[0]?.url).toBe("https://api.example.com/v1/sessions/a%2Fb?locale=ro");
    expect(calls[0]?.headers.Authorization).toBe("Bearer tok");
  });

  it("leaves the Authorization header out when there is no token (demo servers)", async () => {
    const { fetcher, calls } = fakeFetch([json({})]);
    await createClient("", "s", "", { fetch: fetcher }).getSession();
    expect(calls[0]?.url).toBe("/v1/sessions/s");
    expect(calls[0]?.headers).not.toHaveProperty("Authorization");
  });

  it("builds the rows query without empty filters", async () => {
    const { fetcher, calls } = fakeFetch([json({ total: 0, rows: [] })]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher, locale: "en" });
    await client.getRows({ offset: 400, limit: 200, only: "invalid", field: "email", code: null, search: "" });
    const url = new URL(calls[0]?.url ?? "");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      offset: "400",
      limit: "200",
      only: "invalid",
      field: "email",
      locale: "en",
    });
  });

  it("sends the mapping, a replacement and a deletion in the shapes the server expects", async () => {
    const { fetcher, calls } = fakeFetch([json({}), json({ changed: 3 }), json({ removed: 2 }), json({ status: "committed" })]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    await client.setMapping({ name: 0, email: null });
    await client.replace("country", "Rumania", "RO");
    await client.deleteRows({ invalid: true });
    await client.commit(true);
    expect(calls.map((c) => `${c.method} ${new URL(c.url).pathname}`)).toEqual([
      "PUT /v1/sessions/s/mapping",
      "POST /v1/sessions/s/replace",
      "POST /v1/sessions/s/delete-rows",
      "POST /v1/sessions/s/commit",
    ]);
    expect(calls[0]?.body).toEqual({ mapping: { name: 0, email: null } });
    expect(calls[1]?.body).toEqual({ field: "country", old: "Rumania", new: "RO" });
    expect(calls[2]?.body).toEqual({ rows: [], invalid: true });
    expect(calls[3]?.body).toEqual({ allow_invalid: true });
    // the version on screen goes with a commit, so the server can refuse if the rows changed since
    const second = fakeFetch([json({ status: "committed" })]);
    await createClient("http://x", "s", "t", { fetch: second.fetcher }).commit(false, 12);
    expect(second.calls[0]?.body).toEqual({ allow_invalid: false, version: 12 });
    expect(calls[0]?.headers["Content-Type"]).toBe("application/json");
  });

  it("uploads the file as multipart under the name 'file'", async () => {
    const { fetcher, calls } = fakeFetch([json({ status: "mapping" })]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    const state = await client.uploadFile(new Blob(["a,b\n1,2\n"]), "people.csv");
    expect(state.status).toBe("mapping");
    const form = calls[0]?.body as FormData;
    expect(calls[0]?.method).toBe("PUT");
    expect((form.get("file") as File).name).toBe("people.csv");
    expect(calls[0]?.headers).not.toHaveProperty("Content-Type"); // the browser adds the boundary
  });

  it("returns the rejected rows as a blob with the server's file name", async () => {
    const { fetcher, calls } = fakeFetch([
      new Response("x", { status: 200, headers: { "Content-Disposition": 'attachment; filename="rejected-rows.xlsx"' } }),
    ]);
    const download = await createClient("http://x", "s", "t", { fetch: fetcher, locale: "ro" }).downloadRejected();
    expect(download.filename).toBe("rejected-rows.xlsx");
    expect(await download.blob.text()).toBe("x");
    expect(calls[0]?.url).toBe("http://x/v1/sessions/s/rejected?format=xlsx&locale=ro");
    expect(calls[0]?.headers.Authorization).toBe("Bearer t");
  });
});

describe("the version the page shows", () => {
  it("goes with a new file, a source choice and a mapping, so a stale page is refused", async () => {
    const { fetcher, calls } = fakeFetch([json({}), json({}), json({})]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher, locale: "ro" });
    await client.uploadFile(new Blob(["a,b\n"]), "a.csv", { version: 4 });
    await client.setSource({ header_row: 2, delimiter: ";", encoding: "cp1250" }, 5);
    await client.setMapping({ name: 0 }, 6);
    expect(calls[0]?.url).toBe("http://x/v1/sessions/s/file?locale=ro&version=4");
    expect(calls[1]?.body).toEqual({ header_row: 2, delimiter: ";", encoding: "cp1250", version: 5 });
    expect(calls[2]?.body).toEqual({ mapping: { name: 0 }, version: 6 });
  });

  it("asks for automatic header detection by leaving header_row out", async () => {
    const { fetcher, calls } = fakeFetch([json({}), json({}), json({})]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    await client.setSource({ sheet: "Sheet2", header_row: "auto" }, 3);
    await client.setSource({ sheet: null, header_row: null });
    await client.setSource({ encoding: "cp1250" });
    expect(calls[0]?.body).toEqual({ sheet: "Sheet2", version: 3 });
    expect(calls[1]?.body).toEqual({ sheet: null, header_row: null }); // null is "no header row", and is sent
    expect(calls[2]?.body).toEqual({ encoding: "cp1250" });
  });

  it("is left out when the caller has none", async () => {
    const { fetcher, calls } = fakeFetch([json({}), json({}), json({})]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    await client.uploadFile(new Blob(["a,b\n"]), "a.csv");
    await client.setSource({ header_row: null });
    await client.setMapping({ name: 0 });
    expect(calls[0]?.url).toBe("http://x/v1/sessions/s/file");
    expect(calls[1]?.body).toEqual({ header_row: null });
    expect(calls[2]?.body).toEqual({ mapping: { name: 0 } });
  });

  it("is not papered over for these: a conflict comes back to the caller, once", async () => {
    const { fetcher, calls } = fakeFetch([problem(409, "version_conflict", "the session is at version 9, not 6")]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .setMapping({ name: 0 }, 6)
      .catch((e: unknown) => e);
    expect(failure).toMatchObject({ status: 409, code: "version_conflict" });
    expect(calls).toHaveLength(1);
  });
});

describe("what a change answers", () => {
  it("includes whether the session now holds corrections, as the server sent it", async () => {
    const counts = { rows: 5, invalid_rows: 1, issues: 1 };
    const { fetcher } = fakeFetch([
      json({ version: 3, counts, edited: true }),
      json({ changed: 0, version: 4, counts, edited: false }),
      json({ removed: 1, version: 5, counts, edited: true }),
      json({ version: 6, counts }),
    ]);
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    expect((await client.editCells([{ row: 1, field: "email", value: "a@b.co" }], 2)).edited).toBe(true);
    expect((await client.replace("country", "Atlantis", "RO")).edited).toBe(false);
    expect((await client.deleteRows({ invalid: true })).edited).toBe(true);
    expect((await client.editCells([{ row: 1, field: "email", value: null }])).edited).toBeUndefined(); // an older server
  });
});

describe("replacing several values at once", () => {
  it("is one request with every pair", async () => {
    const { fetcher, calls } = fakeFetch([json({ changed: 64, version: 9, counts: {} })]);
    const result = await createClient("http://x", "s", "t", { fetch: fetcher }).replaceMany("country", [
      { old: "Romania", new: "RO" },
      { old: null, new: "DE" },
    ]);
    expect(result.changed).toBe(64);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.method).toBe("POST");
    expect(calls[0]?.body).toEqual({
      field: "country",
      replacements: [
        { old: "Romania", new: "RO" },
        { old: null, new: "DE" },
      ],
    });
  });
});

describe("errors", () => {
  it("keeps the server's code and message", async () => {
    const { fetcher } = fakeFetch([problem(413, "file_too_large", "The file is larger than the 50 MB this server accepts.")]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .uploadFile(new Blob(["x"]), "x.csv")
      .catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(RowportError);
    expect(failure).toMatchObject({ status: 413, code: "file_too_large", transient: false });
    expect((failure as RowportError).message).toContain("50 MB");
  });

  it("reads FastAPI validation errors", () => {
    const error = errorFromResponse(422, JSON.stringify({ detail: [{ loc: ["body", "mapping"], msg: "Field required" }] }));
    expect(error).toMatchObject({ status: 422, code: "invalid_request", message: "mapping: Field required" });
    expect(errorFromResponse(400, JSON.stringify({ detail: "Nope" })).message).toBe("Nope");
  });

  it("copes with answers that are not JSON", () => {
    const error = errorFromResponse(502, "<html>Bad gateway</html>");
    expect(error).toMatchObject({ status: 502, code: "http_error", transient: true });
    expect(error.message).toContain("502");
  });

  it("turns a failed connection into a 'network' error", async () => {
    const { fetcher } = fakeFetch([new TypeError("Failed to fetch")]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .getIssues()
      .catch((e: unknown) => e);
    expect(failure).toMatchObject({ status: 0, code: "network", transient: true });
  });

  it("lets a cancelled request through as an abort, not as an error to show", async () => {
    const { fetcher } = fakeFetch([new DOMException("Aborted", "AbortError")]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .getRows()
      .catch((e: unknown) => e);
    expect(isAbort(failure)).toBe(true);
    expect(failure).not.toBeInstanceOf(RowportError);
  });
});

describe("version conflicts", () => {
  const edits = [{ row: 1, field: "email", value: "bob@example.com" }];

  it("reads the current version and sends the edit again", async () => {
    const { fetcher, calls } = fakeFetch([
      problem(409, "version_conflict", "the session is at version 7, not 5"),
      json({ id: "s", version: 7 }),
      json({ version: 8, counts: { rows: 5, invalid_rows: 3, issues: 9 } }),
    ]);
    const result = await createClient("http://x", "s", "t", { fetch: fetcher }).editCells(edits, 5);
    expect(result.version).toBe(8);
    expect(calls.map((c) => c.method)).toEqual(["PATCH", "GET", "PATCH"]);
    expect(calls[0]?.body).toEqual({ edits, version: 5 });
    expect(calls[2]?.body).toEqual({ edits, version: 7 });
  });

  it("gives up after the configured number of retries", async () => {
    const conflict = () => problem(409, "version_conflict", "stale");
    const { fetcher, calls } = fakeFetch([conflict(), json({ version: 2 }), conflict(), json({ version: 3 }), conflict()]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher, conflictRetries: 2 })
      .editCells(edits, 1)
      .catch((e: unknown) => e);
    expect(failure).toMatchObject({ status: 409, code: "version_conflict" });
    expect(calls).toHaveLength(5);
  });

  it("does not retry other 409s, such as a session in the wrong state", async () => {
    const { fetcher, calls } = fakeFetch([problem(409, "wrong_state", "the session is 'committed'")]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .editCells(edits, 1)
      .catch((e: unknown) => e);
    expect(failure).toMatchObject({ code: "wrong_state" });
    expect(calls).toHaveLength(1);
  });

  it("omits the version when the caller has none", async () => {
    const { fetcher, calls } = fakeFetch([json({ version: 2, counts: {} })]);
    await createClient("http://x", "s", "t", { fetch: fetcher }).editCells(edits);
    expect(calls[0]?.body).toEqual({ edits });
  });
});

describe("a busy server (503 with Retry-After)", () => {
  const busy = (retryAfter?: string) =>
    json({ error: { code: "busy", message: "the session is busy with another change" } }, 503, retryAfter ? { "Retry-After": retryAfter } : {});
  const counts = { rows: 5, invalid_rows: 0, issues: 0 };

  /** A client whose waits are recorded instead of slept. */
  function patient(answers: Parameters<typeof fakeFetch>[0], extra: Parameters<typeof createClient>[3] = {}) {
    const { fetcher, calls } = fakeFetch(answers);
    const waits: number[] = [];
    const reported: number[] = [];
    const client = createClient("http://x", "s", "t", {
      fetch: fetcher,
      sleep: async (ms) => void waits.push(ms),
      onBusy: (waiting) => void reported.push(waiting),
      ...extra,
    });
    return { client, calls, waits, reported };
  }

  it("waits as long as the server asked and sends the request again", async () => {
    const { client, calls, waits, reported } = patient([busy("2"), busy("0.5"), json({ changed: 3, version: 9, counts })]);
    const result = await client.replace("country", "Rumania", "RO");
    expect(result.changed).toBe(3);
    expect(calls).toHaveLength(3);
    expect(calls.every((c) => c.method === "POST" && c.url.endsWith("/replace"))).toBe(true);
    expect(waits).toEqual([2000, 500]);
    // one request waiting from its first busy answer until it settles: a steady "working" state, no flicker
    expect(reported).toEqual([1, 0]);
  });

  it("gives up after three more attempts, with an error the user can retry", async () => {
    const { client, calls, waits, reported } = patient([busy("1"), busy("1"), busy("1"), busy("1")]);
    const failure = await client.getIssues().catch((e: unknown) => e);
    expect(failure).toMatchObject({ status: 503, code: "busy", transient: true, retryAfter: 1 });
    expect(calls).toHaveLength(4);
    expect(waits).toHaveLength(3);
    expect(reported).toEqual([1, 0]);
  });

  it("backs off by itself when it cannot read Retry-After (not exposed across origins)", async () => {
    const { client, waits } = patient([busy(), busy(), busy(), json({ issues: [], notes: [], counts, version: 1 })]);
    await client.getIssues();
    expect(waits).toEqual([1000, 2000, 4000]);
  });

  it("does not sit through a long wait: the error is shown instead", async () => {
    const { client, calls, waits, reported } = patient([busy("3600")]);
    const failure = await client.commit().catch((e: unknown) => e);
    expect(failure).toMatchObject({ code: "busy", retryAfter: 3600 });
    expect(calls).toHaveLength(1);
    expect(waits).toEqual([]);
    expect(reported).toEqual([]);
  });

  it("treats a 503 from a proxy the same when it carries Retry-After, and leaves other errors alone", async () => {
    const proxy = new Response("<html>Service Unavailable</html>", { status: 503, headers: { "Retry-After": "1" } });
    const first = patient([proxy, json({ id: "s" })]);
    await first.client.getSession();
    expect(first.waits).toEqual([1000]);

    const second = patient([new Response("<html>Bad gateway</html>", { status: 502 })]);
    const failure = await second.client.getSession().catch((e: unknown) => e);
    expect(failure).toMatchObject({ status: 502, code: "http_error" });
    expect(second.calls).toHaveLength(1);

    const third = patient([problem(502, "commit_failed", "the callback raised ValueError")]);
    expect(await third.client.commit(true, 4).catch((e: unknown) => e)).toMatchObject({ status: 502, code: "commit_failed" });
    expect(third.calls).toHaveLength(1); // the host failed, not us: never repeated without the user asking
  });

  it("stops waiting when the request is cancelled", async () => {
    const { fetcher, calls } = fakeFetch([busy("30")]);
    const controller = new AbortController();
    const client = createClient("http://x", "s", "t", { fetch: fetcher });
    const pending = client.getRows({}, controller.signal).catch((e: unknown) => e);
    await new Promise((resolve) => setTimeout(resolve, 5));
    controller.abort();
    expect(isAbort(await pending)).toBe(true);
    expect(calls).toHaveLength(1);
  });

  it("can be told how often to try, down to never", async () => {
    const { client, calls } = patient([busy("1")], { busyRetries: 0 });
    expect(await client.getSession().catch((e: unknown) => e)).toMatchObject({ code: "busy" });
    expect(calls).toHaveLength(1);
  });

  it("reads Retry-After as seconds or as a date", () => {
    expect(parseRetryAfter("3")).toBe(3);
    expect(parseRetryAfter(" 0.25 ")).toBe(0.25);
    expect(parseRetryAfter(null)).toBeUndefined();
    expect(parseRetryAfter("soon")).toBeUndefined();
    const now = Date.parse("2026-01-01T00:00:00Z");
    expect(parseRetryAfter("Thu, 01 Jan 2026 00:00:10 GMT", now)).toBe(10);
    expect(parseRetryAfter("Wed, 31 Dec 2025 23:59:00 GMT", now)).toBe(0);
    expect(busyDelay(new RowportError(503, "busy", "x", 0), 0)).toBe(100); // never a tight loop
    expect(busyDelay(new RowportError(409, "wrong_state", "x"), 0)).toBeNull();
    expect(busyDelay(new RowportError(503, "http_error", "x"), 0)).toBeNull();
  });
});

describe("answers that are not what they should be", () => {
  it("turns a 200 that is not JSON into an error with a code, not a SyntaxError", async () => {
    const { fetcher } = fakeFetch([new Response("<html>Sign in</html>", { status: 200 })]);
    const failure = await createClient("http://x", "s", "t", { fetch: fetcher })
      .getSession()
      .catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(RowportError);
    expect(failure).toMatchObject({ status: 200, code: "bad_response" });
  });

  it("names a proxy's 413 so it can be explained", () => {
    expect(errorFromResponse(413, "<html>Request Entity Too Large</html>")).toMatchObject({ code: "payload_too_large" });
    expect(errorFromResponse(413, JSON.stringify({ error: { code: "payload_too_large", message: "too much" } }))).toMatchObject({
      code: "payload_too_large",
      message: "too much",
    });
  });

  it("knows which errors end the session", () => {
    expect(new RowportError(401, "unauthorized", "x").sessionLost).toBe(true);
    expect(new RowportError(403, "forbidden", "x").sessionLost).toBe(true);
    expect(new RowportError(404, "not_found", "x").sessionLost).toBe(true);
    expect(new RowportError(409, "wrong_state", "x").sessionLost).toBe(false);
    // a 404 that is not ours (wrong address, a proxy) says nothing about the session
    expect(errorFromResponse(404, "<html>Not Found</html>").sessionLost).toBe(false);
  });

  it("never puts the token in a URL or in an error", async () => {
    const { fetcher, calls } = fakeFetch([problem(401, "unauthorized", "The API key or session token is not valid, or the token has expired.")]);
    const failure = (await createClient("http://x", "s", "rp1.secret-token", { fetch: fetcher, locale: "ro" })
      .getRows({ search: "ana" })
      .catch((e: unknown) => e)) as RowportError;
    expect(calls[0]?.url).not.toContain("secret-token");
    expect(JSON.stringify({ ...failure, message: failure.message })).not.toContain("secret-token");
  });

  it("saves a download under a plain file name whatever the server sends", async () => {
    expect(safeFilename("../../etc/passwd", "x")).toBe("_.._etc_passwd");
    expect(safeFilename("rejected‮xslx.exe", "x")).toBe("rejectedxslx.exe");
    expect(safeFilename("...", "rejected-rows.xlsx")).toBe("rejected-rows.xlsx");
    expect(safeFilename("a".repeat(500), "x")).toHaveLength(120);
    const { fetcher } = fakeFetch([
      new Response("x", { status: 200, headers: { "Content-Disposition": "attachment; filename*=UTF-8''r%C3%A2nduri%2Frespinse.xlsx" } }),
    ]);
    const download = await createClient("http://x", "s", "t", { fetch: fetcher }).downloadRejected();
    expect(download.filename).toBe("rânduri_respinse.xlsx");
  });
});
