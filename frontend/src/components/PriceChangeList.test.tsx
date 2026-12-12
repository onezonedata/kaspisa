import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fill, journalErrorText, refusalText, t } from "@/i18n";
import { formatPrice } from "@/lib/format";
import { makePriceChange } from "@/test/fixtures";
import { jsonResponse, stubFetch } from "@/test/http";
import { PriceChangeList } from "./PriceChangeList";

const SHOP = "11111111-1111-4111-8111-111111111111";

let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

const urls = () => fetchMock.mock.calls.map((c) => String(c[0]));
const rows = (n: number, from = 1) =>
  Array.from({ length: n }, (_, i) => makePriceChange({ id: from + i, sku: `SKU-${from + i}` }));
const reply = (items: ReturnType<typeof rows>) =>
  fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, { items })));

describe("PriceChangeList: причины правила бонусов (Т38)", () => {
  it.each(["bonus_step_down", "bonus_probe_up", "bonus_recommended", "bonus_next_place", "bonus_probe_paused"])(
    "причина %s — текст словаря",
    async (code) => {
      reply([makePriceChange({ reason: code })]);
      render(<PriceChangeList shopId={SHOP} />);
      expect(await screen.findByText(t.reason[code as keyof typeof t.reason])).toBeInTheDocument();
    },
  );
});

describe("PriceChangeList: причина off_sale (Т59)", () => {
  it("строка выключения показывает подпись причины", async () => {
    reply([makePriceChange({ reason: "off_sale", result: "no_change", old_price: 1500, new_price: 1500 })]);
    render(<PriceChangeList shopId={SHOP} productId={5} />);
    expect(await screen.findByText("Снят с продажи — отслеживание выключено")).toBeInTheDocument();
  });
});

describe("PriceChangeList: причина write_errors (Т24, ADR 0053)", () => {
  it("строка выключения из-за ошибок записи показывает текст, а не код", async () => {
    reply([makePriceChange({ reason: "write_errors", result: "no_change", old_price: 1500, new_price: 1500 })]);
    render(<PriceChangeList shopId={SHOP} productId={5} />);
    expect(
      await screen.findByText("Kaspi 3 раза подряд не применил цену — отслеживание выключено"),
    ).toBeInTheDocument();
    expect(screen.queryByText("write_errors")).not.toBeInTheDocument();
  });
});

describe("PriceChangeList: причина store_anomalies (ADR 0054)", () => {
  it("строка выключения из-за изменения складов показывает текст, а не код", async () => {
    reply([makePriceChange({ reason: "store_anomalies", result: "no_change", old_price: 1500, new_price: 1500 })]);
    render(<PriceChangeList shopId={SHOP} productId={5} />);
    expect(
      await screen.findByText("Kaspi изменил склады или остатки после изменения цены — отслеживание выключено"),
    ).toBeInTheDocument();
    expect(screen.queryByText("store_anomalies")).not.toBeInTheDocument();
  });
});

describe("PriceChangeList: строка (Т39)", () => {
  it("показывает цены, причину, подробности и результат", async () => {
    reply([
      makePriceChange({
        old_price: 1500,
        new_price: 1199,
        reason: "undercut_first",
        competitor_name: "Конкурент",
        competitor_merchant_id: "M1",
        competitor_price: 1200,
        target_price: 1199,
        capped_at_max: true,
        skipped_competitors: 2,
        cities_aligned: true,
        result: "dry_run",
      }),
    ]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(/1\s500\s₸ → 1\s199\s₸/)).toBeInTheDocument();
    expect(screen.getByText(t.reason.undercut_first)).toBeInTheDocument();
    expect(screen.getByText(/Конкурент \(M1\), цена 1\s200\s₸/)).toBeInTheDocument();
    expect(screen.getByText(/целевая 1\s199\s₸/)).toBeInTheDocument();
    expect(screen.getByText(t.ui.cappedAtMax)).toBeInTheDocument();
    expect(screen.getByText(fill(t.ui.skippedCompetitors, { n: 2 }))).toBeInTheDocument();
    expect(screen.getByText(t.ui.citiesAligned)).toBeInTheDocument();
    expect(screen.getByText(t.result.dry_run)).toBeInTheDocument();
  });

  it("тексты этапа 27: рекомендованная, «ниже конкурента», старая строка, без места (Т66)", async () => {
    reply([
      makePriceChange({ id: 1, reason: "undercut_first", capped_at_max: true }),
      makePriceChange({ id: 2, sku: "SKU-2", reason: "held_second", skipped_competitors: 2 }),
    ]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText("ограничено рекомендованной")).toBeInTheDocument();
    expect(screen.getByText("ниже конкурента")).toBeInTheDocument();
    expect(screen.getByText("второе место")).toBeInTheDocument();
    expect(screen.getByText("отброшено конкурентов: 2")).toBeInTheDocument();
    expect(screen.queryByText(/борется за/)).toBeNull();
  });

  it("без подробностей лишних строк нет", async () => {
    reply([makePriceChange({ target_price: null })]);
    render(<PriceChangeList shopId={SHOP} />);
    await screen.findByText(t.reason.undercut_first);
    expect(screen.queryByText(t.ui.cappedAtMax)).toBeNull();
    expect(screen.queryByText(t.ui.citiesAligned)).toBeNull();
    expect(screen.queryByText(/отброшено/)).toBeNull();
    expect(screen.queryByText(/целевая/)).toBeNull();
  });

  it("строка no_change: «цена — без изменений», причина и результат (Т60)", async () => {
    reply([
      makePriceChange({
        old_price: 600,
        new_price: 600,
        reason: "at_min_price",
        target_price: 600,
        result: "no_change",
      }),
    ]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(fill(t.ui.priceUnchanged, { price: formatPrice(600) }))).toBeInTheDocument();
    expect(screen.queryByText(/→/)).toBeNull();
    expect(screen.getByText(t.reason.at_min_price)).toBeInTheDocument();
    expect(screen.getByText("цена не изменилась")).toBeInTheDocument();
  });

  it("пустой журнал — «Изменений цены ещё не было»", async () => {
    reply([]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(t.ui.journalEmpty)).toBeInTheDocument();
  });
});

describe("PriceChangeList: незнакомые коды (Т40)", () => {
  it("запасные тексты с кодами, без падения", async () => {
    reply([makePriceChange({ reason: "new_rule", result: "weird", error: "unknown_err" })]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(`${t.common.unknownCode} (new_rule)`)).toBeInTheDocument();
    expect(screen.getByText(`${t.common.unknownCode} (weird)`)).toBeInTheDocument();
    expect(screen.getByText(`${t.common.unknownCode} (unknown_err)`)).toBeInTheDocument();
  });

  it("failed с permanent:preorder — текст отказа с пометкой", async () => {
    reply([makePriceChange({ result: "failed", error: "permanent:preorder" })]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(t.result.failed)).toBeInTheDocument();
    expect(screen.getByText(refusalText("permanent:preorder"))).toBeInTheDocument();
    expect(journalErrorText("permanent:preorder")).toContain(t.refusal.permanentNote);
  });
});

describe("PriceChangeList: страницы и ссылки (Т41)", () => {
  it("50 строк — «Далее» активна, нажатие даёт offset=50", async () => {
    reply(rows(50));
    render(<PriceChangeList shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(urls()[0]).toContain("limit=50");
    expect(urls()[0]).toContain("offset=0");
    expect(screen.getByRole("button", { name: t.ui.pagePrev })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(urls().at(-1)).toContain("offset=50"));
    expect(await screen.findByRole("button", { name: t.ui.pagePrev })).toBeEnabled();
  });

  it("12 строк — «Далее» disabled", async () => {
    reply(rows(12));
    render(<PriceChangeList shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(screen.getByRole("button", { name: t.ui.pageNext })).toBeDisabled();
  });

  it("с productId запрос содержит product_id и ссылки на карточку нет", async () => {
    reply(rows(1));
    render(<PriceChangeList shopId={SHOP} productId={5} />);
    await screen.findByText(t.reason.undercut_first);
    expect(urls()[0]).toContain("product_id=5");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("без productId есть ссылка на карточку товара", async () => {
    reply([makePriceChange({ product_id: 7, title: "Чехол" })]);
    render(<PriceChangeList shopId={SHOP} />);
    const link = await screen.findByRole("link", { name: "Чехол" });
    expect(link).toHaveAttribute("href", `/shops/${SHOP}/products/7`);
    expect(urls()[0]).not.toContain("product_id");
  });
});

describe("PriceChangeList: «Обновить» (Т47)", () => {
  it("повторный запрос с тем же offset", async () => {
    reply(rows(50));
    render(<PriceChangeList shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(urls().at(-1)).toContain("offset=50"));
    await screen.findByRole("button", { name: t.ui.refresh });
    const count = urls().length;
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await vi.waitFor(() => expect(urls().length).toBe(count + 1));
    expect(urls().at(-1)).toContain("offset=50");
  });

  it("ошибка загрузки показывается", async () => {
    fetchMock.mockResolvedValue(jsonResponse(404, { code: "not_found" }));
    render(<PriceChangeList shopId={SHOP} />);
    expect(await screen.findByText(t.errors.not_found)).toBeInTheDocument();
  });
});

/** Ячейки столбца «Итог через» по порядку строк. */
async function resolvedCells(): Promise<string[]> {
  const header = await screen.findByRole("columnheader", { name: t.ui.colResolvedIn });
  const index = Array.from(header.parentElement!.children).indexOf(header);
  const body = screen.getAllByRole("row").slice(1);
  return body.map((row) => within(row).getAllByRole("cell")[index].textContent ?? "");
}

describe("PriceChangeList: столбец «Итог через» (Т14–Т16, ADR 0055)", () => {
  it("Т14: задержка от created_at до resolved_at и подсказка у заголовка", async () => {
    const at = (time: string) => `2026-11-15T${time}Z`;
    reply([
      makePriceChange({ id: 1, result: "applied", resolved_at: at("10:00:30") }),
      makePriceChange({ id: 2, result: "applied", resolved_at: at("10:03:00") }),
      makePriceChange({ id: 3, result: "applied", resolved_at: at("10:04:59.600") }),
      makePriceChange({ id: 4, result: "unconfirmed", resolved_at: at("10:10:00.400") }),
      makePriceChange({ id: 5, result: "unconfirmed", resolved_at: at("10:04:30") }),
    ]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await resolvedCells()).toEqual(["30 с", "3 мин", "5 мин", "10 мин", "4 мин 30 с"]);
    const header = screen.getByRole("columnheader", { name: t.ui.colResolvedIn });
    expect(header).toHaveAttribute("title", t.ui.colResolvedInHint);
  });

  it("Т15: без resolved_at в ячейке «—»", async () => {
    reply([
      makePriceChange({ id: 1, result: "failed", resolved_at: null }),
      makePriceChange({ id: 2, result: "dry_run", resolved_at: null }),
    ]);
    render(<PriceChangeList shopId={SHOP} />);
    expect(await resolvedCells()).toEqual(["—", "—"]);
  });

  it("Т16: столбец есть и в журнале карточки товара", async () => {
    reply([makePriceChange({ result: "applied", resolved_at: "2026-11-15T10:00:30Z" })]);
    render(<PriceChangeList shopId={SHOP} productId={5} />);
    expect(await resolvedCells()).toEqual(["30 с"]);
    expect(screen.queryByRole("columnheader", { name: t.ui.colProduct })).toBeNull();
  });
});
