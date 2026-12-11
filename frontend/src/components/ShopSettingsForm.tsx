"use client";

import { useState, type FormEvent } from "react";

import { ApiError, updateShopSettings } from "@/api/client";
import type { BotMode, City, MinReached, Shop, ShopSettingsIn, Strategy } from "@/api/types";
import { parseErrorText, t } from "@/i18n";
import { CITY_OTHER, DEFAULT_CITY_ID, cityOptions } from "@/lib/cities";
import { parseIntField } from "@/lib/parse";
import { BusyButton } from "./BusyButton";
import { ErrorMessage } from "./ErrorMessage";

export interface ShopFormInput {
  strategy: string;
  minReached: string;
  cityId: string;
  defaultStep: string;
  botMode: BotMode;
  sellerBonus: boolean;
}

export interface ShopFormErrors {
  cityId?: string;
  defaultStep?: string;
}

const MIN_REACHED_HINTS: Record<MinReached, string> = {
  next_place: t.ui.minReachedNextPlaceHint,
  min_price: t.ui.minReachedMinPriceHint,
  recommended: t.ui.minReachedRecommendedHint,
};

function toInput(shop: Shop): ShopFormInput {
  return {
    strategy: shop.strategy,
    cityId: shop.city_id ?? DEFAULT_CITY_ID,
    minReached: shop.min_reached,
    defaultStep: String(shop.default_step),
    botMode: shop.bot_mode,
    sellerBonus: shop.seller_bonus,
  };
}

function stepUsed(input: ShopFormInput): boolean {
  return input.strategy !== "match" || input.sellerBonus;
}

/** Только изменённые поля: сервер меняет лишь присланное, остальное не трогаем. */
export function shopPatch(
  original: Shop,
  input: ShopFormInput,
): { patch: Partial<ShopSettingsIn>; errors: ShopFormErrors } {
  const patch: Partial<ShopSettingsIn> = {};
  const errors: ShopFormErrors = {};

  if (input.strategy !== original.strategy) patch.strategy = input.strategy as Strategy;
  if (input.minReached !== original.min_reached) patch.min_reached = input.minReached as MinReached;
  if (input.botMode !== original.bot_mode) patch.bot_mode = input.botMode;
  if (input.sellerBonus !== original.seller_bonus) patch.seller_bonus = input.sellerBonus;

  const city = input.cityId.trim();
  if (city !== "" && !/^[0-9]{1,32}$/.test(city)) errors.cityId = t.ui.cityInvalid;
  else if ((city === "" ? null : city) !== original.city_id) patch.city_id = city === "" ? null : city;

  // При «Равняться на конкурента» без бонусов продавца шаг не используется: поле скрыто,
  // значение не отправляется (ADR 0043, ADR 0048).
  if (stepUsed(input)) {
    const step = parseIntField(input.defaultStep, { optional: false });
    if (!step.ok) errors.defaultStep = parseErrorText(step);
    else if (step.value !== original.default_step) patch.default_step = step.value as number;
  }

  return { patch, errors };
}

export function ShopSettingsForm({
  shop,
  onShop,
  cities = [],
}: {
  shop: Shop;
  onShop: (shop: Shop) => void;
  cities?: City[];
}) {
  const [input, setInput] = useState(() => toInput(shop));
  // «Другой код»: под списком показано поле для ручного ввода кода.
  const [manual, setManual] = useState(false);
  const [errors, setErrors] = useState<ShopFormErrors>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);
  // Режим `live` только что покинут: уже отправленная цена может примениться (ADR 0024).
  const [leftLive, setLeftLive] = useState(false);
  const [busy, setBusy] = useState(false);
  // Любой новый объект-источник сбрасывает несохранённые правки.
  const [seen, setSeen] = useState(shop);
  if (seen !== shop) {
    setSeen(shop);
    setInput(toInput(shop));
    setManual(false);
    setErrors({});
  }

  // Ошибка разбора тоже считается правкой: кнопка активна, чтобы показать причину.
  const current = shopPatch(shop, input);
  const dirty = Object.keys(current.patch).length + Object.keys(current.errors).length > 0;
  const set = <K extends keyof ShopFormInput>(key: K, value: ShopFormInput[K]) => {
    setInput((prev) => ({ ...prev, [key]: value }));
    setSaved(false);
    setLeftLive(false);
  };

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const result = shopPatch(shop, input);
    setErrors(result.errors);
    setError(null);
    setSaved(false);
    setLeftLive(false);
    if (Object.keys(result.errors).length > 0 || Object.keys(result.patch).length === 0) return;
    if (result.patch.bot_mode === "live") {
      // Переход в `live` подтверждается; пароль не нужен (ADR 0024).
      const blocked = shop.server_dry_run !== false;
      const text = blocked ? `${t.ui.liveConfirm} ${t.ui.liveConfirmServerBlocked}` : t.ui.liveConfirm;
      if (!window.confirm(text)) return;
    }
    const wasLive = shop.bot_mode === "live";
    setBusy(true);
    try {
      const updated = await updateShopSettings(shop.id, result.patch);
      onShop(updated);
      setSaved(true);
      setLeftLive(wasLive && updated.bot_mode !== "live");
    } catch (e) {
      const apiError = e as ApiError;
      const fields = apiError.fields ?? [];
      if (fields.includes("body.city_id")) {
        setErrors({ cityId: t.ui.cityRequired });
        // Остальные поля 422 не теряем: показываем их общим текстом.
        const rest = fields.filter((f) => f !== "body.city_id");
        if (rest.length > 0) {
          setError(new ApiError(apiError.status, apiError.code, rest, apiError.retryAfterSeconds));
        }
      } else setError(apiError);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2>{t.ui.settingsTitle}</h2>
      <label>
        {t.ui.strategyLabel}
        <select value={input.strategy} onChange={(e) => set("strategy", e.target.value)}>
          {Object.entries(t.strategy).map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
      </label>
      <small>
        {input.strategy === "match" ? t.ui.strategyMatchHint : t.ui.strategyBelowHint}
      </small>
      <fieldset>
        <legend>{t.ui.minReachedLabel}</legend>
        <small>{t.ui.minReachedHint}</small>
        {(Object.keys(t.minReached) as MinReached[]).map((value) => (
          <div key={value}>
            <label className="check">
              <input
                type="radio"
                name="min_reached"
                value={value}
                checked={input.minReached === value}
                onChange={() => set("minReached", value)}
              />
              {t.minReached[value]}
            </label>
            <small>{MIN_REACHED_HINTS[value]}</small>
          </div>
        ))}
      </fieldset>
      <label>
        {t.ui.cityLabel}
        <select
          value={manual ? CITY_OTHER : input.cityId.trim()}
          onChange={(e) => {
            if (e.target.value === CITY_OTHER) setManual(true);
            else {
              setManual(false);
              set("cityId", e.target.value);
            }
          }}
        >
          {cityOptions(cities, shop.city_id ?? DEFAULT_CITY_ID).map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      {manual ? (
        <>
          <label>
            {t.ui.cityCodeLabel}
            <input value={input.cityId} onChange={(e) => set("cityId", e.target.value)} />
          </label>
          <small>{t.ui.cityHint}</small>
        </>
      ) : null}
      {shop.city_id === null && input.cityId.trim() === DEFAULT_CITY_ID ? (
        <small>{t.ui.cityDefaulted}</small>
      ) : null}
      {errors.cityId ? <p role="alert">{errors.cityId}</p> : null}
      {stepUsed(input) ? (
        <>
          <label>
            {t.ui.defaultStepLabel}
            <input
              inputMode="numeric"
              value={input.defaultStep}
              onChange={(e) => set("defaultStep", e.target.value)}
            />
          </label>
          {errors.defaultStep ? <p role="alert">{errors.defaultStep}</p> : null}
        </>
      ) : null}
      <label className="check">
        <input
          type="checkbox"
          checked={input.sellerBonus}
          onChange={(e) => set("sellerBonus", e.target.checked)}
        />
        {t.ui.sellerBonusLabel}
      </label>
      <small>{t.ui.sellerBonusHint}</small>
      <fieldset>
        <legend>{t.ui.botModeLabel}</legend>
        {(["off", "dry_run", "live"] as const).map((mode) => (
          <label key={mode} className="check">
            <input
              type="radio"
              name="bot_mode"
              value={mode}
              checked={input.botMode === mode}
              onChange={() => set("botMode", mode)}
            />
            {t.botMode[mode]}
          </label>
        ))}
      </fieldset>
      <ErrorMessage error={error} />
      {saved ? <p role="status">{t.ui.saved}</p> : null}
      {leftLive ? <p role="status">{t.ui.leftLiveNotice}</p> : null}
      <BusyButton type="submit" busy={busy} busyText={t.ui.saving} disabled={!dirty}>
        {t.ui.save}
      </BusyButton>
    </form>
  );
}
