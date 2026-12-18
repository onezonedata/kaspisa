"use client";

import { useRef, useState } from "react";

import { updateShopSettings, type ApiError } from "@/api/client";
import type { BotMode, Shop } from "@/api/types";
import { t } from "@/i18n";
import { BADGE_LOOK } from "@/lib/status-badge";
import { ErrorMessage } from "./ErrorMessage";

const MODES: readonly BotMode[] = ["off", "dry_run", "live"];

type Status = "saved" | "leftLive" | null;

/**
 * Блок «Режим бота» (ADR 0061, Н1, Н21). Положение всегда равно `shop.bot_mode`, черновика нет.
 * Выбор сразу уходит отдельным запросом `{ bot_mode }` без города; «Работает» подтверждается (ADR 0024).
 * Пока страница сохраняет другой блок (`saving`), выбор игнорируется.
 */
export function BotModeSwitch({
  shop,
  onShop,
  saving,
  onSaving,
}: {
  shop: Shop;
  onShop: (shop: Shop) => void;
  saving: boolean;
  onSaving: (on: boolean) => void;
}) {
  const groupRef = useRef<HTMLDivElement>(null);
  const radios = useRef<Partial<Record<BotMode, HTMLInputElement | null>>>({});
  const [status, setStatus] = useState<Status>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [cityError, setCityError] = useState(false);
  // Выбранное положение, ответа на которое ещё нет: сегмент помечается, радиокнопка остаётся на `shop.bot_mode`.
  const [pending, setPending] = useState<BotMode | null>(null);

  const focusChecked = (mode: BotMode) => radios.current[mode]?.focus();
  const focusInGroup = () => groupRef.current?.contains(document.activeElement) ?? false;

  async function onChange(mode: BotMode) {
    const current = shop.bot_mode;
    if (saving) {
      focusChecked(current);
      return;
    }
    if (mode === current) return;
    if (mode === "live") {
      const blocked = shop.server_dry_run !== false;
      const text = blocked ? `${t.ui.liveConfirm} ${t.ui.liveConfirmServerBlocked}` : t.ui.liveConfirm;
      if (!window.confirm(text)) {
        focusChecked(current);
        return;
      }
    }
    setStatus(null);
    setError(null);
    setCityError(false);
    setPending(mode);
    onSaving(true);
    try {
      const updated = await updateShopSettings(shop.id, { bot_mode: mode });
      onShop(updated);
      setStatus(current === "live" && updated.bot_mode !== "live" ? "leftLive" : "saved");
    } catch (e) {
      const apiError = e as ApiError;
      if ((apiError.fields ?? []).includes("body.city_id")) setCityError(true);
      else setError(apiError);
      if (focusInGroup()) focusChecked(current);
    } finally {
      setPending(null);
      onSaving(false);
    }
  }

  let statusText = "";
  if (pending !== null) statusText = t.ui.saving;
  else if (status === "saved") statusText = t.ui.saved;
  else if (status === "leftLive") statusText = t.ui.leftLiveNotice;

  return (
    <section className="card mode-switch" aria-labelledby="mode-title">
      <h2 id="mode-title">{t.ui.botModeLabel}</h2>
      <div
        ref={groupRef}
        className="segmented"
        role="radiogroup"
        aria-labelledby="mode-title"
        aria-disabled={saving ? true : undefined}
      >
        {MODES.map((mode) => (
          <label
            key={mode}
            className="segment"
            data-mode={mode}
            data-pending={pending === mode ? "true" : undefined}
          >
            <input
              ref={(node) => {
                radios.current[mode] = node;
              }}
              type="radio"
              name="bot_mode"
              value={mode}
              checked={shop.bot_mode === mode}
              onChange={() => void onChange(mode)}
            />
            <span className="status-glyph" data-shape={BADGE_LOOK[`mode-${mode}`].shape} aria-hidden="true"></span>
            {t.botMode[mode]}
          </label>
        ))}
      </div>
      {shop.city_id === null ? <small>{t.ui.modeCityMissing}</small> : null}
      {/* Слот резервирует строку: смена статуса не сдвигает блоки ниже. Узел статуса не пересоздаётся. */}
      <div className="mode-status">
        <p role="status">{statusText}</p>
        <ErrorMessage error={error} />
        {cityError && shop.city_id === null ? <p role="alert" className="error">{t.ui.cityRequired}</p> : null}
      </div>
    </section>
  );
}
