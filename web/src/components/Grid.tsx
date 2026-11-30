import { memo, useCallback, useEffect, useId, useMemo, useReducer, useRef, useState, type KeyboardEvent } from "react";
import { isAbort, type RowportClient } from "../client";
import type { Translator } from "../i18n";
import { fieldLabel } from "../mapping";
import { createScroller, maxTopRow, RowCache, windowFor } from "../rowCache";
import { inline } from "../text";
import type { Row, RowsPage, SchemaField } from "../types";
import { ErrorBanner } from "./common";

export const ROW_HEIGHT = 36;
const HEAD_HEIGHT = 38;
const PAGE_SIZE = 200;
const NUMBER_WIDTH = 72;
const COLUMN_WIDTH = 170;
const SKELETON_ROWS = 14;
/** Values longer than this are cut off in a cell; they get the full text as a tooltip. */
const LONG_VALUE = 20;

export interface GridQuery {
  only: "all" | "invalid";
  field: string | null;
  code: string | null;
  search: string;
}

interface Props {
  client: RowportClient;
  t: Translator;
  fields: SchemaField[];
  query: GridQuery;
  /** Bumped by the parent after every change to the data; cached pages are then fetched again. */
  generation: number;
  /** Cells can be read and walked through but not edited (a change to the whole list is running). */
  readOnly?: boolean;
  /** Every page that arrives, so the parent can keep counts and the version current. */
  onPage: (page: RowsPage) => void;
  onEdit: (row: number, field: string, value: string | null) => void;
  /** Every page that fails, besides being shown here. */
  onFailure?: (error: unknown) => unknown;
}

interface Position {
  index: number;
  col: number;
}

interface Editing extends Position {
  rowId: number;
  /** What the cell held when editing started; only a different value is saved. */
  original: string;
  value: string;
}

/** What rows may ask of the grid. One object for the life of the grid, so rows are not re-rendered for it. */
interface Actions {
  activate(index: number, col: number): void;
  startEdit(index: number, col: number): void;
  changeEdit(value: string): void;
  finishEdit(save: boolean, refocus: boolean, override?: string): void;
  /** Was this focus of the editor the start of an edit (select the text) or a re-render (leave the caret)? */
  takeSelect(): boolean;
}

export const Grid = memo(function Grid({ client, t, fields, query, generation, readOnly = false, onPage, onEdit, onFailure }: Props) {
  const cache = useMemo(() => new RowCache<Row>({ pageSize: PAGE_SIZE, maxPages: 8 }), []);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const inflight = useRef(new Map<number, AbortController>());
  const epochRef = useRef(0);
  const expectedScrollTop = useRef(0);
  const focusPending = useRef(false);
  const selectPending = useRef(false);
  const editingRef = useRef<Editing | null>(null);
  /**
   * Edits sent but not yet confirmed, by row id and field. A page that was requested before the
   * server applied them would otherwise put the old values back on screen for a moment.
   */
  const unconfirmed = useRef(new Map<number, Record<string, string | null>>());
  const onPageRef = useRef(onPage);
  onPageRef.current = onPage;
  const onEditRef = useRef(onEdit);
  onEditRef.current = onEdit;
  const onFailureRef = useRef(onFailure);
  onFailureRef.current = onFailure;

  const [epoch, setEpoch] = useState(0);
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [view, setView] = useState({ scrollTop: 0, topRow: 0 });
  const [height, setHeight] = useState(480);
  const [active, setActive] = useState<Position | null>(null);
  const [editing, setEditingState] = useState<Editing | null>(null);
  const baseId = useId();
  const helpId = `${baseId}-help`;

  const setEditing = useCallback((next: Editing | null) => {
    editingRef.current = next;
    setEditingState(next);
  }, []);

  const queryKey = `${query.only}|${query.field ?? ""}|${query.code ?? ""}|${query.search}`;
  const count = total ?? 0;
  const viewport = Math.max(ROW_HEIGHT, height - HEAD_HEIGHT);
  const visibleRows = Math.max(1, Math.floor(viewport / ROW_HEIGHT));
  const scroller = useMemo(() => createScroller(count, ROW_HEIGHT, viewport), [count, viewport]);
  const win = windowFor(view.topRow, view.scrollTop, viewport, ROW_HEIGHT, count);

  const restart = useCallback(() => {
    for (const controller of inflight.current.values()) controller.abort();
    inflight.current.clear();
    epochRef.current += 1;
    setEpoch(epochRef.current);
  }, []);

  // another list (filter, search): forget everything and go back to the top
  useEffect(() => {
    cache.reset();
    setTotal(null);
    setError(null);
    setActive(null);
    setEditing(null);
    setView({ scrollTop: 0, topRow: 0 });
    expectedScrollTop.current = 0;
    if (scrollerRef.current) scrollerRef.current.scrollTop = 0;
    restart();
  }, [cache, queryKey, restart, setEditing]);

  // same list, changed data or another language for the messages: keep showing the old rows
  // (and the place in the list) until the new ones arrive
  const seen = useRef({ generation, client });
  useEffect(() => {
    if (seen.current.generation === generation && seen.current.client === client) return;
    // a new generation means every change so far is settled: from here on the server's rows are the truth
    if (seen.current.generation !== generation) unconfirmed.current.clear();
    seen.current = { generation, client };
    cache.invalidate();
    restart();
  }, [cache, client, generation, restart]);

  useEffect(
    () => () => {
      for (const controller of inflight.current.values()) controller.abort();
      // any answer still on its way belongs to a grid that is gone
      epochRef.current += 1;
    },
    [],
  );

  // fetch the pages under the viewport, a moment after scrolling settles on them
  const firstPage = cache.pageOf(total === null ? 0 : win.start);
  const lastPage = cache.pageOf(total === null ? 0 : Math.max(win.start, win.end - 1));
  useEffect(() => {
    const wanted: number[] = [];
    for (let page = firstPage; page <= lastPage; page++) wanted.push(page);
    for (const [page, controller] of inflight.current) {
      if (!wanted.includes(page)) {
        controller.abort();
        inflight.current.delete(page);
      }
    }
    const todo = wanted.filter((page) => !cache.has(page) && !inflight.current.has(page));
    if (!todo.length) return;
    const load = (page: number) => {
      if (inflight.current.has(page)) return;
      const controller = new AbortController();
      const mine = epochRef.current;
      inflight.current.set(page, controller);
      client
        .getRows(
          { offset: page * PAGE_SIZE, limit: PAGE_SIZE, only: query.only, field: query.field, code: query.code, search: query.search },
          controller.signal,
        )
        .then(
          (result) => {
            // an answer to a question we no longer ask: another filter, or the data changed since
            if (mine !== epochRef.current) return;
            inflight.current.delete(page);
            const edits = unconfirmed.current;
            cache.set(
              page,
              edits.size === 0
                ? result.rows
                : result.rows.map((row) => {
                    const mine = edits.get(row.row);
                    return mine ? { ...row, values: { ...row.values, ...mine } } : row;
                  }),
            );
            setTotal(result.total);
            setError(null);
            rerender();
            onPageRef.current(result);
          },
          (reason: unknown) => {
            if (isAbort(reason) || mine !== epochRef.current) return;
            inflight.current.delete(page);
            setError(reason);
            onFailureRef.current?.(reason);
          },
        );
    };
    const timer = setTimeout(() => todo.forEach(load), total === null ? 0 : 60);
    return () => clearTimeout(timer);
    // `query` is covered by queryKey; `total` only picks the delay
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cache, client, queryKey, epoch, firstPage, lastPage]);

  // the grid's own height decides how many rows fit
  useEffect(() => {
    const element = scrollerRef.current;
    if (!element) return;
    const measure = () => setHeight(element.clientHeight || 480);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const scrollToRow = useCallback(
    (row: number) => {
      const element = scrollerRef.current;
      if (!element) return;
      const top = Math.min(Math.max(0, row), maxTopRow(count, ROW_HEIGHT, viewport));
      const target = Math.round(scroller.scrollTopFor(top));
      expectedScrollTop.current = target;
      element.scrollTop = target;
      setView({ scrollTop: target, topRow: scroller.scaled ? top : target / ROW_HEIGHT });
    },
    [count, scroller, viewport],
  );

  function onScroll() {
    const element = scrollerRef.current;
    if (!element) return;
    const scrollTop = element.scrollTop;
    setView((previous) => {
      // when scaled, a scroll we caused ourselves must not be mapped back: one pixel is several rows
      const ours = scroller.scaled && Math.abs(scrollTop - expectedScrollTop.current) < 2;
      const topRow = ours ? previous.topRow : scroller.rowAt(scrollTop);
      if (!ours) expectedScrollTop.current = scrollTop;
      return previous.scrollTop === scrollTop && previous.topRow === topRow ? previous : { scrollTop, topRow };
    });
  }

  // when scaled, the wheel moves by rows rather than by scrollbar pixels, so it stays smooth
  const topRowRef = useRef(0);
  topRowRef.current = view.topRow;
  useEffect(() => {
    const element = scrollerRef.current;
    if (!element || !scroller.scaled) return;
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || Math.abs(event.deltaY) < Math.abs(event.deltaX)) return;
      event.preventDefault();
      const pixels = event.deltaMode === 1 ? event.deltaY * ROW_HEIGHT : event.deltaMode === 2 ? event.deltaY * viewport : event.deltaY;
      scrollToRow(topRowRef.current + pixels / ROW_HEIGHT);
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [scroller, scrollToRow, viewport]);

  // move keyboard focus to the active cell once it is rendered
  useEffect(() => {
    if (!focusPending.current || !active || editingRef.current) return;
    const root = scrollerRef.current;
    const cell = root?.querySelector<HTMLElement>(`[data-r="${active.index}"][data-c="${active.col}"]`);
    if (!root || !cell) return;
    focusPending.current = false;
    cell.focus({ preventScroll: true });
    const left = cell.offsetLeft;
    const right = left + cell.offsetWidth;
    if (left - NUMBER_WIDTH < root.scrollLeft) root.scrollLeft = left - NUMBER_WIDTH;
    else if (right > root.scrollLeft + root.clientWidth) root.scrollLeft = right - root.clientWidth;
  });

  function moveTo(index: number, col: number) {
    if (count === 0) return;
    const next = { index: Math.min(Math.max(0, index), count - 1), col: Math.min(Math.max(0, col), fields.length - 1) };
    const top = Math.min(view.topRow, maxTopRow(count, ROW_HEIGHT, viewport));
    if (next.index < Math.ceil(top)) scrollToRow(next.index);
    else if (next.index >= Math.floor(top) + visibleRows) scrollToRow(next.index - visibleRows + 1);
    focusPending.current = true;
    setActive(next);
  }

  function startEdit(index: number, col: number) {
    const row = cache.get(index);
    const field = fields[col];
    if (!row || !field) return;
    setActive({ index, col });
    if (readOnly) return;
    const original = row.values[field.key] ?? "";
    selectPending.current = true;
    setEditing({ index, col, rowId: row.row, original, value: original });
  }

  /** Close the editor. The edit goes by the row's id, so it is right even if the row has moved in the list. */
  function finishEdit(save: boolean, refocus: boolean, override?: string) {
    const current = editingRef.current;
    if (!current) return;
    setEditing(null);
    const field = fields[current.col];
    const value = override ?? current.value;
    if (save && field && value !== current.original) {
      const next = value === "" ? null : value;
      unconfirmed.current.set(current.rowId, { ...unconfirmed.current.get(current.rowId), [field.key]: next });
      cache.patch(
        (candidate) => candidate.row === current.rowId,
        (candidate) => ({ ...candidate, values: { ...candidate.values, [field.key]: next } }),
      );
      onEditRef.current(current.rowId, field.key, next);
    }
    if (refocus) {
      focusPending.current = true;
      setActive({ index: current.index, col: current.col });
    }
    rerender();
  }

  // The editor is drawn inside its row. When that row is no longer where the editor thinks it
  // is, the input is gone without a blur and the grid would stay "editing" for good, deaf to
  // the keyboard. Follow the row if a refresh moved it; otherwise close the edit as a blur does.
  useEffect(() => {
    const current = editingRef.current;
    if (!current) return;
    if (readOnly) return finishEdit(true, false);
    const here = cache.get(current.index);
    const drawn = (index: number) => index >= win.start && index < win.end;
    if (here?.row === current.rowId) {
      if (!drawn(current.index)) finishEdit(true, false); // scrolled out of the rendered window
      return;
    }
    const moved = cache.find((row) => row.row === current.rowId);
    if (moved !== -1 && drawn(moved)) {
      setEditing({ ...current, index: moved });
      setActive({ index: moved, col: current.col });
    } else {
      finishEdit(true, false);
    }
  });

  const impl = useRef<Actions | null>(null);
  impl.current = {
    activate: (index, col) => setActive((now) => (now && now.index === index && now.col === col ? now : { index, col })),
    startEdit,
    changeEdit: (value) => {
      const current = editingRef.current;
      if (current) setEditing({ ...current, value });
    },
    finishEdit,
    takeSelect: () => {
      const wanted = selectPending.current;
      selectPending.current = false;
      return wanted;
    },
  };
  const actions = useMemo<Actions>(
    () => ({
      activate: (index, col) => impl.current?.activate(index, col),
      startEdit: (index, col) => impl.current?.startEdit(index, col),
      changeEdit: (value) => impl.current?.changeEdit(value),
      finishEdit: (save, refocus, override) => impl.current?.finishEdit(save, refocus, override),
      takeSelect: () => impl.current?.takeSelect() ?? false,
    }),
    [],
  );

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (editingRef.current || !active || event.altKey) return;
    const { index, col } = active;
    const jump = event.ctrlKey || event.metaKey;
    switch (event.key) {
      case "ArrowDown":
        moveTo(jump ? count - 1 : index + 1, col);
        break;
      case "ArrowUp":
        moveTo(jump ? 0 : index - 1, col);
        break;
      case "ArrowRight":
        moveTo(index, jump ? fields.length - 1 : col + 1);
        break;
      case "ArrowLeft":
        moveTo(index, jump ? 0 : col - 1);
        break;
      case "PageDown":
        moveTo(index + visibleRows, col);
        break;
      case "PageUp":
        moveTo(index - visibleRows, col);
        break;
      case "Home":
        moveTo(jump ? 0 : index, 0);
        break;
      case "End":
        moveTo(jump ? count - 1 : index, fields.length - 1);
        break;
      case "Enter":
      case "F2":
        startEdit(index, col);
        break;
      default:
        return;
    }
    event.preventDefault();
  }

  const columns = `${NUMBER_WIDTH}px repeat(${fields.length}, minmax(${COLUMN_WIDTH}px, 1fr))`;
  const minWidth = NUMBER_WIDTH + fields.length * COLUMN_WIDTH;
  const activeRendered = active !== null && active.index >= win.start && active.index < win.end;
  const tabStop: Position = activeRendered && active ? active : { index: win.firstVisible, col: 0 };
  const bodyHeight = total === null ? SKELETON_ROWS * ROW_HEIGHT : count === 0 ? 0 : scroller.height;

  const rows = [];
  if (total === null) {
    for (let index = 0; index < SKELETON_ROWS; index++) rows.push(<SkeletonRow key={index} columns={columns} fields={fields.length} />);
  } else {
    for (let index = win.start; index < win.end; index++) {
      const row = cache.get(index);
      if (!row) {
        rows.push(<SkeletonRow key={index} columns={columns} fields={fields.length} />);
        continue;
      }
      rows.push(
        <GridRow
          key={index}
          row={row}
          index={index}
          columns={columns}
          fields={fields}
          baseId={baseId}
          t={t}
          activeCol={active !== null && active.index === index ? active.col : -1}
          tabCol={tabStop.index === index ? tabStop.col : -1}
          editing={editing !== null && editing.index === index && editing.rowId === row.row ? editing : null}
          flipUp={index - win.firstVisible > visibleRows / 2 && index > 1}
          actions={actions}
        />,
      );
    }
  }

  return (
    <div className="rp-grid-wrap">
      <p id={helpId} className="rp-visually-hidden">
        {t("review.gridHelp")}
      </p>
      <div
        ref={scrollerRef}
        className="rp-grid"
        role="grid"
        aria-label={t("review.grid")}
        aria-describedby={helpId}
        aria-rowcount={count + 1}
        aria-colcount={fields.length + 1}
        aria-busy={total === null}
        aria-readonly={readOnly || undefined}
        onScroll={onScroll}
        onKeyDown={onKeyDown}
      >
        <div className="rp-grid-inner" role="none" style={{ minWidth }}>
          <div role="rowgroup" className="rp-grid-headgroup">
            <div role="row" aria-rowindex={1} className="rp-grid-head" style={{ gridTemplateColumns: columns }}>
              <div role="columnheader" aria-colindex={1} className="rp-cell rp-cell-num">
                {t("review.rowNumber")}
              </div>
              {fields.map((field, col) => (
                <div key={field.key} role="columnheader" aria-colindex={col + 2} className="rp-cell" title={inline(fieldLabel(field), 200)}>
                  <span className="rp-cell-text">
                    {fieldLabel(field)}
                    {field.required && (
                      <span className="rp-required" aria-hidden="true">
                        *
                      </span>
                    )}
                  </span>
                </div>
              ))}
            </div>
          </div>
          <div role="rowgroup" className="rp-grid-body" style={{ height: bodyHeight }}>
            <div role="none" className="rp-grid-window" style={{ transform: `translateY(${total === null ? 0 : win.offset}px)` }}>
              {rows}
            </div>
          </div>
        </div>
        {total === 0 && !error && <p className="rp-grid-empty">{t("review.noRows")}</p>}
      </div>
      {error !== null && (
        <div className="rp-grid-error">
          <ErrorBanner
            error={error}
            t={t}
            onRetry={() => {
              setError(null);
              restart();
            }}
          />
        </div>
      )}
      {fields.map((field, col) =>
        field.choices?.length ? (
          <datalist key={field.key} id={`${baseId}-dl-${col}`}>
            {field.choices.map((choice) => (
              <option key={choice.value} value={choice.value} label={choice.label} />
            ))}
          </datalist>
        ) : null,
      )}
    </div>
  );
});

interface RowProps {
  row: Row;
  /** Position in the filtered list. */
  index: number;
  columns: string;
  fields: SchemaField[];
  baseId: string;
  t: Translator;
  /** The column of the active cell when it is in this row, otherwise -1. */
  activeCol: number;
  /** The column of the cell that Tab lands on when it is in this row, otherwise -1. */
  tabCol: number;
  /** The edit in progress when it is in this row. */
  editing: Editing | null;
  /** Open issue messages above the cell rather than below (lower half of the viewport). */
  flipUp: boolean;
  actions: Actions;
}

/** One row of the grid. Memoized: scrolling and typing in another row leave it alone. */
const GridRow = memo(function GridRow({ row, index, columns, fields, baseId, t, activeCol, tabCol, editing, flipUp, actions }: RowProps) {
  const hasIssues = Object.keys(row.issues).length > 0;
  return (
    <div role="row" aria-rowindex={index + 2} className={`rp-row${hasIssues ? " rp-row-invalid" : ""}`} style={{ gridTemplateColumns: columns }}>
      <div role="rowheader" aria-colindex={1} className="rp-cell rp-cell-num">
        {row.number}
      </div>
      {fields.map((field, col) => {
        const issue = row.issues[field.key];
        const value = row.values[field.key];
        const messageId = issue ? `${baseId}-m-${index}-${col}` : undefined;
        const isEditing = editing !== null && editing.col === col;
        const isActive = activeCol === col;
        const edge = col === fields.length - 1 && fields.length > 1 ? " rp-cell-msg-end" : "";
        const message = issue && (
          <span id={messageId} role="tooltip" className={`rp-cell-msg${flipUp ? " rp-cell-msg-up" : ""}${edge}${isEditing ? " rp-cell-msg-open" : ""}`}>
            {issue.message}
            {isEditing && issue.suggestion && (
              <button
                type="button"
                className="rp-btn rp-btn-small"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => actions.finishEdit(true, true, issue.suggestion)}
              >
                {t("review.useSuggestion", { value: inline(issue.suggestion, 60) })}
              </button>
            )}
          </span>
        );
        if (isEditing) {
          return (
            <div key={field.key} role="gridcell" aria-colindex={col + 2} className={`rp-cell rp-cell-editing${issue ? " rp-cell-invalid" : ""}`}>
              <input
                className="rp-cell-input"
                autoFocus
                value={editing.value}
                list={field.choices?.length ? `${baseId}-dl-${col}` : undefined}
                aria-label={t("review.editing", { field: inline(fieldLabel(field)), row: row.number })}
                aria-invalid={issue ? true : undefined}
                aria-describedby={messageId}
                onFocus={(event) => {
                  if (actions.takeSelect()) event.target.select();
                }}
                onChange={(event) => actions.changeEdit(event.target.value)}
                onBlur={() => actions.finishEdit(true, false)}
                onKeyDown={(event) => {
                  // keys typed in the editor are the editor's: the grid must not also act on them
                  event.stopPropagation();
                  if (event.key === "Enter") {
                    event.preventDefault();
                    actions.finishEdit(true, true);
                  } else if (event.key === "Escape") {
                    event.preventDefault();
                    actions.finishEdit(false, true);
                  }
                }}
              />
              {message}
            </div>
          );
        }
        return (
          <div
            key={field.key}
            role="gridcell"
            aria-colindex={col + 2}
            tabIndex={tabCol === col ? 0 : -1}
            data-r={index}
            data-c={col}
            className={`rp-cell${issue ? " rp-cell-invalid" : ""}${isActive ? " rp-cell-active" : ""}`}
            aria-invalid={issue ? true : undefined}
            aria-describedby={messageId}
            title={!issue && value && value.length > LONG_VALUE ? inline(value, 600) : undefined}
            onFocus={() => {
              if (!isActive) actions.activate(index, col);
            }}
            onClick={() => actions.startEdit(index, col)}
          >
            <span className="rp-cell-text">{value ?? ""}</span>
            {message}
          </div>
        );
      })}
    </div>
  );
});

const SkeletonRow = memo(function SkeletonRow({ columns, fields }: { columns: string; fields: number }) {
  return (
    <div className="rp-row rp-row-skeleton" aria-hidden="true" style={{ gridTemplateColumns: columns }}>
      <div className="rp-cell rp-cell-num">
        <span className="rp-skeleton" style={{ width: 28 }} />
      </div>
      {Array.from({ length: fields }, (_, index) => (
        <div key={index} className="rp-cell">
          <span className="rp-skeleton" style={{ width: `${45 + ((index * 37) % 40)}%` }} />
        </div>
      ))}
    </div>
  );
});
