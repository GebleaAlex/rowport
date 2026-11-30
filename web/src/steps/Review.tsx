import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { isAbort, RowportError, type RowportClient } from "../client";
import { Confirm, ErrorBanner, focusIfLost, saveDownload, Spinner, useDebounced, useMounted } from "../components/common";
import { Grid, type GridQuery } from "../components/Grid";
import { groupMessage, IssuePanel, type GroupKey } from "../components/IssuePanel";
import type { Translator } from "../i18n";
import { editedAfter } from "../mapping";
import type { Counts, IssueGroup, Mutation, Note, RowsPage, SessionState } from "../types";

interface Props {
  client: RowportClient;
  t: Translator;
  session: SessionState;
  onSession: (state: SessionState) => void;
  /** Back to Match, with where the rows stand now: this step is the only one that knows. */
  onBack: (version: number, counts: Counts, edited: boolean) => void;
  /** Told of every failed request; true when the importer deals with it itself (nothing to show here). */
  onFailure: (error: unknown) => boolean;
}

type Busy = "edit" | "replace" | "remove" | "commit" | "download" | null;

export function ReviewStep({ client, t, session, onSession, onBack, onFailure }: Props) {
  const fields = session.schema.fields;
  const [counts, setCounts] = useState<Counts>(session.counts);
  const countsRef = useRef(counts);
  const versionRef = useRef(session.version);
  /** Something was corrected here since the last mapping (what the server calls `edited`). */
  const editedRef = useRef(session.edited ?? false);
  /** One request for all suggestions of a group; servers that say `edited` have it. */
  const batchReplace = session.edited !== undefined;
  const [generation, setGeneration] = useState(0);
  const [issues, setIssues] = useState<IssueGroup[] | null>(null);
  const [issuesError, setIssuesError] = useState<unknown>(null);
  const [issuesAttempt, setIssuesAttempt] = useState(0);
  const [notes, setNotes] = useState<Note[]>(session.notes ?? []);
  const [only, setOnly] = useState<"all" | "invalid">("all");
  const [group, setGroup] = useState<GroupKey | null>(null);
  const [searchText, setSearchText] = useState("");
  const search = useDebounced(searchText.trim(), 300);
  const [shown, setShown] = useState<number | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [failure, setFailure] = useState<{ error: unknown; retry: () => void } | null>(null);
  const [confirm, setConfirm] = useState<"remove" | "commit" | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [panelOpen, setPanelOpen] = useState(false);
  const sectionRef = useRef<HTMLElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const mounted = useMounted();
  /** Changes run one after the other, each with the version the one before it left. */
  const queue = useRef<Promise<void>>(Promise.resolve());
  const pending = useRef(0);
  const committing = useRef(false);
  const downloading = useRef(false);
  /** A bulk change just ran: once the screen has caught up, make sure keyboard focus is still somewhere. */
  const refocus = useRef(false);
  const baseId = useId();
  const titleId = `${baseId}-title`;
  const searchId = `${baseId}-search`;
  const panelId = `${baseId}-panel`;

  const valid = Math.max(0, counts.rows - counts.invalid_rows);
  const query = useMemo<GridQuery>(
    () => ({ only: group ? "invalid" : only, field: group?.field ?? null, code: group?.code ?? null, search }),
    [only, group, search],
  );

  /**
   * Counts travel with the version they were counted at. Answers do not always arrive in the
   * order the server gave them, so one that is older than what we already have is dropped.
   */
  const sync = useCallback((version: number, next: Counts) => {
    if (version < versionRef.current) return;
    versionRef.current = version;
    countsRef.current = next;
    setCounts(next);
  }, []);

  // issue groups: on entry, after every change, and when the language changes
  useEffect(() => {
    const controller = new AbortController();
    client.getIssues(controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setIssues(result.issues);
        setNotes(result.notes);
        setIssuesError(null);
        sync(result.version, result.counts);
        setGroup((current) =>
          current && !result.issues.some((g) => g.field === current.field && g.code === current.code) ? null : current,
        );
        // the fix just applied may have removed the very button that had focus
        if (refocus.current) {
          refocus.current = false;
          requestAnimationFrame(restoreFocus);
        }
      },
      (error: unknown) => {
        if (isAbort(error) || controller.signal.aborted) return;
        setIssuesError(error);
        onFailure(error);
      },
    );
    return () => controller.abort();
  }, [client, generation, issuesAttempt, sync, onFailure]);

  const onPage = useCallback(
    (page: RowsPage) => {
      setShown(page.total);
      // a version we did not produce: the rows were changed elsewhere (another tab). Everything
      // loaded before it is out of date, so load it again.
      const foreign = page.version > versionRef.current && pending.current === 0;
      sync(page.version, page.counts);
      if (foreign) setGeneration((n) => n + 1);
    },
    [sync],
  );

  /**
   * Run one change, then make everything on screen catch up with the server. Cell edits may be
   * queued behind one another; anything that changes the whole list waits for an idle moment.
   */
  function mutate<T extends Mutation>(kind: Exclude<Busy, null>, action: () => Promise<T>, done?: (result: T) => string) {
    if (kind !== "edit" && (pending.current > 0 || committing.current)) return;
    pending.current += 1;
    setBusy(kind);
    setFailure(null);
    queue.current = queue.current.then(async () => {
      try {
        const result = await action();
        editedRef.current = editedAfter(result);
        sync(result.version, result.counts);
        if (mounted.current) setAnnouncement(done ? done(result) : "");
      } catch (error) {
        if (!onFailure(error) && mounted.current) setFailure({ error, retry: () => mutate(kind, action, done) });
      } finally {
        pending.current -= 1;
        if (pending.current === 0 && mounted.current) {
          // refresh after a failure too: an optimistic edit must not stay on screen.
          // Only once the last queued change is in: a refresh in between would show the cells
          // still waiting in the queue with their old values.
          setGeneration((n) => n + 1);
          setBusy(null);
        }
      }
    });
  }
  const mutateRef = useRef(mutate);
  mutateRef.current = mutate;
  const latest = useRef({ client, t, batch: batchReplace });
  latest.current = { client, t, batch: batchReplace };

  // stable callbacks, so the grid and the issue list are not rendered again for every keystroke in the search box
  const onEdit = useCallback(
    (row: number, field: string, value: string | null) =>
      mutateRef.current(
        "edit",
        () => latest.current.client.editCells([{ row, field, value }], versionRef.current),
        () => latest.current.t("review.saved"),
      ),
    [],
  );

  const onReplace = useCallback(
    (field: string, oldValue: string | null, newValue: string | null) =>
      mutateRef.current(
        "replace",
        () => latest.current.client.replace(field, oldValue, newValue),
        (r) => latest.current.t("review.replaced", { cells: latest.current.t.count("cells", r.changed) }),
      ),
    [],
  );

  const onApplyAll = useCallback(
    (target: IssueGroup) =>
      mutateRef.current(
        "replace",
        async () => {
          const pairs = target.values.flatMap((value) => (value.suggestion ? [{ old: value.value, new: value.suggestion }] : []));
          if (latest.current.batch && pairs.length > 0) return latest.current.client.replaceMany(target.field, pairs);
          // an older server: one request, and one check of the whole file, per value
          let changed = 0;
          let last: Mutation = { version: versionRef.current, counts: countsRef.current };
          for (const pair of pairs) {
            const result = await latest.current.client.replace(target.field, pair.old, pair.new);
            changed += result.changed;
            last = result;
            editedRef.current = editedAfter(result);
            sync(result.version, result.counts); // if a later one fails, what was done still counts
          }
          return { ...last, changed };
        },
        (r) => latest.current.t("review.replaced", { cells: latest.current.t.count("cells", r.changed) }),
      ),
    [sync],
  );

  const retryIssues = useCallback(() => setIssuesAttempt((n) => n + 1), []);

  const removeInvalid = () => {
    setConfirm(null);
    mutate("remove", () => client.deleteRows({ invalid: true }), (r) => t("review.removed", { rows: t.count("rows", r.removed) }));
  };

  async function download() {
    if (downloading.current || pending.current > 0 || committing.current) return;
    downloading.current = true;
    setBusy("download");
    setFailure(null);
    try {
      saveDownload(await client.downloadRejected("xlsx"));
    } catch (error) {
      if (!onFailure(error) && mounted.current) setFailure({ error, retry: () => void download() });
    } finally {
      downloading.current = false;
      if (mounted.current) setBusy(null);
    }
  }

  /** The Import button: with rows left out, ask first. */
  const askCommit = () => {
    if (countsRef.current.invalid_rows > 0) setConfirm("commit");
    else void commit();
  };

  async function commit() {
    setConfirm(null);
    if (committing.current || pending.current > 0) return;
    committing.current = true;
    setBusy("commit");
    setFailure(null);
    try {
      // with the version on screen: if the rows changed since, the server refuses rather than
      // import something other than what was confirmed
      onSession(await client.commit(countsRef.current.invalid_rows > 0, versionRef.current));
    } catch (error) {
      // the host could not save the rows (commit_failed), the server was busy, the network
      // dropped: the session is still in review, and so are we. If the import did go through
      // and only the answer was lost, the next attempt is refused and onFailure follows it there.
      // a commit refused because the rows changed is answered here: refresh, explain, ask again
      const changed = error instanceof RowportError && error.code === "version_conflict";
      const handled = changed ? false : onFailure(error);
      if (mounted.current) {
        if (!handled) setFailure({ error, retry: changed ? askCommit : () => void commit() });
        setGeneration((n) => n + 1);
        setBusy(null);
      }
    } finally {
      committing.current = false;
    }
  }

  // a change to the whole list disables or removes the control that started it; give focus a home
  // again: the issue that is open if there is one, otherwise the heading of the step
  const restoreFocus = useCallback(() => {
    const openGroup = sectionRef.current?.querySelector<HTMLElement>('.rp-issue-head[aria-expanded="true"]');
    focusIfLost(openGroup ?? titleRef.current);
  }, []);
  const previousBusy = useRef<Busy>(null);
  useEffect(() => {
    const before = previousBusy.current;
    previousBusy.current = busy;
    if (busy !== null || before === null || before === "edit") return;
    restoreFocus();
    refocus.current = before !== "download"; // and once more when the refreshed issue list is in
  }, [busy, restoreFocus]);

  const selectedGroup = group && issues?.find((g) => g.field === group.field && g.code === group.code);
  const working = busy !== null;
  const issueCount = issues?.length ?? 0;

  return (
    <section ref={sectionRef} className="rp-step-body rp-review" aria-labelledby={titleId}>
      <h2 id={titleId} ref={titleRef} className="rp-title" tabIndex={-1} data-step-title>
        {t("review.title")}
      </h2>

      <dl className="rp-summary">
        <div className="rp-stat">
          <dt>{t("review.rows")}</dt>
          <dd>{t.n(counts.rows)}</dd>
        </div>
        <div className="rp-stat rp-stat-ok">
          <dt>{t("review.valid")}</dt>
          <dd>{t.n(valid)}</dd>
        </div>
        <div className={`rp-stat${counts.invalid_rows > 0 ? " rp-stat-bad" : ""}`}>
          <dt>{t("review.invalid")}</dt>
          <dd>{t.n(counts.invalid_rows)}</dd>
        </div>
      </dl>

      {notes.length > 0 && (
        <div className="rp-banner rp-banner-info rp-notes" role="note">
          <strong>{t("review.notes")}</strong>
          <ul>
            {notes.map((note, index) => (
              <li key={`${note.field}|${note.code}|${index}`}>{note.message}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="rp-toolbar">
        <div className="rp-segmented" role="group" aria-label={t("review.filter")}>
          <button
            type="button"
            aria-pressed={only === "all" && !group}
            onClick={() => {
              setOnly("all");
              setGroup(null);
            }}
          >
            {t("review.all")}
          </button>
          <button type="button" aria-pressed={only === "invalid" || group !== null} onClick={() => setOnly("invalid")}>
            {t("review.onlyInvalid")}
          </button>
        </div>
        <div className="rp-search">
          <label htmlFor={searchId} className="rp-visually-hidden">
            {t("review.search")}
          </label>
          <input
            id={searchId}
            type="search"
            className="rp-input"
            value={searchText}
            placeholder={t("review.searchPlaceholder")}
            maxLength={200}
            autoComplete="off"
            onChange={(event) => setSearchText(event.target.value)}
          />
        </div>
        <span className="rp-toolbar-status rp-muted rp-small" role="status">
          {shown === null ? " " : t("review.showing", { rows: t.count("rows", shown) })}
        </span>
      </div>

      <div className="rp-filterline">
        {selectedGroup && (
          <>
            <span className="rp-muted rp-small">{t("review.filteredBy")}</span>
            <span className="rp-chip rp-chip-active">
              <span className="rp-chip-text">
                {selectedGroup.label}: {groupMessage(selectedGroup, t)}
              </span>
              <button
                type="button"
                className="rp-chip-x"
                aria-label={t("review.clearFilter", { name: selectedGroup.label })}
                onClick={() => setGroup(null)}
              >
                ×
              </button>
            </span>
          </>
        )}
      </div>

      <div className="rp-split">
        <aside className="rp-panel" aria-labelledby={`${panelId}-title`} data-open={panelOpen}>
          <div className="rp-panel-head">
            <h3 id={`${panelId}-title`} className="rp-subtitle">
              {t("review.issues")}
              {issues && issueCount > 0 && <span className="rp-count rp-count-danger">{t.n(counts.issues)}</span>}
            </h3>
            <button
              type="button"
              className="rp-btn rp-btn-small rp-panel-toggle"
              aria-expanded={panelOpen}
              aria-controls={`${panelId}-list`}
              onClick={() => setPanelOpen(!panelOpen)}
            >
              {t(panelOpen ? "review.hideIssues" : "review.showIssues", { n: t.n(issueCount) })}
            </button>
          </div>
          <div id={`${panelId}-list`} className="rp-panel-body">
            {issueCount > 0 && <p className="rp-muted rp-small rp-panel-hint">{t("review.issuesHint")}</p>}
            <IssuePanel
              t={t}
              issues={issues}
              error={issuesError}
              onRetry={retryIssues}
              fields={fields}
              selected={group}
              onSelect={setGroup}
              busy={working}
              onReplace={onReplace}
              onApplyAll={onApplyAll}
            />
          </div>
        </aside>

        <Grid
          client={client}
          t={t}
          fields={fields}
          query={query}
          generation={generation}
          readOnly={working && busy !== "edit"}
          onPage={onPage}
          onEdit={onEdit}
          onFailure={onFailure}
        />
      </div>

      <div className="rp-feedback">
        <p className="rp-status rp-muted rp-small" role="status">
          {working ? (
            <>
              <Spinner /> {t(busy === "commit" ? "review.importing" : "review.working")}
            </>
          ) : (
            announcement || " "
          )}
        </p>
        {failure && <ErrorBanner error={failure.error} onRetry={failure.retry} t={t} />}
      </div>

      <div className="rp-actions">
        <button type="button" className="rp-btn" onClick={() => onBack(versionRef.current, countsRef.current, editedRef.current)} disabled={working}>
          {t("back")}
        </button>
        {counts.invalid_rows > 0 && (
          <>
            <button type="button" className="rp-btn" onClick={() => void download()} disabled={working}>
              {t("review.download")}
            </button>
            <button type="button" className="rp-btn rp-btn-danger-quiet" onClick={() => setConfirm("remove")} disabled={working}>
              {t("review.remove")}
            </button>
          </>
        )}
        <span className="rp-actions-spacer" />
        {valid === 0 && <span className="rp-muted rp-small">{t("review.nothingValid")}</span>}
        <button type="button" className="rp-btn rp-btn-primary" disabled={working || valid === 0} onClick={askCommit}>
          {busy === "commit" && <Spinner />}
          {counts.invalid_rows > 0
            ? t("review.importSkip", { valid: t.count("validRows", valid), skipped: t.n(counts.invalid_rows) })
            : t("review.import", { rows: t.count("rows", valid) })}
        </button>
      </div>

      <Confirm
        open={confirm === "remove"}
        title={t("review.removeTitle", { rows: t.count("rows", counts.invalid_rows) })}
        body={<p>{t("review.removeBody")}</p>}
        confirmLabel={t("review.removeConfirm")}
        cancelLabel={t("cancel")}
        danger
        onConfirm={removeInvalid}
        onCancel={() => setConfirm(null)}
      />
      <Confirm
        open={confirm === "commit"}
        title={t("review.importTitle", { rows: t.count("rows", counts.invalid_rows) })}
        body={
          <p>
            {t.plural("review.importValid", valid, { rows: t.count("validRows", valid) })}{" "}
            {t.plural("review.importSkipped", counts.invalid_rows, { rows: t.count("rows", counts.invalid_rows) })}
          </p>
        }
        confirmLabel={t("review.importConfirm")}
        cancelLabel={t("cancel")}
        onConfirm={() => void commit()}
        onCancel={() => setConfirm(null)}
      />
    </section>
  );
}
