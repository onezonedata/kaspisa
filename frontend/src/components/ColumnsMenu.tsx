"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { fill, t } from "@/i18n";
import { moveColumn, toggleColumn, type ColumnPrefs, type MovableKey } from "@/lib/columns";

/** Подписи подвижных столбцов — те же, что в заголовках таблицы. */
export const COLUMN_NAMES: Record<MovableKey, string> = {
  track: t.ui.colTrack,
  min: t.ui.colMin,
  max: t.ui.colMax,
  step: t.ui.colStep,
  price: t.ui.colPrice,
  position: t.ui.colPosition,
  competitors: t.ui.colCompetitors,
  firstPrice: t.ui.colFirstPrice,
  check: t.ui.colCheck,
  priceRead: t.ui.colPriceRead,
  problems: t.ui.colRefusal,
};

type Dir = "up" | "down";

/**
 * Меню «Столбцы» (ADR 0052): галочка скрывает столбец, стрелки меняют порядок. Закреплённых
 * столбцов в нём нет. Кнопки на краю не получают `disabled`, чтобы не терять фокус.
 */
export function ColumnsMenu({
  prefs,
  onChange,
  onReset,
}: {
  prefs: ColumnPrefs;
  onChange: (prefs: ColumnPrefs) => void;
  onReset: () => void;
}) {
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const summaryRef = useRef<HTMLElement>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  // После перестановки узел строки переносится, и браузер может снять с кнопки фокус: возвращаем его.
  const [focusTarget, setFocusTarget] = useState<{ key: MovableKey; dir: Dir; tick: number } | null>(
    null,
  );

  useEffect(() => {
    if (focusTarget !== null) buttons.current.get(`${focusTarget.key}:${focusTarget.dir}`)?.focus();
  }, [focusTarget]);

  function setButton(id: string, node: HTMLButtonElement | null) {
    if (node === null) buttons.current.delete(id);
    else buttons.current.set(id, node);
  }

  function move(key: MovableKey, dir: Dir) {
    const next = moveColumn(prefs, key, dir === "up" ? -1 : 1);
    if (next !== prefs) onChange(next);
    setFocusTarget((prev) => ({ key, dir, tick: (prev?.tick ?? 0) + 1 }));
  }

  function onKeyDown(event: KeyboardEvent) {
    const details = detailsRef.current;
    if (event.key !== "Escape" || details === null || !details.open) return;
    details.open = false;
    summaryRef.current?.focus();
  }

  const last = prefs.order.length - 1;
  return (
    <details className="columns-menu" ref={detailsRef} onKeyDown={onKeyDown}>
      <summary ref={summaryRef}>{t.ui.columnsMenu}</summary>
      <div className="columns-panel">
        <ul>
          {prefs.order.map((key, index) => {
            const name = COLUMN_NAMES[key];
            return (
              <li key={key}>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={!prefs.hidden.includes(key)}
                    onChange={() => onChange(toggleColumn(prefs, key))}
                  />{" "}
                  {name}
                </label>
                <button
                  type="button"
                  className="btn"
                  ref={(node) => setButton(`${key}:up`, node)}
                  aria-label={fill(t.ui.columnUp, { name })}
                  aria-disabled={index === 0 ? "true" : undefined}
                  onClick={() => move(key, "up")}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="btn"
                  ref={(node) => setButton(`${key}:down`, node)}
                  aria-label={fill(t.ui.columnDown, { name })}
                  aria-disabled={index === last ? "true" : undefined}
                  onClick={() => move(key, "down")}
                >
                  ↓
                </button>
              </li>
            );
          })}
        </ul>
        <p className="hint">{t.ui.columnsPinnedHint}</p>
        <button type="button" className="btn" onClick={onReset}>
          {t.ui.columnsReset}
        </button>
      </div>
    </details>
  );
}
