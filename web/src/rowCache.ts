/**
 * Paging and windowing for the review grid. Nothing here touches the DOM, so it is unit-tested.
 *
 * The grid never holds more than a few pages of rows: it asks for the pages under the viewport,
 * keeps the most recently used ones, and after a change keeps showing the old rows ("stale")
 * until the fresh ones arrive, so the grid does not flash empty.
 */

export interface RowCacheOptions {
  pageSize?: number;
  /** Fresh pages kept; the least recently used go first. */
  maxPages?: number;
}

export class RowCache<T> {
  readonly pageSize: number;
  readonly maxPages: number;
  private fresh = new Map<number, T[]>();
  private stale = new Map<number, T[]>();

  constructor(options: RowCacheOptions = {}) {
    this.pageSize = options.pageSize ?? 200;
    this.maxPages = options.maxPages ?? 8;
  }

  pageOf(index: number): number {
    return Math.floor(index / this.pageSize);
  }

  /** Is the page loaded since the last invalidation? */
  has(page: number): boolean {
    return this.fresh.has(page);
  }

  /** The row at `index` of the filtered list: fresh if loaded, otherwise the stale copy, otherwise undefined. */
  get(index: number): T | undefined {
    const page = this.pageOf(index);
    const offset = index - page * this.pageSize;
    const rows = this.fresh.get(page);
    if (rows) {
      // touch: a Map iterates in insertion order, so re-inserting marks it most recently used
      this.fresh.delete(page);
      this.fresh.set(page, rows);
      return rows[offset];
    }
    return this.stale.get(page)?.[offset];
  }

  set(page: number, rows: T[]): void {
    this.fresh.delete(page);
    this.fresh.set(page, rows);
    this.stale.delete(page);
    while (this.fresh.size > this.maxPages) {
      const oldest = this.fresh.keys().next().value;
      if (oldest === undefined) break;
      this.fresh.delete(oldest);
    }
  }

  /** Pages covering rows [start, end) that still have to be fetched. */
  missing(start: number, end: number): number[] {
    const out: number[] = [];
    if (end <= start) return out;
    for (let page = this.pageOf(start); page <= this.pageOf(end - 1); page++) {
      if (!this.fresh.has(page)) out.push(page);
    }
    return out;
  }

  /** The data changed on the server: everything must be fetched again, old rows stay visible meanwhile. */
  invalidate(): void {
    for (const [page, rows] of this.fresh) this.stale.set(page, rows);
    this.fresh.clear();
    while (this.stale.size > this.maxPages) {
      const oldest = this.stale.keys().next().value;
      if (oldest === undefined) break;
      this.stale.delete(oldest);
    }
  }

  /** The list itself changed (another filter): old rows mean nothing any more. */
  reset(): void {
    this.fresh.clear();
    this.stale.clear();
  }

  /** Change loaded rows in place (an optimistic edit). Returns how many rows matched. */
  patch(match: (row: T) => boolean, change: (row: T) => T): number {
    let changed = 0;
    for (const store of [this.fresh, this.stale]) {
      for (const [page, rows] of store) {
        if (!rows.some(match)) continue;
        store.set(
          page,
          rows.map((row) => {
            if (!match(row)) return row;
            changed++;
            return change(row);
          }),
        );
      }
    }
    return changed;
  }

  /**
   * Where a row is in the list now: the index of the first loaded row that matches, or -1.
   * Fresh pages are searched before stale ones, so a row that moved is found at its new place.
   */
  find(match: (row: T) => boolean): number {
    for (const store of [this.fresh, this.stale]) {
      for (const [page, rows] of store) {
        const offset = rows.findIndex(match);
        if (offset !== -1) return page * this.pageSize + offset;
      }
    }
    return -1;
  }

  get size(): number {
    return this.fresh.size;
  }
}

/**
 * Browsers cap the height of an element (about 33 million px in Chrome, 17 million in Firefox),
 * which a million 36px rows exceeds. Past `maxHeight` the scrollbar becomes proportional: the
 * scroll position maps linearly onto the row range instead of pixel for pixel.
 */
export interface Scroller {
  /** Height to give the scrolling body, in px. */
  height: number;
  scaled: boolean;
  /** Fractional index of the row at the top of the viewport for a scroll position. */
  rowAt(scrollTop: number): number;
  /** Scroll position that puts `row` at the top of the viewport. */
  scrollTopFor(row: number): number;
}

export const MAX_SCROLL_HEIGHT = 8_000_000;

export function createScroller(
  total: number,
  rowHeight: number,
  viewportHeight: number,
  maxHeight: number = MAX_SCROLL_HEIGHT,
): Scroller {
  const natural = Math.max(0, total) * rowHeight;
  if (natural <= maxHeight) {
    const maxTop = Math.max(0, natural - viewportHeight);
    return {
      height: natural,
      scaled: false,
      rowAt: (scrollTop) => Math.min(Math.max(0, scrollTop), maxTop) / rowHeight,
      scrollTopFor: (row) => Math.min(Math.max(0, row * rowHeight), maxTop),
    };
  }
  const maxTop = Math.max(1, maxHeight - viewportHeight);
  const maxRow = Math.max(0, total - viewportHeight / rowHeight);
  return {
    height: maxHeight,
    scaled: true,
    rowAt: (scrollTop) => (Math.min(Math.max(0, scrollTop), maxTop) / maxTop) * maxRow,
    scrollTopFor: (row) => (maxRow === 0 ? 0 : (Math.min(Math.max(0, row), maxRow) / maxRow) * maxTop),
  };
}

export interface RowWindow {
  /** First rendered row (inclusive) and last (exclusive), including overscan. */
  start: number;
  end: number;
  /** First and last row actually inside the viewport. */
  firstVisible: number;
  lastVisible: number;
  /** translateY for the block of rendered rows, relative to the scrolling body. */
  offset: number;
}

/** The row that may sit at the top of the viewport at most, so the last row ends at the bottom edge. */
export function maxTopRow(total: number, rowHeight: number, viewportHeight: number): number {
  return Math.max(0, total - viewportHeight / rowHeight);
}

/**
 * Which rows to render. `topRow` (fractional) is the row at the top edge of the viewport and
 * `scrollTop` the real scroll position of the container. When the scroller is not scaled they
 * say the same thing; when it is, `topRow` is the truth and `scrollTop` only places the block.
 */
export function windowFor(
  topRow: number,
  scrollTop: number,
  viewportHeight: number,
  rowHeight: number,
  total: number,
  overscan = 8,
): RowWindow {
  if (total <= 0) return { start: 0, end: 0, firstVisible: 0, lastVisible: 0, offset: 0 };
  const top = Math.min(Math.max(0, topRow), maxTopRow(total, rowHeight, viewportHeight));
  const firstVisible = Math.min(total - 1, Math.floor(top));
  const lastVisible = Math.min(total - 1, Math.max(firstVisible, Math.ceil(top + viewportHeight / rowHeight) - 1));
  const start = Math.max(0, firstVisible - overscan);
  const end = Math.min(total, lastVisible + 1 + overscan);
  return { start, end, firstVisible, lastVisible, offset: Math.max(0, scrollTop) - (top - start) * rowHeight };
}
