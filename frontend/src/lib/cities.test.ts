import { describe, expect, it } from "vitest";

import type { City } from "@/api/types";
import { t } from "@/i18n";
import { CITY_OTHER, cityOptions } from "./cities";

const CITIES: City[] = [
  { city_id: "710000000", name: "Астана" },
  { city_id: "750000000", name: "Алматы" },
  { city_id: "591010000", name: "Петропавловск" },
];
const THREE = ["Астана — 710000000", "Алматы — 750000000", "Петропавловск — 591010000"];
const labels = (cities: City[], current: string) =>
  cityOptions(cities, current).map((o) => o.label);

describe("cityOptions (Т21)", () => {
  it("текущий код есть в справочнике — три города и «Другой код»", () => {
    expect(labels(CITIES, "750000000")).toEqual([...THREE, t.ui.cityOther]);
  });

  it("код вне справочника — отдельный пункт перед «Другой код»", () => {
    expect(labels(CITIES, "123")).toEqual([...THREE, "123", t.ui.cityOther]);
  });

  it("пустой справочник — только текущий код и «Другой код»", () => {
    expect(labels([], "710000000")).toEqual(["710000000", t.ui.cityOther]);
  });

  it("пустой справочник и пустой код — только «Другой код»", () => {
    expect(labels([], "")).toEqual([t.ui.cityOther]);
    expect(labels([], "  ")).toEqual([t.ui.cityOther]);
  });

  it("значения: код города, у последнего пункта — CITY_OTHER", () => {
    const values = cityOptions(CITIES, " 123 ").map((o) => o.value);
    expect(values).toEqual(["710000000", "750000000", "591010000", "123", CITY_OTHER]);
  });
});
