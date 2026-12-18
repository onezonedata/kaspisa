"use client";

import { useSyncExternalStore } from "react";

// Один общий секундный тик на всё приложение: запускается при первом подписчике и
// останавливается, когда подписчиков не осталось. Страницы и формы из-за него не перерисовываются.
const listeners = new Set<() => void>();
let current = 0;
let timer: ReturnType<typeof setInterval> | null = null;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (timer === null) {
    current = Date.now();
    timer = setInterval(() => {
      current = Date.now();
      listeners.forEach((l) => l());
    }, 1000);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
}

const getSnapshot = () => current;
// На сервере времени нет: «обновлено…» там не показывается (данных ещё нет).
const getServerSnapshot = () => 0;

/** Текущее время в мс, обновляется раз в секунду, пока есть хотя бы один подписчик. */
export function useNow(): number {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
