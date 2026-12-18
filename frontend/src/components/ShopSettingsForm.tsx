"use client";

import { useState, type FormEvent, type ReactNode } from "react";

import { ApiError, updateShopSettings } from "@/api/client";
import type { City, MinReached, Shop, ShopSettingsIn, Strategy } from "@/api/types";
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
    sellerBonus: shop.seller_bonus,
  };
}

function sameInput(a: ShopFormInput, b: ShopFormInput): boolean {
  return (
    a.strategy === b.strategy &&
    a.minReached === b.minReached &&
    a.cityId === b.cityId &&
    a.defaultStep === b.defaultStep &&
    a.sellerBonus === b.sellerBonus
  );
}

function stepUsed(input: ShopFormInput): boolean {
  return input.strategy !== "match" || input.sellerBonus;
}

/** Только изменённые поля: сервер меняет лишь присланное, остальное не трогаем. Режима бота здесь нет. */
export function shopPatch(
  original: Shop,
  input: ShopFormInput,
): { patch: Partial<ShopSettingsIn>; errors: ShopFormErrors } {
  const patch: Partial<ShopSettingsIn> = {};
  const errors: ShopFormErrors = {};

  if (input.strategy !== original.strategy) patch.strategy = input.strategy as Strategy;
  if (input.minReached !== original.min_reached) patch.min_reached = input.minReached as MinReached;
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

/** Пояснение под полем: видно сразу, без «Подробнее» (Н22 ADR 0061, решение пользователя 2026-12-18). */
function Hint({ children }: { children: ReactNode }) {
  return <small className="hint">{children}</small>;
}

export function ShopSettingsForm({
  shop,
  onShop,
  cities = [],
  saving = false,
  onSaving = () => {},
}: {
  shop: Shop;
  onShop: (shop: Shop) => void;
  cities?: City[];
  /** Страница сейчас сохраняет другой блок: второй запрос не начинаем (ADR 0061, возражение 1). */
  saving?: boolean;
  onSaving?: (on: boolean) => void;
}) {
  // `seen` — объект, с которого начата правка: патч считается от него (Н17).
  const [seen, setSeen] = useState(shop);
  const [input, setInput] = useState(() => toInput(shop));
  // «Другой код»: под списком показано поле для ручного ввода кода.
  const [manual, setManual] = useState(false);
  const [errors, setErrors] = useState<ShopFormErrors>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  // Правка — это отличие ввода от основы; подставленный по умолчанию город правкой не считается.
  const changed = !sameInput(input, toInput(seen));
  // Новый объект с сервера принимает только неизменённая форма; изменённая сохраняет ввод.
  if (shop !== seen && !changed) {
    setSeen(shop);
    setInput(toInput(shop));
    setManual(false);
    setErrors({});
  }
  const serverChanged = changed && !sameInput(toInput(shop), toInput(seen));

  // Ошибка разбора тоже считается правкой: кнопка активна, чтобы показать причину.
  const current = shopPatch(seen, input);
  const canSave = Object.keys(current.patch).length + Object.keys(current.errors).length > 0;
  const set = <K extends keyof ShopFormInput>(key: K, value: ShopFormInput[K]) => {
    setInput((prev) => ({ ...prev, [key]: value }));
    setSaved(false);
  };

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (saving) return;
    const result = shopPatch(seen, input);
    setErrors(result.errors);
    setError(null);
    setSaved(false);
    if (Object.keys(result.errors).length > 0 || Object.keys(result.patch).length === 0) return;
    setBusy(true);
    onSaving(true);
    try {
      const updated = await updateShopSettings(seen.id, result.patch);
      // Своё сохранение: основа и ввод берутся из ответа, затем он уходит родителю.
      setSeen(updated);
      setInput(toInput(updated));
      setManual(false);
      onShop(updated);
      setSaved(true);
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
      onSaving(false);
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2>{t.ui.priceRulesTitle}</h2>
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
      <Hint>{input.strategy === "match" ? t.ui.strategyMatchHint : t.ui.strategyBelowHint}</Hint>
      <fieldset>
        <legend>{t.ui.minReachedLabel}</legend>
        <Hint>{t.ui.minReachedHint}</Hint>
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
            <Hint>{MIN_REACHED_HINTS[value]}</Hint>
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
          {cityOptions(cities, seen.city_id ?? DEFAULT_CITY_ID).map((o) => (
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
      {seen.city_id === null && input.cityId.trim() === DEFAULT_CITY_ID ? (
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
      <Hint>{t.ui.sellerBonusHint}</Hint>
      <ErrorMessage error={error} />
      {serverChanged ? <p role="status">{t.ui.formServerChanged}</p> : null}
      {saved ? <p role="status">{t.ui.saved}</p> : null}
      <BusyButton
        type="submit"
        className="btn btn-primary"
        busy={busy}
        busyText={t.ui.saving}
        disabled={!canSave || saving}
      >
        {t.ui.save}
      </BusyButton>
    </form>
  );
}
