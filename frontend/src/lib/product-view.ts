// Показ полей товара: цены и позиция видны у любого товара, где значения есть (ADR 0033).
import type { Product } from "@/api/types";
import { codeText, fill, refusalText, skipReasonText, t } from "@/i18n";
import { DEFAULT_CITY_ID } from "./cities";
import { formatDateTime, formatPrice } from "./format";
import { pendingStatus } from "./status-badge";

const DASH = "—";

/** Цена из столбцов, которые API отдаёт как есть: нет значения — прочерк. */
export function priceText(value: number | null): string {
  return value !== null ? formatPrice(value) : DASH;
}

/** Число (конкуренты) с тем же правилом. */
export function countText(value: number | null): string {
  return value !== null ? String(value) : DASH;
}

/** Позиция: номер строки своего магазина в ответе Kaspi или «20+», если его нет среди прочитанных (ADR 0048). */
export function trackedPosition(product: Product): string {
  if (product.position !== null) return String(product.position);
  if (product.position_over !== null) return `${product.position_over}+`;
  return DASH;
}

/**
 * Место, за которое борется бот (ADR 0043). Нет места (старые решения, исходы без места) — null.
 * Причина не нужна: место задаёт бэкенд.
 */
export function placeText(place: number | null): string | null {
  if (place === null) return null;
  if (place <= 1) return t.ui.placeFirst;
  if (place === 2) return t.ui.placeAfterOne;
  return fill(t.ui.placeAfterMany, { k: place, last: place - 1 });
}

/**
 * Состояние проверки отслеживаемого товара: нет границ, пропуск, последнее решение бота
 * или «ожидает проверки». Не отслеживается — null.
 */
export function checkNotice(product: Product): string | null {
  if (!product.tracked) return null;
  const unbounded = product.min_price === null || product.max_price === null;
  if (product.skip_reason !== null) return skipReasonText(product.skip_reason);
  // Без границ допустима только причина «границы не заданы»; остальные решения устарели.
  if (unbounded && product.decision_reason !== "bounds_missing") return t.ui.noBounds;
  if (product.decision_reason === null) return t.ui.awaitingCheck;
  const place = placeText(product.decision_place);
  const reasonText = codeText(t.reason, product.decision_reason);
  const reason = place === null ? reasonText : `${reasonText}, ${place}`;
  const target = product.decision_target_price;
  if (product.decision_write === null) {
    const text = fill(t.ui.decisionNoChange, { reason });
    return target === null ? text : text + fill(t.ui.decisionTarget, { price: formatPrice(target) });
  }
  return fill(t.ui.decisionWrite, {
    price: target === null ? DASH : formatPrice(target),
    reason,
    write: codeText(t.write, product.decision_write),
  });
}

/** Коды записи, при которых цена не отправлена по серьёзной причине (тон «не отправлено»). */
export const WARN_WRITES: readonly string[] = [
  "bounds",
  "listing_missing",
  "own_price_unknown",
  "price_changed",
  "not_tracked",
  "not_connected",
  "halted",
  "bot_disabled",
  "not_live",
  "quota",
];
/** Коды записи, при которых бот повторит попытку или выяснит итог. */
export const RETRY_WRITES: readonly string[] = ["not_sent", "limiter_busy", "lease_lost", "hold", "unknown"];
/** Благополучные исходы (кроме «записи не было», она — null). */
export const OK_WRITES: readonly string[] = ["sent", "dry_run", "same_price"];

export type CheckTone = "first" | "pending" | "nobounds" | "notsent" | "problem" | "neutral";

/**
 * Смысловой цвет ячейки «Проверка»; порядок правил — первое сработавшее.
 * Не отслеживается — null (ячейка пуста, как у checkNotice). Первое место перекрывает только
 * благополучный исход: отказ, «не отправлено» и ожидание повтора важнее него.
 */
export function checkTone(product: Product): CheckTone | null {
  if (!product.tracked) return null;
  if (product.skip_reason !== null) return "problem";
  if (product.min_price === null || product.max_price === null) return "nobounds";
  if (product.decision_reason === null) return "pending";
  const write = product.decision_write;
  if (write === "refused") return "problem";
  if (write !== null && !OK_WRITES.includes(write)) {
    return RETRY_WRITES.includes(write) ? "pending" : "notsent";
  }
  if (product.position === 1) return "first";
  return "neutral";
}

export type CheckShortKind =
  | "skipped"
  | "noBounds"
  | "awaiting"
  | "refused"
  | "notSent"
  | "retry"
  | "unknown"
  | "first"
  | "noChange"
  | "samePrice"
  | "sent"
  | "dryRun";

export interface CheckSummary {
  kind: CheckShortKind;
  tone: CheckTone;
  text: string;
  /** Цель решения; нет цели или нет решения — null. */
  price: number | null;
}

/** Вид итога и его слово в словаре для отслеживаемого товара; тон и порядок правил — как у checkTone. */
function summaryKind(product: Product): CheckShortKind {
  if (product.skip_reason !== null) return "skipped";
  if (product.min_price === null || product.max_price === null) return "noBounds";
  if (product.decision_reason === null) return "awaiting";
  const write = product.decision_write;
  if (write === "refused") return "refused";
  if (write !== null && !OK_WRITES.includes(write)) {
    if (write === "unknown") return "unknown";
    return RETRY_WRITES.includes(write) ? "retry" : "notSent";
  }
  if (product.position === 1) return "first";
  if (write === "same_price") return "samePrice";
  if (write === "sent") return "sent";
  if (write === "dry_run") return "dryRun";
  return "noChange";
}

const NO_PRICE: readonly CheckShortKind[] = ["skipped", "noBounds", "awaiting"];

/**
 * Короткий итог «Проверки» для строки таблицы; полный текст — `checkNotice`. Не отслеживается — null.
 */
export function checkSummary(product: Product): CheckSummary | null {
  const tone = checkTone(product);
  if (tone === null) return null;
  const kind = summaryKind(product);
  return {
    kind,
    tone,
    text: kind === "noBounds" ? t.ui.noBoundsShort : t.checkShort[kind],
    price: NO_PRICE.includes(kind) ? null : product.decision_target_price,
  };
}

export interface ProblemSummary {
  /** Текст плашки: причина отказа без пометки о повторе. */
  short: string;
  /** Полный текст для подсказки: с пометкой о повторе, если она есть. */
  full: string;
}

/** Плашка «Проблем»: у товара не больше одного кода отказа; нет отказа — null. */
export function problemSummary(product: Product): ProblemSummary | null {
  const code = product.refusal_reason;
  if (code === null) return null;
  const permanent = "permanent:";
  const base = code.startsWith(permanent) ? code.slice(permanent.length) : code;
  return { short: codeText(t.refusal, base), full: refusalText(code) };
}

/**
 * «Последняя проверка …»: время пропуска или последней проверки; нет времени — null.
 * У не отслеживаемого товара пропуск устарел — берётся только время проверки (бот или кнопка).
 */
export function lastCheckText(product: Product): string | null {
  const skipped = product.tracked && product.skip_reason !== null;
  const at = skipped ? (product.skipped_at ?? product.last_checked_at) : product.last_checked_at;
  return at === null ? null : fill(t.ui.lastCheck, { time: formatDateTime(at) });
}

/**
 * Адрес товара на сайте Kaspi. Город — город сверки магазина; не задан — Астана, как у бота (ADR 0032, ADR 0052).
 */
export function kaspiProductUrl(masterSku: string, cityId: string | null): string {
  return `https://kaspi.kz/shop/p/-${encodeURIComponent(masterSku)}/?c=${encodeURIComponent(cityId || DEFAULT_CITY_ID)}`;
}

/** Есть отправленная цена, которую Kaspi ещё не подтвердил (статусы sending, receipt, unknown). */
export function hasOpenWrite(product: Product): boolean {
  return product.pending_write !== null && pendingStatus(product.pending_write.status) === "pending";
}

/**
 * Страница списка не отдаёт `pending_write`: открытая запись угадывается по решению бота
 * «цена отправлена, следующей проверки ещё не было» (ADR 0061, Н16). Часы клиента не участвуют.
 */
export function mayHaveOpenWrite(product: Product): boolean {
  return hasOpenWrite(product) || product.decision_write === "sent" || product.decision_write === "unknown";
}

/** Граница цены: не задана — прочерк. */
export function boundPrice(value: number | null): string {
  return value === null ? DASH : formatPrice(value);
}
