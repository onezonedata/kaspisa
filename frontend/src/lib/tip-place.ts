// Выбор места для пузыря подсказки в строке таблицы: чистые функции без DOM, только числа по осям X и Y.

/** Отрезок по горизонтали: левая и правая границы в пикселях окна. */
export interface Span {
  left: number;
  right: number;
}

/** Прямоугольник элемента в пикселях окна. */
export interface Box extends Span {
  top: number;
  bottom: number;
}

/** Пояс по высоте: верх и низ в пикселях окна. */
export interface Band {
  top: number;
  bottom: number;
}

export type Side = "left" | "right";

export interface StripPick {
  strip: Span;
  side: Side;
}

/**
 * Свободные полосы: область без занятых отрезков, каждый из которых расширен на `gap` с обеих сторон.
 * Полосы нулевой и отрицательной ширины отброшены, порядок — слева направо.
 */
export function freeStrips(area: Span, blocked: readonly Span[], gap: number): Span[] {
  const wide = blocked
    .map((b) => ({ left: b.left - gap, right: b.right + gap }))
    .sort((a, b) => a.left - b.left);
  const strips: Span[] = [];
  let cursor = area.left;
  for (const b of wide) {
    const end = Math.min(b.left, area.right);
    if (end > cursor) strips.push({ left: cursor, right: end });
    cursor = Math.max(cursor, b.right);
  }
  if (area.right > cursor) strips.push({ left: cursor, right: area.right });
  return strips;
}

/**
 * Ближайшая к кнопке полоса шириной не меньше `minWidth`; при равном расстоянии — левая.
 * `side` — с какой стороны от кнопки лежит полоса. Нет подходящей — `null`.
 */
export function pickStrip(strips: readonly Span[], trigger: Span, minWidth: number): StripPick | null {
  let best: (StripPick & { distance: number }) | null = null;
  for (const strip of strips) {
    if (strip.right - strip.left < minWidth) continue;
    const side: Side = strip.right <= trigger.left ? "left" : "right";
    // Полоса над или под кнопкой может перекрывать её по X: расстояние тогда 0.
    const distance = Math.max(0, strip.left - trigger.right, trigger.left - strip.right);
    if (best === null || distance < best.distance) best = { strip, side, distance };
  }
  return best === null ? null : { strip: best.strip, side: best.side };
}

/**
 * Отрезки по X тех прямоугольников, что пересекают пояс по высоте (строго: касание границы не мешает).
 * Прямоугольники нулевой ширины отброшены, порядок как на входе.
 */
export function inBand(boxes: readonly Box[], band: Band): Span[] {
  return boxes
    .filter((b) => b.right - b.left > 0 && b.top < band.bottom && b.bottom > band.top)
    .map((b) => ({ left: b.left, right: b.right }));
}

/** Пояс сбоку от кнопки: верх по кнопке, но не выше `topLimit` и не ниже `bottomLimit`. */
export function sideBand(triggerTop: number, h: number, topLimit: number, bottomLimit: number): Band {
  const top = Math.max(topLimit, Math.min(triggerTop, bottomLimit - h));
  return { top, bottom: top + h };
}

/**
 * Левый край и ширина пузыря над или под кнопкой в выбранной полосе: от левого края кнопки,
 * но не выходя из полосы; ширина не больше полосы.
 */
export function nearX(strip: Span, trigger: Span, width: number): { left: number; width: number } {
  const w = Math.min(width, strip.right - strip.left);
  return { left: Math.min(Math.max(trigger.left, strip.left), strip.right - w), width: w };
}

/**
 * Левый край и ширина пузыря в выбранной полосе: ширина не больше полосы;
 * в левой полосе пузырь прижат к кнопке (правым краем), в правой — левым.
 */
export function stripX(pick: StripPick, width: number): { left: number; width: number } {
  const w = Math.min(width, pick.strip.right - pick.strip.left);
  return { left: pick.side === "left" ? pick.strip.right - w : pick.strip.left, width: w };
}
