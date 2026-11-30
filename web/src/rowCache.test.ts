import { describe, expect, it } from "vitest";
import { createScroller, maxTopRow, RowCache, windowFor } from "./rowCache";

const page = (index: number, size = 200) => Array.from({ length: size }, (_, i) => ({ id: index * size + i, v: "x" }));

describe("RowCache", () => {
  it("finds where a row is now, preferring pages loaded since the last change", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    cache.set(0, page(0));
    cache.set(1, page(1));
    expect(cache.find((row) => row.id === 250)).toBe(250);
    expect(cache.find((row) => row.id === 999)).toBe(-1);
    // the data changed: row 250 moved up three places in the list
    cache.invalidate();
    expect(cache.find((row) => row.id === 250)).toBe(250); // the stale copy still answers
    cache.set(1, [...page(1).slice(3), ...page(2).slice(0, 3)]);
    expect(cache.find((row) => row.id === 250)).toBe(247);
    expect(cache.get(247)?.id).toBe(250);
  });

  it("serves rows by their index in the list", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    expect(cache.get(250)).toBeUndefined();
    cache.set(1, page(1));
    expect(cache.get(250)?.id).toBe(250);
    expect(cache.get(199)).toBeUndefined();
    expect(cache.pageOf(399)).toBe(1);
    expect(cache.pageOf(400)).toBe(2);
  });

  it("lists the pages a range still needs", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    expect(cache.missing(190, 410)).toEqual([0, 1, 2]);
    cache.set(1, page(1));
    expect(cache.missing(190, 410)).toEqual([0, 2]);
    expect(cache.missing(200, 400)).toEqual([]);
    expect(cache.missing(5, 5)).toEqual([]);
  });

  it("stays small: the least recently used page goes first", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200, maxPages: 3 });
    cache.set(0, page(0));
    cache.set(1, page(1));
    cache.set(2, page(2));
    cache.get(0); // touch page 0, so page 1 is now the oldest
    cache.set(3, page(3));
    expect(cache.size).toBe(3);
    expect(cache.has(1)).toBe(false);
    expect([0, 2, 3].every((p) => cache.has(p))).toBe(true);
  });

  it("after a mutation asks for everything again but keeps showing the old rows", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    cache.set(0, page(0));
    cache.invalidate();
    expect(cache.has(0)).toBe(false);
    expect(cache.missing(0, 50)).toEqual([0]);
    expect(cache.get(7)?.v).toBe("x"); // stale, but better than a blank row
    cache.set(0, page(0).map((row) => ({ ...row, v: "fresh" })));
    expect(cache.get(7)?.v).toBe("fresh");
  });

  it("forgets stale rows too when the list itself changes", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    cache.set(0, page(0));
    cache.invalidate();
    cache.reset();
    expect(cache.get(7)).toBeUndefined();
    expect(cache.size).toBe(0);
  });

  it("patches a loaded row in place for optimistic edits", () => {
    const cache = new RowCache<{ id: number; v: string }>({ pageSize: 200 });
    cache.set(0, page(0));
    const before = cache.get(4);
    expect(cache.patch((row) => row.id === 5, (row) => ({ ...row, v: "edited" }))).toBe(1);
    expect(cache.get(5)?.v).toBe("edited");
    expect(cache.get(4)).toBe(before);
    expect(cache.patch((row) => row.id === 99_999, (row) => row)).toBe(0);
  });
});

describe("windowing", () => {
  const ROW = 36;
  const VIEW = 540; // 15 rows

  it("maps pixels to rows one to one for ordinary lists", () => {
    const scroller = createScroller(1200, ROW, VIEW);
    expect(scroller.scaled).toBe(false);
    expect(scroller.height).toBe(1200 * ROW);
    expect(scroller.rowAt(360)).toBe(10);
    expect(scroller.scrollTopFor(10)).toBe(360);
    expect(scroller.scrollTopFor(5000)).toBe(1200 * ROW - VIEW); // clamped to the end
  });

  it("renders only the viewport plus overscan", () => {
    const scroller = createScroller(1200, ROW, VIEW);
    const top = scroller.rowAt(3600);
    const win = windowFor(top, 3600, VIEW, ROW, 1200, 8);
    expect(win).toMatchObject({ firstVisible: 100, lastVisible: 114, start: 92, end: 123 });
    expect(win.offset).toBe(92 * ROW);
    expect(win.end - win.start).toBeLessThan(40);
  });

  it("clamps at both ends and copes with short and empty lists", () => {
    expect(windowFor(0, 0, VIEW, ROW, 1200)).toMatchObject({ start: 0, firstVisible: 0, offset: 0 });
    const end = windowFor(99_999, 1200 * ROW - VIEW, VIEW, ROW, 1200);
    expect(end.end).toBe(1200);
    expect(end.lastVisible).toBe(1199);
    expect(windowFor(0, 0, VIEW, ROW, 3)).toMatchObject({ start: 0, end: 3, lastVisible: 2 });
    expect(windowFor(0, 0, VIEW, ROW, 0)).toEqual({ start: 0, end: 0, firstVisible: 0, lastVisible: 0, offset: 0 });
  });

  it("keeps a million rows inside a height browsers can lay out", () => {
    const total = 1_000_000;
    const scroller = createScroller(total, ROW, VIEW);
    expect(scroller.scaled).toBe(true);
    expect(scroller.height).toBeLessThanOrEqual(8_000_000);
    expect(scroller.rowAt(0)).toBe(0);
    // the bottom of the scrollbar is the last row, exactly
    const last = scroller.rowAt(scroller.height - VIEW);
    expect(last).toBeCloseTo(maxTopRow(total, ROW, VIEW), 6);
    const win = windowFor(last, scroller.height - VIEW, VIEW, ROW, total);
    expect(win.end).toBe(total);
    expect(win.lastVisible).toBe(total - 1);
    // the rendered block ends at the bottom edge of the scrolling body
    expect(win.offset + (win.end - win.start) * ROW).toBeCloseTo(scroller.height, 3);
    // and the two directions agree
    expect(scroller.rowAt(scroller.scrollTopFor(123_456))).toBeCloseTo(123_456, 6);
  });

  it("places the block by the top row when scaled, so stepping one row moves 36px", () => {
    const total = 1_000_000;
    const scroller = createScroller(total, ROW, VIEW);
    const scrollTop = Math.round(scroller.scrollTopFor(500_000));
    const a = windowFor(500_000, scrollTop, VIEW, ROW, total);
    const b = windowFor(500_001, scrollTop, VIEW, ROW, total);
    expect(a.firstVisible).toBe(500_000);
    expect(b.firstVisible).toBe(500_001);
    // row 500_001 sits one row height higher on screen in the second window
    const yOf = (win: typeof a, row: number) => win.offset + (row - win.start) * ROW - scrollTop;
    expect(yOf(a, 500_001) - yOf(b, 500_001)).toBeCloseTo(ROW, 6);
    expect(yOf(a, 500_000)).toBeCloseTo(0, 6);
  });
});
