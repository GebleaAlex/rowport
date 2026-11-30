/**
 * When the browser's token runs out. The server says when (`expires_at` in the session state, for
 * a browser token); this turns that and the clock into what, if anything, to tell the user.
 */

/** A notice appears when less than this is left. */
export const WARN_BEFORE_SECONDS = 5 * 60;
/** How often the clock is looked at. Slow on purpose: this is a notice, not a countdown. */
export const CHECK_EVERY_MS = 30_000;

export type Expiry =
  /** Nothing to say: no expiry known, or it is far off. */
  | { state: "none" }
  /** Under five minutes left. `minutes` is rounded, at least 1; 0 means less than a minute. */
  | { state: "soon"; minutes: number }
  /** The time has passed by this computer's clock. The server has the last word. */
  | { state: "expired" };

/**
 * @param expiresAt Unix seconds, as the server sends it. Anything else means "not known".
 * @param nowMs The time now, in milliseconds (`Date.now()`).
 */
export function expiryState(expiresAt: number | null | undefined, nowMs: number): Expiry {
  if (typeof expiresAt !== "number" || !Number.isFinite(expiresAt) || expiresAt <= 0) return { state: "none" };
  const left = expiresAt - nowMs / 1000;
  if (left <= 0) return { state: "expired" };
  if (left >= WARN_BEFORE_SECONDS) return { state: "none" };
  return { state: "soon", minutes: left < 60 ? 0 : Math.max(1, Math.round(left / 60)) };
}
