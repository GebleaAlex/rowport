import { Component, useEffect, useId, useRef, useState, type ErrorInfo, type ReactNode } from "react";
import { safeFilename, type Download } from "../client";
import type { Expiry } from "../expiry";
import type { Translator } from "../i18n";
import { STEPS, type Step } from "../mapping";

export function Stepper({ step, t }: { step: Step | null; t: Translator }) {
  const current = step ? STEPS.indexOf(step) : -1;
  return (
    <nav aria-label={t("steps.label")} className="rp-stepper">
      <ol>
        {STEPS.map((name, index) => {
          const state = current === -1 ? "todo" : index < current || step === "done" ? "done" : index === current ? "current" : "todo";
          return (
            <li key={name} className={`rp-step rp-step-${state}`} aria-current={index === current ? "step" : undefined}>
              <span className="rp-step-dot" aria-hidden="true">
                {state === "done" ? <CheckIcon /> : index + 1}
              </span>
              <span className="rp-step-name">{t(`step.${name}`)}</span>
            </li>
          );
        })}
      </ol>
      {current >= 0 && (
        <p className="rp-step-compact" aria-hidden="true">
          {t("step.of", { n: current + 1, total: STEPS.length })}
        </p>
      )}
    </nav>
  );
}

export function CheckIcon() {
  return (
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true" focusable="false">
      <path d="M3 8.5l3.2 3.2L13 4.8" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Spinner() {
  return <span className="rp-spinner" aria-hidden="true" />;
}

/** A failed request: what happened (and what the server said about it), and a way to try again. */
export function ErrorBanner({ error, onRetry, t }: { error: unknown; onRetry?: () => void; t: Translator }) {
  if (!error) return null;
  const { message, detail } = typeof error === "string" ? { message: error, detail: undefined } : t.errorText(error);
  return (
    <div className="rp-banner rp-banner-danger" role="alert">
      <span className="rp-banner-text">
        {message}
        {detail && <span className="rp-banner-detail">{detail}</span>}
      </span>
      {onRetry && (
        <button type="button" className="rp-btn rp-btn-small" onClick={onRetry}>
          {t("retry")}
        </button>
      )}
    </div>
  );
}

/**
 * One calm line while the session is about to run out, and a plain statement once it has. The
 * element is always there, empty when there is nothing to say, so that screen readers announce
 * the line when it appears.
 */
export function ExpiryNotice({ expiry, t }: { expiry: Expiry; t: Translator }) {
  const text =
    expiry.state === "soon"
      ? expiry.minutes === 0
        ? t("expiry.verySoon")
        : t("expiry.soon", { time: t.count("minutes", expiry.minutes) })
      : expiry.state === "expired"
        ? t("expiry.expired")
        : null;
  return (
    <p className={`rp-expiry${expiry.state === "expired" ? " rp-expiry-over" : ""}`} role={expiry.state === "expired" ? "alert" : "status"}>
      {text}
    </p>
  );
}

interface BoundaryProps {
  /** Shown in place of the children after one of them threw while rendering. */
  fallback: (reset: () => void) => ReactNode;
  onError?: (error: unknown) => void;
  children: ReactNode;
}

/** Keeps a rendering error inside the widget: without it React would unmount the host's tree too. */
export class ErrorBoundary extends Component<BoundaryProps, { failed: boolean }> {
  state = { failed: false };
  private reported = false;

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: unknown, _info: ErrorInfo): void {
    // every row of a grid may throw for the same reason: one report is enough
    if (this.reported) return;
    this.reported = true;
    this.props.onError?.(error);
  }

  reset = (): void => {
    this.reported = false;
    this.setState({ failed: false });
  };

  render(): ReactNode {
    return this.state.failed ? this.props.fallback(this.reset) : this.props.children;
  }
}

export interface ConfirmProps {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel: string;
  cancelLabel: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** A modal question. Uses <dialog>, so focus is trapped and Escape closes it without extra code. */
export function Confirm({ open, title, body, confirmLabel, cancelLabel, danger, onConfirm, onCancel }: ConfirmProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const bodyId = useId();
  const openRef = useRef(open);
  openRef.current = open;
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);
  return (
    <dialog
      ref={ref}
      className="rp-dialog"
      aria-labelledby={titleId}
      aria-describedby={bodyId}
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
      onClose={() => {
        // the browser can close a dialog by itself (a second Escape): keep our state in step with it
        if (openRef.current) onCancel();
      }}
      onClick={(event) => {
        if (event.target === ref.current) onCancel(); // a click on the backdrop
      }}
    >
      {open && (
        <div className="rp-dialog-inner">
          <h3 id={titleId} className="rp-dialog-title">
            {title}
          </h3>
          <div id={bodyId} className="rp-dialog-body">
            {body}
          </div>
          <div className="rp-dialog-actions">
            <button type="button" className="rp-btn" onClick={onCancel}>
              {cancelLabel}
            </button>
            <button type="button" className={`rp-btn ${danger ? "rp-btn-danger" : "rp-btn-primary"}`} onClick={onConfirm}>
              {confirmLabel}
            </button>
          </div>
        </div>
      )}
    </dialog>
  );
}

export function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** True while the component is mounted: for work that may finish after it is gone. */
export function useMounted(): { readonly current: boolean } {
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return mounted;
}

/**
 * Put focus on `target` if nothing has it any more. A control that had focus and was then
 * disabled or removed (a dialog's opener, a button that no longer applies) drops focus to the
 * page, and a keyboard user would have to start again from the top of it.
 */
export function focusIfLost(target: HTMLElement | null): void {
  if (!target) return;
  const page = target.ownerDocument;
  let active: Element | null = page.activeElement;
  while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
  const nowhere = !active || active === page.body || active === page.documentElement;
  // a disabled control keeps "focus" in some browsers but no longer answers the keyboard;
  // only ours: focus that sits elsewhere on the host's page is not ours to move
  const dead = !nowhere && (active as HTMLButtonElement).disabled === true && target.getRootNode().contains(active);
  if (nowhere || dead) target.focus({ preventScroll: true });
}

/** Hand a fetched file to the browser's download machinery. */
export function saveDownload({ blob, filename }: Download): void {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = safeFilename(filename, "download");
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
}

export function formatBytes(bytes: number, t: Translator): string {
  if (bytes < 1024) return `${t.n(bytes)} B`;
  if (bytes < 1024 * 1024) return `${t.n(Math.round(bytes / 102.4) / 10)} KB`;
  return `${t.n(Math.round(bytes / (1024 * 102.4)) / 10)} MB`;
}
