import { describe, expect, it } from "vitest";

import {
  DEFAULT_PREFS,
  MOVABLE,
  PINNED,
  moveColumn,
  parseColumnPrefs,
  toggleColumn,
  visibleColumns,
  type ColumnPrefs,
} from "./columns";

const DEFAULT_ORDER = [
  "track",
  "min",
  "max",
  "step",
  "price",
  "position",
  "competitors",
  "firstPrice",
  "check",
  "priceRead",
  "problems",
];

describe("parseColumnPrefs (Т33, ADR 0052)", () => {
  it("порядок по умолчанию — подвижные столбцы в порядке таблицы", () => {
    expect([...MOVABLE]).toEqual(DEFAULT_ORDER);
    expect([...PINNED]).toEqual(["select", "product"]);
    expect(DEFAULT_PREFS).toEqual({ order: DEFAULT_ORDER, hidden: [] });
  });

  it.each([["null", null], ["не JSON", "не json"], ["массив", "[1,2]"], ["null в JSON", "null"]])(
    "%s — настройка по умолчанию",
    (_name, raw) => {
      expect(parseColumnPrefs(raw)).toEqual(DEFAULT_PREFS);
    },
  );

  it("известные ключи идут первыми, недостающие дописываются в порядке по умолчанию", () => {
    const prefs = parseColumnPrefs('{"order":["price","track"],"hidden":["step"]}');
    expect(prefs.order).toEqual([
      "price",
      "track",
      "min",
      "max",
      "step",
      "position",
      "competitors",
      "firstPrice",
      "check",
      "priceRead",
      "problems",
    ]);
    expect(prefs.hidden).toEqual(["step"]);
  });

  it("устаревшие, закреплённые и повторяющиеся ключи отбрасываются", () => {
    const prefs = parseColumnPrefs(
      '{"order":["sku","select","price","price"],"hidden":["sku","product","check","check"]}',
    );
    expect(prefs.order).toEqual([
      "price",
      "track",
      "min",
      "max",
      "step",
      "position",
      "competitors",
      "firstPrice",
      "check",
      "priceRead",
      "problems",
    ]);
    expect(prefs.hidden).toEqual(["check"]);
  });

  it("поля неверного вида — по умолчанию", () => {
    expect(parseColumnPrefs('{"order":"x","hidden":7}')).toEqual(DEFAULT_PREFS);
  });

  it("результат не делит массивы с DEFAULT_PREFS", () => {
    const prefs = parseColumnPrefs(null);
    expect(prefs.order).not.toBe(DEFAULT_PREFS.order);
    expect(prefs.hidden).not.toBe(DEFAULT_PREFS.hidden);
  });
});

describe("moveColumn, toggleColumn, visibleColumns (Т34, ADR 0052)", () => {
  const frozen = (p: ColumnPrefs): ColumnPrefs => JSON.parse(JSON.stringify(p)) as ColumnPrefs;

  it("moveColumn(-1) меняет с соседом слева, аргумент не меняется", () => {
    const before = frozen(DEFAULT_PREFS);
    const next = moveColumn(DEFAULT_PREFS, "min", -1);
    expect(next.order.slice(0, 3)).toEqual(["min", "track", "max"]);
    expect(next.order).toHaveLength(MOVABLE.length);
    expect(DEFAULT_PREFS).toEqual(before);
  });

  it("moveColumn(+1) меняет с соседом справа", () => {
    expect(moveColumn(DEFAULT_PREFS, "track", 1).order.slice(0, 3)).toEqual(["min", "track", "max"]);
  });

  it("на краю результат равен аргументу", () => {
    expect(moveColumn(DEFAULT_PREFS, "track", -1)).toBe(DEFAULT_PREFS);
    expect(moveColumn(DEFAULT_PREFS, "problems", 1)).toBe(DEFAULT_PREFS);
  });

  it("toggleColumn добавляет и убирает ключ в hidden, order не меняется", () => {
    const before = frozen(DEFAULT_PREFS);
    const hidden = toggleColumn(DEFAULT_PREFS, "step");
    expect(hidden.hidden).toEqual(["step"]);
    expect(hidden.order).toEqual(DEFAULT_PREFS.order);
    expect(toggleColumn(hidden, "step").hidden).toEqual([]);
    expect(DEFAULT_PREFS).toEqual(before);
  });

  it("visibleColumns: закреплённые первыми, скрытые убраны", () => {
    expect(visibleColumns(DEFAULT_PREFS)).toEqual(["select", "product", ...DEFAULT_ORDER]);
    const noTrack = visibleColumns(toggleColumn(DEFAULT_PREFS, "track"));
    expect(noTrack.slice(0, 3)).toEqual(["select", "product", "min"]);
    expect(noTrack).toHaveLength(12);
  });
});
