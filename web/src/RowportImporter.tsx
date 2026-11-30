import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createClient, isAbort, RowportError } from "./client";
import { ErrorBanner, ErrorBoundary, ExpiryNotice, Spinner, Stepper } from "./components/common";
import { CHECK_EVERY_MS, expiryState, type Expiry } from "./expiry";
import { createT } from "./i18n";
import { stepAfterSync, stepForStatus, type Step } from "./mapping";
import { DoneStep } from "./steps/Done";
import { MatchStep } from "./steps/Match";
import { ReviewStep } from "./steps/Review";
import { UploadStep } from "./steps/Upload";
import type { Locale, SessionState, Theme } from "./types";

/** What `onComplete` and the `rowport:complete` event carry. */
export interface CompleteDetail {
  sessionId: string;
  /** Rows imported. */
  rows: number;
  /** Rows left out because they still had issues. */
  skipped: number;
  /** When the import was committed, in seconds since the epoch. */
  at: number;
}

/** What `onError` and the `rowport:error` event carry. */
export interface ErrorDetail {
  sessionId: string;
  /**
   * `unauthorized`, `forbidden` or `not_found` when the session can no longer be used (expired,
   * deleted, or the token is not for it), `render_error` when the widget itself failed.
   */
  code: string;
  /** HTTP status of the answer; 0 when there was none. */
  status: number;
  /** The server's own message, in English. The widget shows the user a localized one. */
  message: string;
}

export interface RowportImporterProps {
  /** Where the rowport server lives, e.g. "https://imports.example.com". */
  apiUrl: string;
  /** The session your backend created with POST /v1/sessions. */
  sessionId: string;
  /** The session token returned with it. Passing a fresh one mid-import does not restart the import. */
  token: string;
  locale?: Locale;
  /** "auto" (default) follows the operating system. */
  theme?: Theme;
  onComplete?: (detail: CompleteDetail) => void;
  /** When given, a Cancel button is shown; closing or navigating away is up to you. */
  onCancel?: () => void;
  /**
   * The import cannot go on: the session expired or is gone, or the widget hit an error of its
   * own. The widget shows a message either way; this is the moment to create a new session.
   */
  onError?: (detail: ErrorDetail) => void;
  className?: string;
}

export function RowportImporter(props: RowportImporterProps) {
  const { apiUrl, sessionId, token, onComplete, onCancel, onError } = props;
  const locale: Locale = props.locale === "ro" ? "ro" : "en";
  const theme: Theme = props.theme === "light" || props.theme === "dark" ? props.theme : "auto";
  const t = useMemo(() => createT(locale), [locale]);
  const [waiting, setWaiting] = useState(0);
  /** Looks at the clock again; set further down, called before every request. */
  const tickRef = useRef<() => void>(() => undefined);
  const client = useMemo(
    () => createClient(apiUrl, sessionId, token, { locale, onBusy: setWaiting, onRequest: () => tickRef.current() }),
    [apiUrl, sessionId, token, locale],
  );
  const clientRef = useRef(client);
  clientRef.current = client;

  const [session, setSession] = useState<SessionState | null>(null);
  const [step, setStep] = useState<Step | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  /** The session cannot be used any more (expired, deleted, not ours): nothing in the steps can work. */
  const [fatal, setFatal] = useState<RowportError | null>(null);
  /** The step the user was moved to because the import had moved on elsewhere. */
  const [resynced, setResynced] = useState<Step | null>(null);
  const [attempt, setAttempt] = useState(0);
  /** Counts the times the page was brought up to date; a step drawn before that starts afresh. */
  const [syncs, setSyncs] = useState(0);
  /** The time as last looked at: on a slow interval and before each request, never every second. */
  const [now, setNow] = useState(() => Date.now());
  const nowRef = useRef(now);
  nowRef.current = now;
  /** This computer's clock said "expired" and the server still took the token: the clock is not to be trusted. */
  const [clockOff, setClockOff] = useState(false);
  /** The clock says "expired" and the server could not be asked (offline): say so, it is most likely true. */
  const [expiredUnconfirmed, setExpiredUnconfirmed] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const sessionRef = useRef(session);
  sessionRef.current = session;
  const fatalRef = useRef(fatal);
  fatalRef.current = fatal;
  const stepRef = useRef(step);
  stepRef.current = step;
  const completed = useRef(false);
  const resyncing = useRef(false);
  const alive = useRef(true);
  const ready = Boolean(apiUrl && sessionId);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // a client that is replaced (new language or token) stops reporting; do not keep its last count
  useEffect(() => setWaiting(0), [client]);

  const lose = useCallback(
    (error: RowportError) => {
      if (fatalRef.current) return;
      fatalRef.current = error;
      setFatal(error);
      onErrorRef.current?.({ sessionId, code: error.code, status: error.status, message: error.message });
    },
    [sessionId],
  );

  /** A new state of the session from the server, and optionally the step to show for it. */
  const apply = useCallback((state: SessionState, next?: Step) => {
    setSession(state);
    if (next) setStep(next);
    if (state.committed && !completed.current) {
      completed.current = true;
      onCompleteRef.current?.({ sessionId: state.id, rows: state.committed.rows, skipped: state.committed.skipped, at: state.committed.at });
    }
  }, []);

  // pick the import up where the session is: this is also what makes a reload harmless
  useEffect(() => {
    setSession(null);
    setStep(null);
    setLoadError(null);
    setFatal(null);
    setResynced(null);
    setClockOff(false);
    setExpiredUnconfirmed(false);
    fatalRef.current = null;
    completed.current = false;
    if (!ready) return;
    const controller = new AbortController();
    clientRef.current.getSession(controller.signal).then(
      (state) => {
        // already imported before this page was opened: show it, but it is not news to the host
        completed.current = Boolean(state.committed);
        setSession(state);
        setStep(stepForStatus(state.status));
      },
      (error: unknown) => {
        if (isAbort(error)) return;
        if (error instanceof RowportError && error.sessionLost) lose(error);
        else setLoadError(error);
      },
    );
    return () => controller.abort();
  }, [apiUrl, sessionId, attempt, ready, lose]);

  // a fresh token for the same session: carry on where we are; only a failed start is tried again
  const firstToken = useRef(token);
  useEffect(() => {
    if (firstToken.current === token) return;
    firstToken.current = token;
    if (!sessionRef.current || fatalRef.current) {
      setAttempt((n) => n + 1);
      return;
    }
    // the new token has its own expiry: ask for it, and leave everything else on the page as it is
    setClockOff(false);
    setExpiredUnconfirmed(false);
    let stale = false;
    clientRef.current.getSession().then(
      (state) => {
        if (!stale) setSession((known) => (known && known.id === state.id ? { ...known, expires_at: state.expires_at } : known));
      },
      (error: unknown) => {
        if (!stale && error instanceof RowportError && error.sessionLost) lose(error);
      },
    );
    return () => {
      stale = true;
    };
  }, [token, lose]);

  // -- the token's expiry: a notice when under five minutes are left, and the truth once it has passed
  const expiresAt = session?.expires_at;
  const byClock: Expiry = clockOff || fatal ? { state: "none" } : expiryState(expiresAt, now);

  // look at the clock again only when it would change what is shown
  tickRef.current = () => {
    const at = sessionRef.current?.expires_at;
    if (typeof at !== "number") return;
    const shown = expiryState(at, nowRef.current);
    const fresh = expiryState(at, Date.now());
    const minutes = (expiry: Expiry) => (expiry.state === "soon" ? expiry.minutes : -1);
    if (shown.state !== fresh.state || minutes(shown) !== minutes(fresh)) setNow(Date.now());
  };
  useEffect(() => {
    if (typeof expiresAt !== "number") return;
    setNow(Date.now());
    const timer = setInterval(() => tickRef.current(), CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [expiresAt]);

  // Expired by this computer's clock. Clocks are wrong often enough that the server is asked
  // before the user is told: it refuses (the session is over), or it still answers (our clock is off).
  const pastByClock = byClock.state === "expired";
  useEffect(() => {
    if (!pastByClock) return;
    let stale = false;
    clientRef.current.getSession().then(
      (state) => {
        if (stale) return;
        setExpiredUnconfirmed(false);
        const renewed = typeof state.expires_at === "number" && state.expires_at * 1000 > Date.now();
        if (renewed) setSession((known) => (known && known.id === state.id ? { ...known, expires_at: state.expires_at } : known));
        else setClockOff(true);
      },
      (error: unknown) => {
        if (stale) return;
        if (error instanceof RowportError && error.sessionLost) lose(error);
        else setExpiredUnconfirmed(true);
      },
    );
    return () => {
      stale = true;
    };
  }, [pastByClock, expiresAt, lose]);

  // until the server has answered, "expired" is shown as the last thing we were sure of
  const expiry: Expiry = byClock.state === "expired" && !expiredUnconfirmed ? { state: "soon", minutes: 0 } : byClock;
  /** The session is over, and by the clock that is because its time ran out: say that, not "may have". */
  const ranOut = fatal?.code === "unauthorized" && !clockOff && expiryState(expiresAt, now).state === "expired";

  /**
   * Read the session again and show the step it is at, with a notice. `always`: the page is
   * known to be out of date (the server refused a change made on an old version), so everything
   * is drawn again from the fresh state. Otherwise only if the import moved to another step
   * (another tab, a request whose answer got lost); the step's own error stays if it did not.
   */
  const resync = useCallback(
    (always: boolean) => {
      if (resyncing.current) return;
      resyncing.current = true;
      clientRef.current
        .getSession()
        .then(
          (state) => {
            const known = sessionRef.current;
            if (!alive.current || !known || state.id !== known.id) return;
            if (!always && state.status === known.status) return;
            const next = stepAfterSync(stepRef.current, state.status);
            apply(state, next);
            setResynced(next);
            setSyncs((n) => n + 1);
          },
          (error: unknown) => {
            if (!alive.current) return;
            if (error instanceof RowportError && error.sessionLost) lose(error);
            else if (always) setLoadError(error); // the step showed nothing, counting on us
          },
        )
        .finally(() => {
          resyncing.current = false;
        });
    },
    [apply, lose],
  );

  /**
   * Every failed request of a step passes through here. True when it is dealt with here, and the
   * step should show nothing of its own: the session is gone, or the page is being brought up to date.
   */
  const onFailure = useCallback(
    (error: unknown): boolean => {
      if (!(error instanceof RowportError)) return false;
      if (error.sessionLost) {
        lose(error);
        return true;
      }
      if (error.code === "version_conflict") {
        resync(true);
        return true;
      }
      if (error.code === "wrong_state") resync(false);
      return false;
    },
    [lose, resync],
  );

  // after moving to another step, put keyboard and screen-reader focus on its heading
  const previousStep = useRef<Step | null>(null);
  useEffect(() => {
    if (previousStep.current !== null && step !== null && previousStep.current !== step) {
      rootRef.current?.querySelector<HTMLElement>("[data-step-title]")?.focus();
    }
    previousStep.current = step;
  }, [step]);

  // the step, and whatever had focus in it, is gone: put focus on the explanation
  useEffect(() => {
    if (fatal) rootRef.current?.querySelector<HTMLElement>("[data-step-title]")?.focus();
  }, [fatal]);

  const restart = () => setAttempt((n) => n + 1);
  const goTo = (next: Step) => {
    setResynced(null);
    setStep(next);
  };

  let body;
  if (!ready) {
    body = <ErrorBanner error={t("error.missingProps")} t={t} />;
  } else if (fatal) {
    body = (
      <section className="rp-step-body rp-fatal" role="alert">
        <h2 className="rp-title" tabIndex={-1} data-step-title>
          {t("error.lostTitle")}
        </h2>
        <p>{ranOut ? t("expiry.expired") : t.errorText(fatal).message}</p>
        <div>
          <button type="button" className="rp-btn" onClick={restart}>
            {t("retry")}
          </button>
        </div>
      </section>
    );
  } else if (loadError) {
    body = <ErrorBanner error={loadError} onRetry={restart} t={t} />;
  } else if (!session || !step) {
    body = (
      <div className="rp-loading" role="status" aria-label={t("loading")}>
        <span className="rp-skeleton rp-skeleton-title" />
        <span className="rp-skeleton rp-skeleton-block" />
      </div>
    );
  } else if (step === "done" && session.committed) {
    body = <DoneStep key={syncs} client={client} t={t} committed={session.committed} onFailure={onFailure} />;
  } else if (step === "review" && session.file) {
    body = (
      <ReviewStep
        key={syncs}
        client={client}
        t={t}
        session={session}
        onBack={(version, counts, edited) => {
          // edits made here moved the session on; coming back must start from where they left it
          setSession((known) =>
            known ? { ...known, version, counts, edited: known.edited === undefined ? undefined : edited } : known,
          );
          goTo("match");
        }}
        onSession={(state) => apply(state, stepForStatus(state.status))}
        onFailure={onFailure}
      />
    );
  } else if (step === "match" && session.file) {
    body = (
      <MatchStep
        key={syncs}
        client={client}
        t={t}
        session={session}
        file={session.file}
        onBack={() => goTo("upload")}
        onForward={() => goTo("review")}
        onSession={(state) => apply(state, stepForStatus(state.status))}
        onFailure={onFailure}
      />
    );
  } else {
    body = (
      <UploadStep
        key={syncs}
        client={client}
        t={t}
        session={session}
        onSession={(state) => apply(state)}
        onNext={() => goTo("match")}
        onFailure={onFailure}
      />
    );
  }

  return (
    <div ref={rootRef} className={`rp-root${props.className ? ` ${props.className}` : ""}`} data-theme={theme} lang={locale}>
      <div className="rp-header">
        <Stepper step={fatal ? null : step} t={t} />
        {onCancel && step !== "done" && (
          <button type="button" className="rp-btn rp-btn-ghost" onClick={onCancel}>
            {t("cancel")}
          </button>
        )}
      </div>
      <p className="rp-busy" role="status">
        {waiting > 0 && !fatal && (
          <>
            <Spinner /> {t("busy.waiting")}
          </>
        )}
      </p>
      <ExpiryNotice expiry={expiry} t={t} />
      {resynced !== null && resynced === step && !fatal && (
        <p className="rp-banner rp-banner-info rp-resynced" role="status">
          {t("notice.resynced")}
        </p>
      )}
      <div className="rp-main">
        <ErrorBoundary
          key={attempt}
          onError={(error) =>
            onErrorRef.current?.({ sessionId, code: "render_error", status: 0, message: error instanceof Error ? error.message : String(error) })
          }
          fallback={() => <ErrorBanner error={t("error.render")} onRetry={restart} t={t} />}
        >
          {body}
        </ErrorBoundary>
      </div>
    </div>
  );
}
