import type {
  CellEdit,
  IssuesResponse,
  Locale,
  Mapping,
  Mutation,
  ReplacePair,
  RowsPage,
  RowsQuery,
  SessionState,
  SourceChoice,
} from "./types";

/** Any failed request, with the server's error code when it sent one. */
export class RowportError extends Error {
  readonly status: number;
  readonly code: string;
  /** Seconds the server asked to wait before trying again (`Retry-After`), when it said so. */
  readonly retryAfter: number | undefined;

  constructor(status: number, code: string, message: string, retryAfter?: number) {
    super(message);
    this.name = "RowportError";
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }

  /** True when the same request may succeed if sent again unchanged. */
  get transient(): boolean {
    return this.status === 0 || this.status === 408 || this.status === 429 || this.status >= 500;
  }

  /** True when the session can no longer be used with this token: it expired, was deleted or is not ours. */
  get sessionLost(): boolean {
    return this.code === "unauthorized" || this.code === "forbidden" || this.code === "not_found";
  }
}

export function isAbort(error: unknown): boolean {
  return typeof error === "object" && error !== null && (error as { name?: unknown }).name === "AbortError";
}

function abortError(): DOMException {
  return new DOMException("The request was cancelled.", "AbortError");
}

export interface ClientOptions {
  /** Passed to every endpoint that localizes its messages. */
  locale?: Locale;
  /** Replace the global fetch (tests, custom transports). */
  fetch?: typeof fetch;
  /** How many times a stale `version` is refreshed and the request sent again. Default 2. */
  conflictRetries?: number;
  /** How many times a request the server was too busy for (HTTP 503 `busy`) is sent again. Default 3. */
  busyRetries?: number;
  /**
   * Called with the number of requests that are waiting to be sent again because the server was
   * busy; 0 when none is. Use it to show a quiet "working" state.
   */
  onBusy?: (waiting: number) => void;
  /** Called just before every request is sent (each attempt of one that is retried). */
  onRequest?: () => void;
  /** Replace the wait between two attempts (tests). */
  sleep?: (milliseconds: number, signal?: AbortSignal) => Promise<void>;
}

export interface UploadOptions {
  /** Called with a fraction between 0 and 1 while the file travels. */
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
  /** The session version the page shows; the server refuses (409) if the session moved on since. */
  version?: number;
}

export interface Download {
  blob: Blob;
  filename: string;
}

export interface RowportClient {
  readonly sessionId: string;
  getSession(signal?: AbortSignal): Promise<SessionState>;
  uploadFile(file: Blob, filename: string, options?: UploadOptions): Promise<SessionState>;
  /**
   * `version`, here and in `setMapping` and `uploadFile`: the session version the page shows. The
   * server answers 409 `version_conflict` if the session was changed since (another tab), rather
   * than apply a choice made on an out-of-date view. Not retried: read the session again.
   */
  setSource(choice: SourceChoice, version?: number): Promise<SessionState>;
  setMapping(mapping: Mapping, version?: number): Promise<SessionState>;
  getRows(query?: RowsQuery, signal?: AbortSignal): Promise<RowsPage>;
  getIssues(signal?: AbortSignal): Promise<IssuesResponse>;
  /** Sends `version`; on a version conflict reads the current one and tries again. */
  editCells(edits: CellEdit[], version?: number): Promise<Mutation>;
  replace(field: string, oldValue: string | null, newValue: string | null): Promise<Mutation & { changed: number }>;
  /** Several values of one field at once, validated once (up to 1000 pairs). */
  replaceMany(field: string, replacements: ReplacePair[]): Promise<Mutation & { changed: number }>;
  deleteRows(which: { rows?: number[]; invalid?: boolean }): Promise<Mutation & { removed: number }>;
  /**
   * With `version`, the server refuses (409 `version_conflict`) when the rows changed since that
   * version, so what gets imported is what was on screen. It is not retried: look again first.
   */
  commit(allowInvalid?: boolean, version?: number): Promise<SessionState>;
  downloadRejected(format?: "xlsx" | "csv"): Promise<Download>;
}

interface RequestOptions {
  query?: Record<string, string | number | null | undefined>;
  json?: unknown;
  signal?: AbortSignal;
}

/** `Retry-After` as seconds: the header holds either a number of seconds or an HTTP date. */
export function parseRetryAfter(value: string | null | undefined, now: number = Date.now()): number | undefined {
  const text = value?.trim();
  if (!text) return undefined;
  if (/^\d+(\.\d+)?$/.test(text)) return Number(text);
  const date = Date.parse(text);
  return Number.isNaN(date) ? undefined : Math.max(0, (date - now) / 1000);
}

/** Turns any non-2xx answer into a RowportError; `message` is the server's own (English) text. */
export function errorFromResponse(status: number, text: string, retryAfter?: number): RowportError {
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    body = undefined;
  }
  if (typeof body === "object" && body !== null) {
    const error = (body as { error?: unknown }).error;
    if (typeof error === "object" && error !== null) {
      const { code, message } = error as { code?: unknown; message?: unknown };
      if (typeof code === "string") {
        return new RowportError(status, code, typeof message === "string" && message ? message : code, retryAfter);
      }
    }
    // FastAPI's own validation errors: {"detail": [{"loc": [...], "msg": "..."}]} or {"detail": "..."}
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string") return new RowportError(status, "invalid_request", detail, retryAfter);
    if (Array.isArray(detail) && detail.length) {
      const first = detail[0] as { msg?: unknown; loc?: unknown };
      const where = Array.isArray(first.loc) ? first.loc.filter((p) => p !== "body").join(".") : "";
      const message = typeof first.msg === "string" ? first.msg : "The request was not valid.";
      return new RowportError(status, "invalid_request", where ? `${where}: ${message}` : message, retryAfter);
    }
  }
  // no body of ours: a proxy in front of the server answered. 413 is its upload limit.
  if (status === 413) return new RowportError(status, "payload_too_large", "The request is larger than the server accepts.");
  if (status === 503 && retryAfter !== undefined) {
    return new RowportError(status, "busy", "The server is busy; try again in a moment.", retryAfter);
  }
  return new RowportError(status, "http_error", `The server answered with an error (HTTP ${status}).`, retryAfter);
}

function networkError(): RowportError {
  return new RowportError(0, "network", "Could not reach the server. Check your connection and try again.");
}

function badResponse(status: number): RowportError {
  return new RowportError(status, "bad_response", "The server's answer could not be understood.");
}

/** The file name a download is saved under: no folders, no control or bidi-override characters. */
export function safeFilename(name: string, fallback: string): string {
  const clean = name
    .replace(/[\u0000-\u001f\u007f-\u009f‎‏‪-‮⁦-⁩]/g, "")
    .replace(/[\\/:*?"<>|]/g, "_")
    .replace(/^[.\s]+/, "")
    .trim()
    .slice(0, 120);
  return clean || fallback;
}

function filenameFrom(disposition: string | null, fallback: string): string {
  const match = disposition ? /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition) : null;
  if (!match?.[1]) return fallback;
  try {
    return safeFilename(decodeURIComponent(match[1]), fallback);
  } catch {
    return safeFilename(match[1], fallback);
  }
}

function defaultSleep(milliseconds: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(abortError());
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError());
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/** Longest wait the client honours by itself; a server asking for more gets a visible, retryable error. */
export const MAX_RETRY_AFTER_SECONDS = 60;

/**
 * How long to wait before attempt `tries + 1` of a request the server was too busy for, in
 * milliseconds, or null when it should not be sent again automatically. Without a `Retry-After`
 * (it is not readable across origins unless the server exposes it) the wait doubles: 1s, 2s, 4s.
 */
export function busyDelay(error: RowportError, tries: number): number | null {
  const busy = error.code === "busy" || (error.status === 503 && error.retryAfter !== undefined);
  if (!busy) return null;
  const seconds = error.retryAfter ?? Math.min(2 ** tries, 8);
  if (seconds > MAX_RETRY_AFTER_SECONDS) return null;
  return Math.max(0.1, seconds) * 1000;
}

export function createClient(
  apiUrl: string,
  sessionId: string,
  token: string,
  options: ClientOptions = {},
): RowportClient {
  const base = `${apiUrl.replace(/\/+$/, "")}/v1/sessions/${encodeURIComponent(sessionId)}`;
  const { locale, conflictRetries = 2, busyRetries = 3, onBusy, onRequest } = options;
  const doFetch: typeof fetch = options.fetch ?? ((input, init) => fetch(input, init));
  const sleep = options.sleep ?? defaultSleep;
  let waiting = 0;

  function url(path: string, query: RequestOptions["query"] = {}): string {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query)) {
      if (value !== null && value !== undefined && value !== "") params.set(key, String(value));
    }
    const text = params.toString();
    return base + path + (text ? `?${text}` : "");
  }

  function headers(extra: Record<string, string> = {}): Record<string, string> {
    return token ? { Authorization: `Bearer ${token}`, ...extra } : extra;
  }

  /**
   * Runs `attempt`; while the server answers "busy", waits as long as it asked and runs it again.
   * From the first busy answer until the request settles it counts as waiting (see `onBusy`).
   */
  async function whileBusy<T>(attempt: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    let counted = false;
    try {
      for (let tries = 0; ; tries++) {
        try {
          return await attempt();
        } catch (error) {
          const delay = error instanceof RowportError && tries < busyRetries ? busyDelay(error, tries) : null;
          if (delay === null) throw error;
          if (!counted) {
            counted = true;
            waiting += 1;
            onBusy?.(waiting);
          }
          await sleep(delay, signal);
        }
      }
    } finally {
      if (counted) {
        waiting -= 1;
        onBusy?.(waiting);
      }
    }
  }

  async function sendOnce(method: string, path: string, opts: RequestOptions & { body?: BodyInit }): Promise<Response> {
    let response: Response;
    onRequest?.();
    try {
      response = await doFetch(url(path, opts.query), {
        method,
        headers: headers(opts.json !== undefined ? { "Content-Type": "application/json" } : {}),
        body: opts.json !== undefined ? JSON.stringify(opts.json) : opts.body,
        signal: opts.signal,
      });
    } catch (error) {
      if (isAbort(error)) throw error;
      throw networkError();
    }
    if (!response.ok) {
      const text = await response.text().catch(() => "");
      throw errorFromResponse(response.status, text, parseRetryAfter(response.headers.get("Retry-After")));
    }
    return response;
  }

  function send(method: string, path: string, opts: RequestOptions & { body?: BodyInit } = {}): Promise<Response> {
    return whileBusy(() => sendOnce(method, path, opts), opts.signal);
  }

  async function request<T>(method: string, path: string, opts: RequestOptions & { body?: BodyInit } = {}): Promise<T> {
    const response = await send(method, path, opts);
    try {
      return (await response.json()) as T;
    } catch (error) {
      if (isAbort(error)) throw error;
      // a 200 that is not JSON: something between us and the server answered in its place
      throw badResponse(response.status);
    }
  }

  /** Runs `attempt` with a version; when the server says it is stale, reads the current one and retries. */
  async function withVersion<T>(version: number | undefined, attempt: (version: number | undefined) => Promise<T>): Promise<T> {
    let current = version;
    for (let tries = 0; ; tries++) {
      try {
        return await attempt(current);
      } catch (error) {
        const stale = error instanceof RowportError && error.code === "version_conflict";
        if (!stale || tries >= conflictRetries) throw error;
        current = (await request<SessionState>("GET", "")).version;
      }
    }
  }

  function uploadWithProgress(target: string, form: FormData, opts: UploadOptions): Promise<SessionState> {
    return new Promise((resolve, reject) => {
      const signal = opts.signal;
      if (signal?.aborted) return reject(abortError());
      const xhr = new XMLHttpRequest();
      onRequest?.();
      const onAbort = () => xhr.abort();
      const settle = <V>(finish: (value: V) => void, value: V) => {
        signal?.removeEventListener("abort", onAbort);
        finish(value);
      };
      xhr.open("PUT", target);
      for (const [name, value] of Object.entries(headers())) xhr.setRequestHeader(name, value);
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) opts.onProgress?.(event.loaded / event.total);
      };
      xhr.upload.onload = () => opts.onProgress?.(1);
      xhr.onerror = () => settle(reject, networkError());
      xhr.ontimeout = () => settle(reject, networkError());
      xhr.onabort = () => settle(reject, abortError());
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            settle(resolve, JSON.parse(xhr.responseText) as SessionState);
          } catch {
            settle(reject, badResponse(xhr.status));
          }
        } else {
          settle(reject, errorFromResponse(xhr.status, xhr.responseText, parseRetryAfter(xhr.getResponseHeader("Retry-After"))));
        }
      };
      signal?.addEventListener("abort", onAbort, { once: true });
      xhr.send(form);
    });
  }

  return {
    sessionId,

    getSession(signal) {
      return request("GET", "", { query: { locale }, signal });
    },

    uploadFile(file, filename, opts = {}) {
      if (opts.onProgress && typeof XMLHttpRequest !== "undefined") {
        return whileBusy(() => {
          // a FormData can be sent once per request: build it again for every attempt
          const form = new FormData();
          form.append("file", file, filename);
          return uploadWithProgress(url("/file", { locale, version: opts.version }), form, opts);
        }, opts.signal);
      }
      const form = new FormData();
      form.append("file", file, filename);
      return request("PUT", "/file", { query: { locale, version: opts.version }, body: form, signal: opts.signal });
    },

    setSource(choice, version) {
      // "auto" is what the server does when header_row is left out, so it is left out: some server
      // versions answer 500 to the word itself
      const { header_row, ...rest } = choice;
      const body = header_row === "auto" || header_row === undefined ? rest : { ...rest, header_row };
      return request("PUT", "/source", { query: { locale }, json: version === undefined ? body : { ...body, version } });
    },

    setMapping(mapping, version) {
      return request("PUT", "/mapping", { query: { locale }, json: version === undefined ? { mapping } : { mapping, version } });
    },

    getRows(query = {}, signal) {
      return request("GET", "/rows", { query: { ...query, locale }, signal });
    },

    getIssues(signal) {
      return request("GET", "/issues", { query: { locale }, signal });
    },

    editCells(edits, version) {
      return withVersion(version, (current) =>
        request("PATCH", "/cells", { json: current === undefined ? { edits } : { edits, version: current } }),
      );
    },

    replace(field, oldValue, newValue) {
      return request("POST", "/replace", { json: { field, old: oldValue, new: newValue } });
    },

    replaceMany(field, replacements) {
      return request("POST", "/replace", { json: { field, replacements } });
    },

    deleteRows(which) {
      return request("POST", "/delete-rows", { json: { rows: which.rows ?? [], invalid: which.invalid ?? false } });
    },

    commit(allowInvalid = false, version) {
      const json = version === undefined ? { allow_invalid: allowInvalid } : { allow_invalid: allowInvalid, version };
      return request("POST", "/commit", { query: { locale }, json });
    },

    async downloadRejected(format = "xlsx") {
      const response = await send("GET", "/rejected", { query: { format, locale } });
      const fallback = `rejected-rows.${format}`;
      try {
        return { blob: await response.blob(), filename: filenameFrom(response.headers.get("Content-Disposition"), fallback) };
      } catch (error) {
        if (isAbort(error)) throw error;
        throw networkError(); // the connection dropped while the file was coming down
      }
    },
  };
}
