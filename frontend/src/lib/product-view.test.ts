import { describe, expect, it, vi } from "vitest";

import { fill, t } from "@/i18n";
import { makePendingWrite, makeProduct } from "@/test/fixtures";
import { formatDateTime, formatPrice } from "./format";
import {
  checkNotice,
  checkSummary,
  checkTone,
  countText,
  hasOpenWrite,
  mayHaveOpenWrite,
  OK_WRITES,
  RETRY_WRITES,
  WARN_WRITES,
  kaspiProductUrl,
  lastCheckText,
  placeText,
  priceText,
  problemSummary,
  trackedPosition,
} from "./product-view";

describe("hasOpenWrite (Т32)", () => {
  it("записи нет — false", () => {
    expect(hasOpenWrite(makeProduct({ pending_write: null }))).toBe(false);
  });

  it.each([
    ["sending", true],
    ["receipt", true],
    ["unknown", true],
    ["confirmed", false],
    ["expired", false],
  ])("статус %s → %s", (status, expected) => {
    expect(hasOpenWrite(makeProduct({ pending_write: makePendingWrite({ status }) }))).toBe(expected);
  });
});

describe("mayHaveOpenWrite (Т33)", () => {
  const withWrite = (decision_write: string | null) => makeProduct({ decision_write });

  it.each(["sent", "unknown"])("decision_write %s → true", (value) => {
    expect(mayHaveOpenWrite(withWrite(value))).toBe(true);
  });

  it.each(["dry_run", "same_price", "refused", "not_sent", null])("decision_write %s → false", (value) => {
    expect(mayHaveOpenWrite(withWrite(value))).toBe(false);
  });

  it("pending_write receipt при decision_write null → true", () => {
    expect(mayHaveOpenWrite(makeProduct({ pending_write: makePendingWrite({ status: "receipt" }) }))).toBe(true);
  });

  it("не зависит от часов: одинаково при сдвиге на ±15 мин", () => {
    const product = makeProduct({ decision_write: "sent", last_checked_at: "2026-11-15T10:00:00Z" });
    const results = [-15, 0, 15].map((minutes) => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(Date.parse("2026-11-15T10:05:00Z") + minutes * 60_000);
      try {
        return mayHaveOpenWrite(product);
      } finally {
        vi.useRealTimers();
      }
    });
    expect(results).toEqual([true, true, true]);
  });
});

describe("problemSummary (Т19)", () => {
  const summary = (refusal_reason: string | null) => problemSummary(makeProduct({ refusal_reason }));

  it("нет отказа — null", () => {
    expect(summary(null)).toBeNull();
  });

  it("отказ без повтора: короткий и полный текст совпадают", () => {
    expect(summary("stock_counted")).toEqual({
      short: t.refusal.stock_counted,
      full: t.refusal.stock_counted,
    });
  });

  it("отказ с повтором: короткий без пометки, полный с ней", () => {
    expect(summary("permanent:stock_counted")).toEqual({
      short: t.refusal.stock_counted,
      full: `${t.refusal.stock_counted} ${t.refusal.permanentNote}`,
    });
  });

  it("незнакомый код — «неизвестный код» с кодом в обоих текстах", () => {
    const expected = `${t.common.unknownCode} (weird)`;
    expect(summary("weird")).toEqual({ short: expected, full: expected });
  });
});

describe("checkTone (Т21)", () => {
  const base = {
    tracked: true,
    min_price: 100,
    max_price: 200,
    skip_reason: null,
    decision_reason: "undercut_first",
    decision_write: null,
    position: 2,
  } as const;

  it.each([
    ["не отслеживается", { tracked: false }, null],
    ["пропуск проверки", { skip_reason: "kaspi_error" }, "problem"],
    ["пропуск важнее отсутствия границ", { skip_reason: "kaspi_error", min_price: null }, "problem"],
    ["нет нижней границы", { min_price: null }, "nobounds"],
    ["нет верхней границы, решение bounds_missing", { max_price: null, decision_reason: "bounds_missing" }, "nobounds"],
    ["решения ещё нет", { decision_reason: null }, "pending"],
    ["запись отклонена", { decision_write: "refused" }, "problem"],
    ["отказ важнее первого места", { decision_write: "refused", position: 1 }, "problem"],
    ["первое место", { position: 1 }, "first"],
    ["позиция неизвестна, больше 20", { position: null, position_over: 20 }, "neutral"],
    ["второе место", { position: 2 }, "neutral"],
    ["запись отправлена на первом месте", { decision_write: "sent", position: 1 }, "first"],
    ["незнакомый код записи — не отправлено", { decision_write: "written", position: 1 }, "notsent"],
    ["серьёзная причина важнее первого места", { decision_write: "quota", position: 1 }, "notsent"],
    ["ожидание повтора важнее первого места", { decision_write: "hold", position: 1 }, "pending"],
    ["итог неизвестен — ожидание", { decision_write: "unknown" }, "pending"],
    ["нет верхней границы при другом решении", { max_price: null }, "nobounds"],
  ] as const)("%s", (_name, over, expected) => {
    expect(checkTone(makeProduct({ ...base, ...over }))).toBe(expected);
  });
});

describe("checkNotice (Т19)", () => {
  it("не отслеживается — null при любых полях", () => {
    const product = makeProduct({
      tracked: false,
      min_price: null,
      skip_reason: "own_price_unknown",
      skipped_at: "2026-11-15T10:00:00Z",
    });
    expect(checkNotice(product)).toBeNull();
  });

  it("отслеживается без нижней или верхней границы — noBounds", () => {
    expect(checkNotice(makeProduct({ tracked: true, min_price: null, max_price: 2000 }))).toBe(
      t.ui.noBounds,
    );
    expect(checkNotice(makeProduct({ tracked: true, min_price: 1000, max_price: null }))).toBe(
      t.ui.noBounds,
    );
  });

  it("границы есть и есть причина — текст словаря", () => {
    const product = makeProduct({
      tracked: true,
      min_price: 1000,
      max_price: 2000,
      skip_reason: "own_price_unknown",
      skipped_at: "2026-11-15T10:00:00Z",
    });
    expect(checkNotice(product)).toBe(t.skipReason.own_price_unknown);
  });

  it("неизвестный код — запасной текст с кодом", () => {
    const product = makeProduct({
      tracked: true,
      min_price: 1000,
      max_price: 2000,
      skip_reason: "zzz",
      skipped_at: "2026-11-15T10:00:00Z",
    });
    expect(checkNotice(product)).toBe(fill(t.skipReason.codeText, { code: "zzz" }));
    expect(checkNotice(product)).toContain("zzz");
  });

  it("границы есть, решения и пропуска нет — «ожидает проверки»", () => {
    expect(checkNotice(makeProduct({ tracked: true, min_price: 1000, max_price: 2000 }))).toBe(
      t.ui.awaitingCheck,
    );
  });

  it("нет границ: bounds_missing — текст решения; пропуск — текст пропуска; иная причина — noBounds (Т31)", () => {
    const missing = makeProduct({ tracked: true, decision_reason: "bounds_missing" });
    expect(checkNotice(missing)).toBe("Цена не меняется: границы цены не заданы");
    const skipped = makeProduct({
      tracked: true,
      skip_reason: "listing_missing",
      skipped_at: "2026-11-15T10:00:00Z",
    });
    expect(checkNotice(skipped)).toBe(t.skipReason.listing_missing);
    const stale = makeProduct({ tracked: true, decision_reason: "out_of_bounds" });
    expect(checkNotice(stale)).toBe(t.ui.noBounds);
  });
});

describe("checkNotice: решение бота (Т57)", () => {
  const tracked = { tracked: true, min_price: 600, max_price: 800 };

  it("цена вне границ — «Цена не меняется» с причиной, без цели", () => {
    const product = makeProduct({ ...tracked, decision_reason: "out_of_bounds" });
    expect(checkNotice(product)).toBe(
      "Цена не меняется: текущая цена вне границ — бот её не меняет",
    );
  });

  it("своего магазина нет в карточке (Н6)", () => {
    const product = makeProduct({ ...tracked, decision_reason: "own_offer_missing" });
    expect(checkNotice(product)).toBe(
      fill(t.ui.decisionNoChange, { reason: t.reason.own_offer_missing }),
    );
    expect(checkNotice(product)).toContain("своего магазина нет в карточке города сверки");
  });

  it("«не менять» с целью добавляет цель", () => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "decrease_disabled",
      decision_target_price: 600,
    });
    expect(checkNotice(product)).toBe(
      `Цена не меняется: цель ниже текущей, автоснижение выключено, цель ${formatPrice(600)}`,
    );
  });

  it.each([
    ["dry_run", "не отправлено: режим без записи"],
    ["not_live", "не отправлено: режим сменился на проверку без записи"],
    ["quota", "не отправлено: исчерпан лимит записей магазина"],
    ["sent", "отправлено в Kaspi"],
  ])("решение «менять», итог %s", (write, text) => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "undercut_first",
      decision_target_price: 699,
      decision_write: write,
    });
    expect(checkNotice(product)).toBe(
      `Бот решил поставить ${formatPrice(699)}: ниже конкурента; ${text}`,
    );
    expect(checkNotice(product)).not.toContain("Цена изменена");
  });

  it("неизвестные коды причины и записи — запасной текст", () => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "new_rule",
      decision_target_price: 650,
      decision_write: "new_write",
    });
    const text = checkNotice(product) as string;
    expect(text).toContain(`${t.common.unknownCode} (new_rule)`);
    expect(text).toContain(`${t.common.unknownCode} (new_write)`);
  });

  it("пропуск важнее решения, отсутствие границ важнее пропуска", () => {
    const skipped = makeProduct({
      ...tracked,
      skip_reason: "response_format",
      decision_reason: "out_of_bounds",
    });
    expect(checkNotice(skipped)).toBe(t.skipReason.response_format);
    const noBounds = makeProduct({ tracked: true, decision_reason: "out_of_bounds" });
    expect(checkNotice(noBounds)).toBe(t.ui.noBounds);
  });
});

describe("placeText и место в решении (Т67)", () => {
  const tracked = { tracked: true, min_price: 1000, max_price: 2000 };

  it("null — ничего; 1, 2, 3 — тексты ADR 0043", () => {
    expect(placeText(null)).toBeNull();
    expect(placeText(1)).toBe("борется за 1-е место");
    expect(placeText(2)).toBe("борется за 2-е место: цена конкурента на 1-м месте достигла минимальной");
    expect(placeText(3)).toBe(
      "борется за 3-е место: цены конкурентов на местах 1–2 достигли минимальной",
    );
    expect(placeText(5)).toContain("на местах 1–4");
  });

  it("«не менять»: причина, место, цель", () => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "already_at_target",
      decision_place: 2,
      decision_target_price: 1300,
      decision_write: null,
    });
    expect(checkNotice(product)).toBe(
      `Цена не меняется: цена уже равна цели, борется за 2-е место: цена конкурента на 1-м месте достигла минимальной, цель ${formatPrice(1300)}`,
    );
  });

  it("запись: место идёт после причины", () => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "undercut_first",
      decision_place: 1,
      decision_target_price: 1290,
      decision_write: "sent",
    });
    expect(checkNotice(product)).toBe(
      `Бот решил поставить ${formatPrice(1290)}: ниже конкурента, борется за 1-е место; отправлено в Kaspi`,
    );
  });

  it("место null — в тексте его нет", () => {
    const product = makeProduct({
      ...tracked,
      decision_reason: "undercut_first",
      decision_place: null,
      decision_target_price: 1290,
      decision_write: "sent",
    });
    expect(checkNotice(product)).not.toContain("борется");
  });
});

describe("lastCheckText (Т57)", () => {
  it("есть время проверки — «последняя проверка …»; нет — null", () => {
    const at = "2026-11-15T10:00:00Z";
    const bounds = { tracked: true, min_price: 600, max_price: 800 };
    expect(lastCheckText(makeProduct({ ...bounds, last_checked_at: at }))).toBe(
      fill(t.ui.lastCheck, { time: formatDateTime(at) }),
    );
    expect(lastCheckText(makeProduct(bounds))).toBeNull();
  });

  it("при пропуске берётся время пропуска", () => {
    const product = makeProduct({
      tracked: true,
      min_price: 600,
      max_price: 800,
      skip_reason: "kaspi_error",
      skipped_at: "2026-11-15T10:00:00Z",
      last_checked_at: "2026-11-14T10:00:00Z",
    });
    expect(lastCheckText(product)).toBe(
      fill(t.ui.lastCheck, { time: formatDateTime("2026-11-15T10:00:00Z") }),
    );
  });

  it("lastCheckText без границ показывает время (Т32)", () => {
    const at = "2026-11-15T10:00:00Z";
    expect(lastCheckText(makeProduct({ tracked: true, last_checked_at: at }))).toBe(
      fill(t.ui.lastCheck, { time: formatDateTime(at) }),
    );
  });
});

describe("не отслеживаемый товар: цифры и время проверки (Т85)", () => {
  it("значения и время показываются, если есть", () => {
    const at = "2026-11-22T10:00:00Z";
    const product = makeProduct({
      tracked: false,
      current_price: 2998,
      position: null,
      position_over: 11,
      competitors_count: 6,
      last_checked_at: at,
    });
    expect(priceText(product.current_price)).toBe(formatPrice(2998));
    expect(trackedPosition(product)).toBe("11+");
    expect(countText(product.competitors_count)).toBe("6");
    expect(lastCheckText(product)).toBe(fill(t.ui.lastCheck, { time: formatDateTime(at) }));
    expect(checkNotice(product)).toBeNull();
  });

  it("при всех null — прочерки и нет времени", () => {
    const product = makeProduct({ tracked: false });
    expect(priceText(product.current_price)).toBe("—");
    expect(trackedPosition(product)).toBe("—");
    expect(countText(product.competitors_count)).toBe("—");
    expect(lastCheckText(product)).toBeNull();
  });
});

describe("checkNotice: причины правила бонусов (Т38)", () => {
  it.each(["bonus_step_down", "bonus_probe_up", "bonus_card_stale", "bonus_probe_paused"])(
    "причина %s — текст, а не код",
    (code) => {
      const product = makeProduct({ tracked: true, min_price: 600, max_price: 800, decision_reason: code });
      const notice = checkNotice(product);
      expect(notice).toContain(t.reason[code as keyof typeof t.reason]);
      expect(notice).not.toContain(code);
    },
  );
});

describe("kaspiProductUrl (Т20, ADR 0052)", () => {
  it.each([
    ["108382478", "710000000", "https://kaspi.kz/shop/p/-108382478/?c=710000000"],
    ["108382478", "750000000", "https://kaspi.kz/shop/p/-108382478/?c=750000000"],
    ["108382478", null, "https://kaspi.kz/shop/p/-108382478/?c=710000000"],
    ["108382478", "", "https://kaspi.kz/shop/p/-108382478/?c=710000000"],
    ["a/b", "1", "https://kaspi.kz/shop/p/-a%2Fb/?c=1"],
  ])("%s, город %j", (sku, city, url) => {
    expect(kaspiProductUrl(sku, city)).toBe(url);
  });
});

describe("checkSummary (Т7)", () => {
  const base = {
    tracked: true,
    min_price: 1000,
    max_price: 2000,
    decision_reason: "undercut_first",
    decision_target_price: 1399,
    position: 2,
    decision_write: null,
  } as const;

  it.each([
    ["не отслеживается", { tracked: false }, null],
    [
      "пропуск",
      { skip_reason: "kaspi_error" },
      { kind: "skipped", text: "Проверка пропущена", tone: "problem", price: null },
    ],
    [
      "нет границ",
      { min_price: null },
      { kind: "noBounds", text: t.ui.noBoundsShort, tone: "nobounds", price: null },
    ],
    [
      "нет границ, решение bounds_missing",
      { min_price: null, decision_reason: "bounds_missing" },
      { kind: "noBounds", text: t.ui.noBoundsShort, tone: "nobounds", price: null },
    ],
    [
      "решения нет",
      { decision_reason: null },
      { kind: "awaiting", text: "Ожидает проверки", tone: "pending", price: null },
    ],
    [
      "отказ на первом месте",
      { decision_write: "refused", position: 1 },
      { kind: "refused", text: "Kaspi отказал", tone: "problem", price: 1399 },
    ],
    [
      "лимит записей на первом месте",
      { decision_write: "quota", position: 1 },
      { kind: "notSent", text: "Не отправлено", tone: "notsent", price: 1399 },
    ],
    [
      "незнакомый код",
      { decision_write: "weird" },
      { kind: "notSent", text: "Не отправлено", tone: "notsent", price: 1399 },
    ],
    [
      "итог неизвестен",
      { decision_write: "unknown", position: 1 },
      { kind: "unknown", text: "Итог неизвестен", tone: "pending", price: 1399 },
    ],
    [
      "ждёт повтора",
      { decision_write: "hold" },
      { kind: "retry", text: "Ждёт повтора", tone: "pending", price: 1399 },
    ],
    [
      "отправлено на первом месте",
      { decision_write: "sent", position: 1 },
      { kind: "first", text: "1-е место", tone: "first", price: 1399 },
    ],
    [
      "цена не меняется",
      { decision_write: null },
      { kind: "noChange", text: "Цена не меняется", tone: "neutral", price: 1399 },
    ],
    [
      "цена не меняется, цели нет",
      { decision_write: null, decision_target_price: null },
      { kind: "noChange", text: "Цена не меняется", tone: "neutral", price: null },
    ],
    [
      "цена уже такая",
      { decision_write: "same_price" },
      { kind: "samePrice", text: "Цена уже такая", tone: "neutral", price: 1399 },
    ],
    [
      "отправлено",
      { decision_write: "sent" },
      { kind: "sent", text: "Отправлено", tone: "neutral", price: 1399 },
    ],
    [
      "без записи",
      { decision_write: "dry_run" },
      { kind: "dryRun", text: "Без записи", tone: "neutral", price: 1399 },
    ],
  ] as const)("%s", (_name, over, expected) => {
    expect(checkSummary(makeProduct({ ...base, ...over }))).toEqual(expected);
  });
});

describe("checkSummary: инварианты (Т8)", () => {
  const writes = [...Object.keys(t.write), "weird"];

  it("свойства на всех сочетаниях", () => {
    let count = 0;
    for (const tracked of [true, false])
      for (const skip_reason of [null, "kaspi_error"])
        for (const min_price of [null, 1000])
          for (const decision_reason of [null, "undercut_first", "bounds_missing"])
            for (const decision_write of [null, ...writes])
              for (const position of [null, 1, 2]) {
                const p = makeProduct({
                  tracked,
                  skip_reason,
                  skipped_at: skip_reason === null ? null : "2026-11-15T10:00:00Z",
                  min_price,
                  max_price: 2000,
                  decision_reason,
                  decision_write,
                  position,
                });
                const summary = checkSummary(p);
                expect(summary?.tone ?? null).toBe(checkTone(p));
                expect(summary === null).toBe(checkNotice(p) === null);
                if (summary !== null) {
                  expect(summary.text.length).toBeGreaterThan(0);
                  expect(summary.text.length).toBeLessThanOrEqual(20);
                }
                count++;
              }
    expect(count).toBe(2 * 2 * 2 * 3 * (writes.length + 1) * 3);
  });

  it("каждый код записи входит ровно в одну группу", () => {
    expect(Object.keys(t.write)).toHaveLength(19);
    for (const code of Object.keys(t.write)) {
      const groups = [
        code === "refused",
        WARN_WRITES.includes(code),
        RETRY_WRITES.includes(code),
        OK_WRITES.includes(code),
      ].filter(Boolean);
      expect(groups, code).toHaveLength(1);
    }
  });
});
