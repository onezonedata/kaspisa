"use client";

import { agoText } from "@/lib/auto-refresh";
import { useNow } from "@/lib/use-now";

/**
 * «обновлено N с назад». Ширина постоянна (стиль), текст без `aria-live`: чтение вслух каждую
 * секунду мешало бы. Нет времени — пустой резерв той же ширины.
 */
export function UpdatedAgo({ at }: { at: number | null }) {
  const now = useNow();
  return (
    <span className="updated-ago">{at === null ? null : agoText(Math.floor((now - at) / 1000))}</span>
  );
}
