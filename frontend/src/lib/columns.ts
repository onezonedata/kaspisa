// Порядок и видимость столбцов таблицы товаров (ADR 0052). Чистый модуль без React.
// «Выбор» и «Товар» закреплены первыми; остальные столбцы пользователь переставляет и скрывает.

export const PINNED = ["select", "product"] as const;
export const MOVABLE = [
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
] as const;

export type MovableKey = (typeof MOVABLE)[number];
export type ColumnKey = (typeof PINNED)[number] | MovableKey;

/** Инвариант: `order` — перестановка всех MOVABLE; `hidden` — подмножество MOVABLE без повторов. */
export interface ColumnPrefs {
  order: MovableKey[];
  hidden: MovableKey[];
}

export const COLUMNS_KEY = "kaspisa.columns";

export const DEFAULT_PREFS: ColumnPrefs = { order: [...MOVABLE], hidden: [] };

const isMovable = (value: unknown): value is MovableKey =>
  typeof value === "string" && (MOVABLE as readonly string[]).includes(value);

/** Известные ключи без повторов, в порядке массива; всё остальное отбрасывается. */
function knownKeys(value: unknown): MovableKey[] {
  if (!Array.isArray(value)) return [];
  const result: MovableKey[] = [];
  for (const item of value) {
    if (isMovable(item) && !result.includes(item)) result.push(item);
  }
  return result;
}

/**
 * Разбирает сохранённую настройку. Любая порча даёт настройку по умолчанию; устаревшие ключи и ключи
 * закреплённых столбцов отбрасываются, недостающие подвижные дописываются в конец.
 */
export function parseColumnPrefs(raw: string | null): ColumnPrefs {
  const fallback = (): ColumnPrefs => ({ order: [...DEFAULT_PREFS.order], hidden: [] });
  if (raw === null) return fallback();
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return fallback();
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return fallback();
  const { order, hidden } = parsed as { order?: unknown; hidden?: unknown };
  const known = knownKeys(order);
  return {
    order: [...known, ...MOVABLE.filter((key) => !known.includes(key))],
    hidden: knownKeys(hidden),
  };
}

/** Меняет столбец местами с соседом; на краю возвращает те же настройки. */
export function moveColumn(prefs: ColumnPrefs, key: MovableKey, delta: -1 | 1): ColumnPrefs {
  const from = prefs.order.indexOf(key);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= prefs.order.length) return prefs;
  const order = [...prefs.order];
  [order[from], order[to]] = [order[to], order[from]];
  return { order, hidden: prefs.hidden };
}

/** Скрывает столбец или возвращает его; порядок не меняется. */
export function toggleColumn(prefs: ColumnPrefs, key: MovableKey): ColumnPrefs {
  const hidden = prefs.hidden.includes(key)
    ? prefs.hidden.filter((k) => k !== key)
    : [...prefs.hidden, key];
  return { order: prefs.order, hidden };
}

/** Столбцы в порядке показа: закреплённые, затем видимые подвижные. */
export function visibleColumns(prefs: ColumnPrefs): ColumnKey[] {
  return [...PINNED, ...prefs.order.filter((key) => !prefs.hidden.includes(key))];
}
