import { createRoot, type Root } from "react-dom/client";
import { RowportImporter, type CompleteDetail, type ErrorDetail } from "./RowportImporter";
import css from "./styles.css?inline";
import type { Locale, Theme } from "./types";

const TAG = "rowport-importer";
const STYLES = ":host{display:block}:host([hidden]){display:none}" + css;
const REFLECTED = { apiUrl: "api-url", sessionId: "session-id", locale: "locale", theme: "theme" } as const;

/** One stylesheet for every importer on the page, where the browser can share one; null where it cannot. */
let shared: CSSStyleSheet | null | undefined;
function sharedStyles(): CSSStyleSheet | null {
  if (shared === undefined) {
    try {
      shared = new CSSStyleSheet();
      shared.replaceSync(STYLES);
    } catch {
      shared = null;
    }
  }
  return shared;
}

// importing this file where there is no DOM (server-side rendering) must not throw
const Base: typeof HTMLElement = typeof HTMLElement === "undefined" ? (class {} as unknown as typeof HTMLElement) : HTMLElement;

/**
 * <rowport-importer api-url session-id token locale theme>
 *
 * Renders into a shadow root, so the page's CSS and the widget's do not touch. Theme it with
 * the --rp-* custom properties, which inherit through the shadow boundary.
 * Every attribute is also a property (apiUrl, sessionId, token, locale, theme). The `token`
 * property is kept in memory and never written to the DOM.
 * Events (they bubble and cross the shadow boundary): rowport:complete, rowport:cancel, rowport:error.
 */
class RowportImporterElement extends Base {
  static observedAttributes = ["api-url", "session-id", "token", "locale", "theme"];

  private root: Root | null = null;
  private mount: HTMLDivElement | null = null;
  private queued = false;
  private secret: string | null = null;

  get apiUrl(): string {
    return this.getAttribute(REFLECTED.apiUrl) ?? "";
  }
  set apiUrl(value: string | null | undefined) {
    this.reflect(REFLECTED.apiUrl, value);
  }

  get sessionId(): string {
    return this.getAttribute(REFLECTED.sessionId) ?? "";
  }
  set sessionId(value: string | null | undefined) {
    this.reflect(REFLECTED.sessionId, value);
  }

  get locale(): string {
    return this.getAttribute(REFLECTED.locale) ?? "en";
  }
  set locale(value: string | null | undefined) {
    this.reflect(REFLECTED.locale, value);
  }

  get theme(): string {
    return this.getAttribute(REFLECTED.theme) ?? "auto";
  }
  set theme(value: string | null | undefined) {
    this.reflect(REFLECTED.theme, value);
  }

  /** The session token. Set as a property it stays out of the DOM; the `token` attribute works too. */
  get token(): string {
    return this.secret ?? this.getAttribute("token") ?? "";
  }
  set token(value: string | null | undefined) {
    this.secret = value == null ? null : String(value);
    this.schedule();
  }

  connectedCallback(): void {
    // properties set before the element was defined sit on the instance and hide the accessors
    for (const name of [...Object.keys(REFLECTED), "token"] as (keyof this)[]) {
      if (Object.prototype.hasOwnProperty.call(this, name)) {
        const value = this[name];
        delete this[name];
        this[name] = value;
      }
    }
    if (!this.shadowRoot) {
      const shadow = this.attachShadow({ mode: "open" });
      const sheet = sharedStyles();
      if (sheet && "adoptedStyleSheets" in shadow) {
        shadow.adoptedStyleSheets = [sheet];
      } else {
        const style = document.createElement("style");
        style.textContent = STYLES;
        shadow.append(style);
      }
      this.mount = document.createElement("div");
      shadow.append(this.mount);
    }
    if (!this.root && this.mount) this.root = createRoot(this.mount);
    this.schedule();
  }

  disconnectedCallback(): void {
    // moving the element in the DOM disconnects and reconnects it; only unmount if it stays out
    queueMicrotask(() => {
      if (this.isConnected) return;
      this.root?.unmount();
      this.root = null;
    });
  }

  attributeChangedCallback(_name: string, before: string | null, after: string | null): void {
    if (before !== after) this.schedule();
  }

  private reflect(attribute: string, value: string | null | undefined): void {
    if (value == null) this.removeAttribute(attribute);
    else this.setAttribute(attribute, String(value));
  }

  /** Several attributes set in a row cause one render. */
  private schedule(): void {
    if (this.queued) return;
    this.queued = true;
    queueMicrotask(() => {
      this.queued = false;
      this.render();
    });
  }

  private render(): void {
    if (!this.root || !this.isConnected) return;
    const sessionId = this.sessionId;
    this.root.render(
      <RowportImporter
        key={sessionId}
        apiUrl={this.apiUrl}
        sessionId={sessionId}
        token={this.token}
        locale={this.locale as Locale}
        theme={this.theme as Theme}
        onComplete={(detail: CompleteDetail) => this.emit("rowport:complete", detail)}
        onCancel={() => this.emit("rowport:cancel", { sessionId })}
        onError={(detail: ErrorDetail) => this.emit("rowport:error", detail)}
      />,
    );
  }

  private emit(name: string, detail: unknown): void {
    this.dispatchEvent(new CustomEvent(name, { detail, bubbles: true, composed: true }));
  }
}

if (typeof customElements !== "undefined" && !customElements.get(TAG)) {
  customElements.define(TAG, RowportImporterElement);
}

declare global {
  interface HTMLElementTagNameMap {
    "rowport-importer": RowportImporterElement;
  }
  interface HTMLElementEventMap {
    "rowport:complete": CustomEvent<CompleteDetail>;
    "rowport:cancel": CustomEvent<{ sessionId: string }>;
    "rowport:error": CustomEvent<ErrorDetail>;
  }
}

// a type, not a value: the file is a plain script with no exports. `customElements.get("rowport-importer")` gives the class.
export type { RowportImporterElement };
