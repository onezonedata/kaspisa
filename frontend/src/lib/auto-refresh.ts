"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { fill, t } from "@/i18n";

/** Период автообновления (ADR 0061, Н9). */
export const REFRESH_INTERVAL_MS = 30_000;
/** Серия не длиннее 20 срабатываний, то есть 10 минут (ADR 0061, Н27). */
export const MAX_SERIES = 20;

/** Текст «обновлено …» по числу прошедших секунд; отрицательное значение считается как 0. */
export function agoText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 5) return t.ui.updatedJustNow;
  if (s < 60) return fill(t.ui.updatedSecondsAgo, { n: s });
  if (s < 3600) return fill(t.ui.updatedMinutesAgo, { n: Math.floor(s / 60) });
  return fill(t.ui.updatedHoursAgo, { n: Math.floor(s / 3600) });
}

function subscribeVisibility(listener: () => void): () => void {
  document.addEventListener("visibilitychange", listener);
  return () => document.removeEventListener("visibilitychange", listener);
}
const isVisible = () => document.visibilityState === "visible";

/**
 * Автообновление страницы. Раз в 30 с вызывает `refresh`, если страница «активна» (есть ожидающая
 * запись), вкладка видна и в текущей серии было меньше 20 срабатываний. Если страница занята
 * (`busy`), срабатывание пропускается, следующее — через 30 с. Отсчёт идёт от последней загрузки
 * (`loadedAt`) или последнего срабатывания. Серия начинается заново, когда страница стала
 * неактивной, сменился загрузчик (`loadedAt === null`), нажато «Обновить» (`restart`) или
 * страница показана заново.
 */
export function useAutoRefresh({
  active,
  busy,
  loadedAt,
  refresh,
}: {
  active: boolean;
  busy: boolean;
  loadedAt: number | null;
  refresh: () => void;
}): { restart: () => void } {
  const visible = useSyncExternalStore(subscribeVisibility, isVisible, () => false);
  const ticks = useRef(0);
  const lastFiredAt = useRef(0);
  const refreshRef = useRef(refresh);
  // Номер перезапуска: `restart` пересоздаёт таймер, даже если `loadedAt` не изменился (ошибка).
  const [epoch, setEpoch] = useState(0);

  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  // Размонтирование и скрытие через Activity завершают серию.
  useEffect(
    () => () => {
      ticks.current = 0;
    },
    [],
  );

  useEffect(() => {
    if (!active || loadedAt === null) {
      ticks.current = 0;
      return;
    }
    if (!visible) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const schedule = () => {
      if (ticks.current >= MAX_SERIES) return;
      const last = Math.max(loadedAt, lastFiredAt.current);
      timer = setTimeout(
        () => {
          lastFiredAt.current = Date.now();
          ticks.current += 1;
          if (!busy) refreshRef.current();
          schedule();
        },
        Math.max(0, last + REFRESH_INTERVAL_MS - Date.now()),
      );
    };
    schedule();
    return () => {
      if (timer !== null) clearTimeout(timer);
    };
  }, [active, busy, loadedAt, visible, epoch]);

  const restart = useCallback(() => {
    ticks.current = 0;
    setEpoch((e) => e + 1);
  }, []);
  return { restart };
}
