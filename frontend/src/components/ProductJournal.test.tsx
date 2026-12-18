import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { t } from "@/i18n";
import { makePriceChange } from "@/test/fixtures";
import { jsonResponse, stubFetch } from "@/test/http";
import { ProductJournal } from "./ProductJournal";

const SHOP = "11111111-1111-4111-8111-111111111111";
const PRODUCT = 4;

let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

const urls = () => fetchMock.mock.calls.map((c) => String(c[0]));
const query = (url: string) => new URL(url, "http://x").searchParams;
const more = () => screen.queryByRole("button", { name: t.ui.showMore });
const bodyRows = () => screen.queryAllByRole("row").slice(1);

/** Сервер журнала: `total` записей, новые первыми; отдаёт срез по `limit` и `offset` запроса. */
function serve(total: number) {
  const all = Array.from({ length: total }, (_, i) =>
    makePriceChange({
      id: total - i,
      product_id: PRODUCT,
      sku: `SKU-${total - i}`,
      // Время у каждой записи своё: по нему тест отличает строки друг от друга.
      created_at: `2026-11-15T${String(Math.floor((total - i) / 60) + 1).padStart(2, "0")}:${String((total - i) % 60).padStart(2, "0")}:00Z`,
    }),
  );
  fetchMock.mockImplementation((url: unknown) => {
    const q = query(String(url));
    const limit = Number(q.get("limit"));
    const offset = Number(q.get("offset"));
    return Promise.resolve(jsonResponse(200, { items: all.slice(offset, offset + limit), limit, offset }));
  });
}

async function renderJournal(total: number) {
  serve(total);
  const view = render(<ProductJournal shopId={SHOP} productId={PRODUCT} refreshKey={0} />);
  if (total === 0) await screen.findByText(t.ui.journalEmpty);
  else await screen.findAllByRole("row");
  return view;
}

async function pressMore() {
  const before = urls().length;
  fireEvent.click(more()!);
  await waitFor(() => expect(urls().length).toBe(before + 1));
  await waitFor(() => expect(screen.queryByText(t.ui.loadingMore)).toBeNull());
}

describe("ProductJournal: первая страница (Т22)", () => {
  it.each([
    [0, 0, false],
    [1, 1, false],
    [10, 10, false],
    [11, 10, true],
  ])("записей %i: показано %i, «Показать ещё» %s", async (total, shown, hasButton) => {
    await renderJournal(total);
    const q = query(urls()[0]);
    expect([q.get("limit"), q.get("offset"), q.get("product_id")]).toEqual(["11", "0", "4"]);
    expect(bodyRows()).toHaveLength(shown);
    expect(more() !== null).toBe(hasButton);
    if (total === 0) expect(screen.queryByRole("table")).toBeNull();
  });

  it("столбца «Товар» и ссылок на карточку нет, столбец «Итог через» есть", async () => {
    await renderJournal(1);
    expect(screen.queryByRole("columnheader", { name: t.ui.colProduct })).toBeNull();
    expect(screen.getByRole("columnheader", { name: t.ui.colResolvedIn })).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("до первого ответа — «Загрузка…», кнопки нет", () => {
    fetchMock.mockImplementation(() => new Promise(() => {}));
    render(<ProductJournal shopId={SHOP} productId={PRODUCT} refreshKey={0} />);
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();
    expect(more()).toBeNull();
  });

  it("ошибка загрузки показывается", async () => {
    fetchMock.mockResolvedValue(jsonResponse(404, { code: "not_found" }));
    render(<ProductJournal shopId={SHOP} productId={PRODUCT} refreshKey={0} />);
    expect(await screen.findByText(t.errors.not_found)).toBeInTheDocument();
  });
});

describe("ProductJournal: строки таблицы (перенос из журнала магазина)", () => {
  const one = (o: Parameters<typeof makePriceChange>[0]) =>
    fetchMock.mockImplementation(() =>
      Promise.resolve(jsonResponse(200, { items: [makePriceChange(o)] })),
    );

  it.each([
    ["off_sale", "Снят с продажи — отслеживание выключено"],
    ["write_errors", "Kaspi 3 раза подряд не применил цену — отслеживание выключено"],
    ["store_anomalies", "Kaspi изменил склады или остатки после изменения цены — отслеживание выключено"],
  ])("причина %s показывает текст, а не код", async (reason, text) => {
    one({ reason, result: "no_change", old_price: 1500, new_price: 1500 });
    render(<ProductJournal shopId={SHOP} productId={5} refreshKey={0} />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(reason)).not.toBeInTheDocument();
  });

  it("Т16: «Итог через» — задержка от created_at до resolved_at", async () => {
    one({ result: "applied", resolved_at: "2026-11-15T10:00:30Z" });
    render(<ProductJournal shopId={SHOP} productId={5} refreshKey={0} />);
    const header = await screen.findByRole("columnheader", { name: t.ui.colResolvedIn });
    const index = Array.from(header.parentElement!.children).indexOf(header);
    expect(within(bodyRows()[0]).getAllByRole("cell")[index]).toHaveTextContent("30 с");
  });

  it.each([
    ["applied", "write-applied"],
    ["unconfirmed", "write-unconfirmed"],
    ["failed", "write-failed"],
    ["dry_run", "write-skipped"],
    ["no_change", "write-skipped"],
    ["weird", "write-skipped"],
  ])("результат %s → плашка %s", async (result, status) => {
    one({ result });
    const { container } = render(<ProductJournal shopId={SHOP} productId={5} refreshKey={0} />);
    await screen.findAllByRole("row");
    await waitFor(() =>
      expect(container.querySelector(".status-badge")).toHaveAttribute("data-status", status),
    );
  });
});

describe("ProductJournal: «Показать ещё» (Т23)", () => {
  it("25 записей: 10 → 20 → 25, запросы limit 21 и 31", async () => {
    await renderJournal(25);
    expect(bodyRows()).toHaveLength(10);
    await pressMore();
    expect(urls().at(-1)).toContain("limit=21&offset=0");
    expect(bodyRows()).toHaveLength(20);
    expect(more()).not.toBeNull();
    await pressMore();
    expect(urls().at(-1)).toContain("limit=31&offset=0");
    expect(bodyRows()).toHaveLength(25);
    expect(more()).toBeNull();
  });

  it("во время загрузки прежние строки остаются, «Загрузка…» нет, кнопка занята", async () => {
    await renderJournal(25);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const real = fetchMock.getMockImplementation() as (...a: unknown[]) => Promise<Response>;
    fetchMock.mockImplementation(async (...args: unknown[]) => {
      await gate;
      return real(...args);
    });
    fireEvent.click(more()!);
    await screen.findByText(t.ui.loadingMore);
    expect(bodyRows()).toHaveLength(10);
    expect(screen.queryByText(t.ui.loading)).toBeNull();
    expect(screen.getByRole("button", { name: t.ui.loadingMore })).toBeDisabled();
    await act(async () => release());
    await waitFor(() => expect(bodyRows()).toHaveLength(20));
  });
});

describe("ProductJournal: предел 200 (Т24)", () => {
  it("230 записей: после 19 нажатий limit=200, показано 200, кнопки нет, виден journalCap", async () => {
    await renderJournal(230);
    expect(screen.queryByText(t.ui.journalCap)).toBeNull();
    for (let i = 0; i < 19; i += 1) await pressMore();
    expect(urls().at(-1)).toContain("limit=200&offset=0");
    expect(bodyRows()).toHaveLength(200);
    expect(more()).toBeNull();
    expect(screen.getByText(t.ui.journalCap)).toBeInTheDocument();
  });

  it("150 записей: journalCap не появляется ни на одном шаге", async () => {
    await renderJournal(150);
    while (more() !== null) {
      await pressMore();
      expect(screen.queryByText(t.ui.journalCap)).toBeNull();
    }
    expect(bodyRows()).toHaveLength(150);
    expect(screen.queryByText(t.ui.journalCap)).toBeNull();
  });
});

describe("ProductJournal: перечитывание (Т25)", () => {
  it("refreshKey 0 → 1: тот же срез с начала, строки заменены, id без повторов", async () => {
    const view = await renderJournal(25);
    await pressMore();
    expect(bodyRows()).toHaveLength(20);
    const before = urls().length;
    view.rerender(<ProductJournal shopId={SHOP} productId={PRODUCT} refreshKey={1} />);
    await waitFor(() => expect(urls().length).toBe(before + 1));
    expect(urls().at(-1)).toContain("limit=21&offset=0");
    await waitFor(() => expect(screen.queryByText(t.ui.loadingMore)).toBeNull());
    const skus = bodyRows().map((r) => within(r).getAllByRole("cell")[0].textContent);
    expect(skus).toHaveLength(20);
    expect(new Set(skus).size).toBe(20);
  });

  it("новая запись сверху: строки заменяются ответом без дублей", async () => {
    const view = await renderJournal(25);
    await pressMore();
    serve(26);
    view.rerender(<ProductJournal shopId={SHOP} productId={PRODUCT} refreshKey={1} />);
    await waitFor(() => expect(urls().at(-1)).toContain("limit=21&offset=0"));
    await waitFor(() => expect(bodyRows()).toHaveLength(20));
    expect(screen.getByRole("button", { name: t.ui.showMore })).toBeInTheDocument();
  });
});
