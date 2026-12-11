// Города сверки (ADR 0014, ADR 0032, ADR 0052).

import type { City } from "@/api/types";
import { t } from "@/i18n";

/** Астана: подставляется, пока у магазина город не задан; в ссылке на сайт Kaspi — так же, как у бота. */
export const DEFAULT_CITY_ID = "710000000";

/** Значение пункта «Другой код»: код города — только цифры, совпадения нет. */
export const CITY_OTHER = "other";

export interface CityOption {
  value: string;
  label: string;
}

/** Пункты списка: города справочника, текущий код вне справочника, «Другой код». */
export function cityOptions(cities: City[], current: string): CityOption[] {
  const options: CityOption[] = cities.map((c) => ({
    value: c.city_id,
    label: `${c.name} — ${c.city_id}`,
  }));
  const code = current.trim();
  if (code !== "" && !cities.some((c) => c.city_id === code)) {
    options.push({ value: code, label: code });
  }
  options.push({ value: CITY_OTHER, label: t.ui.cityOther });
  return options;
}
