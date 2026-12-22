// Плашки статусов (ADR 0059): чистые таблицы «состояние → тон и фигура». Без React и без текстов:
// тексты берутся из словаря там, где плашка показывается.
import type { Shop } from "@/api/types";
import type { CheckTone } from "./product-view";

export type BadgeTone = "success" | "info" | "warn" | "danger" | "neutral";
export type BadgeShape = "disc" | "ring" | "square" | "dash" | "triangle" | "diamond";
export type WriteStatus = "applied" | "pending" | "unconfirmed" | "failed" | "skipped";
export type ModeStatus = "off" | "dry_run" | "live" | "paused";
export type BadgeStatus = `write-${WriteStatus}` | `check-${CheckTone}` | `mode-${ModeStatus}`;

/**
 * Фигура значит одно и то же во всех группах: круг — работает или обычное состояние, кольцо —
 * ожидание или режим без записи, квадрат — ошибка, чёрточка — выключено или не отправлено,
 * треугольник — предупреждение, ромб — первое место. Внутри группы фигуры не повторяются.
 */
export const BADGE_LOOK: Record<BadgeStatus, { tone: BadgeTone; shape: BadgeShape }> = {
  "write-applied": { tone: "success", shape: "disc" },
  "write-pending": { tone: "info", shape: "ring" },
  "write-unconfirmed": { tone: "warn", shape: "triangle" },
  "write-failed": { tone: "danger", shape: "square" },
  "write-skipped": { tone: "neutral", shape: "dash" },
  "check-first": { tone: "info", shape: "diamond" },
  "check-pending": { tone: "neutral", shape: "ring" },
  "check-nobounds": { tone: "warn", shape: "triangle" },
  "check-notsent": { tone: "warn", shape: "dash" },
  "check-problem": { tone: "danger", shape: "square" },
  "check-neutral": { tone: "neutral", shape: "disc" },
  "mode-off": { tone: "neutral", shape: "dash" },
  "mode-dry_run": { tone: "warn", shape: "ring" },
  "mode-live": { tone: "success", shape: "disc" },
  "mode-paused": { tone: "warn", shape: "triangle" },
};

/** Бот включён, но стоит: магазин не подключён к Kaspi (ждём код, нужен вход). */
export function isBotPaused(shop: Shop): boolean {
  return shop.bot_mode !== "off" && shop.connection_state !== "connected";
}

export const BADGE_TONES: readonly BadgeTone[] = ["success", "info", "warn", "danger", "neutral"];

/** Код результата записи цены в журнале; незнакомый код — «пропуск». */
export function resultStatus(result: string): WriteStatus {
  if (result === "applied" || result === "unconfirmed" || result === "failed") return result;
  return "skipped";
}

/** Статус ожидающей записи; незнакомый код — «ждёт». */
export function pendingStatus(status: string): WriteStatus {
  if (status === "confirmed") return "applied";
  if (status === "expired") return "unconfirmed";
  return "pending";
}
