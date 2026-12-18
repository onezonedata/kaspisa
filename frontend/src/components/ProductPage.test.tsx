import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fill, t } from "@/i18n";
import { formatDateTime, formatPrice } from "@/lib/format";
import { makePendingWrite, makePriceChange, makeProduct, makeShop } from "@/test/fixtures";
import { jsonResponse, sentBody, stubFetch } from "@/test/http";
import { ProductPage } from "./ProductPage";

const P = makeProduct();
vi.mock("next/navigation", () => ({
  useParams: () => ({ shopId: P.shop_id, productId: String(P.id) }),
}));

let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

// Журнал товара грузится параллельно с товаром: ответ выбирается по адресу, а не по порядку вызовов.
const isJournal = (url: unknown) => String(url).includes("/price-changes");
// Магазин грузится ради города ссылки на сайт Kaspi (ADR 0052): его запрос не считается запросом товара.
const isShop = (url: unknown) => String(url) === `/api/shops/${P.shop_id}`;
const productCalls = () => fetchMock.mock.calls.filter((c) => !isJournal(c[0]) && !isShop(c[0]));
function serve(...products: ReturnType<typeof makeProduct>[]) {
  let i = 0;
  fetchMock.mockImplementation((url: unknown) =>
    Promise.resolve(
      isShop(url)
        ? jsonResponse(200, makeShop({ id: P.shop_id, city_id: "710000000" }))
        : isJournal(url)
          ? jsonResponse(200, { items: [makePriceChange({ product_id: P.id })] })
          : jsonResponse(200, products[Math.min(i++, products.length - 1)]),
    ),
  );
}

describe("ProductPage (Т35, Т38)", () => {
  it("загружает товар по адресу и показывает название", async () => {
    serve(makeProduct());
    render(<ProductPage />);
    expect(await screen.findByRole("heading", { name: P.title })).toBeInTheDocument();
    expect(productCalls()[0][0]).toBe(`/api/shops/${P.shop_id}/products/${P.id}`);
  });

  it("крошки: до ответа «Магазин › Товары › Товар», после — с названием; ссылки «К товарам» нет (Т17, Т18)", async () => {
    serve(makeProduct());
    render(<ProductPage />);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    const texts = () => within(nav).getAllByRole("listitem").map((li) => li.textContent);
    expect(texts()).toEqual([t.ui.shopTitle, t.ui.productsTitle, t.ui.productTitle]);
    await screen.findByRole("heading", { name: P.title });
    expect(texts()).toEqual([t.ui.shopTitle, t.ui.productsTitle, P.title]);
    const links = within(nav).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      `/shops/${P.shop_id}`,
      `/shops/${P.shop_id}/products`,
    ]);
    expect(within(nav).getAllByRole("listitem")[2]).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("link", { name: t.ui.toProducts })).toBeNull();
  });

  it("tracked без нижней границы — подсказка «Задайте обе границы»", async () => {
    serve(makeProduct({ tracked: true, min_price: null, max_price: 2000 }));
    render(<ProductPage />);
    expect(await screen.findByText(t.ui.boundsHint)).toBeInTheDocument();
  });

  it("tracked false — без данных «—», с данными значения, как в таблице (Т84)", async () => {
    serve(makeProduct({ tracked: false }));
    const empty = render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(empty.container.querySelector("[data-field='current_price']")).toHaveTextContent("—");
    expect(empty.container.querySelector("[data-field='position']")).toHaveTextContent("—");
    empty.unmount();

    serve(makeProduct({ tracked: false, current_price: 2998, position: 3 }));
    const { container } = render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(container.querySelector("[data-field='current_price']")?.textContent).toBe(formatPrice(2998));
    expect(container.querySelector("[data-field='position']")?.textContent).toBe("3");
  });

  it("позиция «20+», если своего магазина нет среди прочитанных (ADR 0016)", async () => {
    serve(makeProduct({ tracked: true, position: null, position_over: 20 }));
    const { container } = render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    const position = container.querySelector("[data-field='position']");
    expect(position?.textContent).toBe("20+");
  });

  it("tracked false и position_over — «20+»", async () => {
    serve(makeProduct({ tracked: false, position: null, position_over: 20 }));
    const { container } = render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(container.querySelector("[data-field='position']")?.textContent).toBe("20+");
  });

  it("после сохранения границ outside_bounds показывается без перезагрузки", async () => {
    serve(makeProduct({ tracked: true, min_price: 1, max_price: 2000 }),
          makeProduct({
            tracked: true,
            min_price: 1,
            max_price: 1000,
            pending_write: makePendingWrite({ prices: { "750000000": 1199 }, outside_bounds: true }),
          }),
);
    render(<ProductPage />);
    const max = await screen.findByLabelText(t.ui.maxPriceLabel);
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.change(max, { target: { value: "1000" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.save }));
    expect(await screen.findByText(t.ui.pendingOutsideBounds)).toBeInTheDocument();
    expect(productCalls()).toHaveLength(2);
  });

  it("причина пропуска и время проверки в строке «Проверка» (Т29)", async () => {
    serve(
      makeProduct({
        tracked: true,
        min_price: 1000,
        max_price: 2000,
        skip_reason: "own_price_unknown",
        skipped_at: "2026-11-15T10:00:00Z",
      }),
    );
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(t.ui.colCheck)).toBeInTheDocument();
    const value = screen.getByText(new RegExp(t.skipReason.own_price_unknown));
    expect(value).toHaveTextContent(
      fill(t.ui.lastCheck, { time: formatDateTime("2026-11-15T10:00:00Z") }),
    );
  });

  it("без решения и пропуска — «ожидает проверки» без времени (Т59)", async () => {
    serve(makeProduct({ tracked: true, min_price: 1000, max_price: 2000 }));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(t.ui.colCheck)).toBeInTheDocument();
    expect(screen.getByText(t.ui.awaitingCheck)).toBeInTheDocument();
    expect(screen.queryByText(/последняя проверка/)).toBeNull();
  });

  it("off_sale_at — строка «Снят с продажи», переключатель отслеживания недоступен (Т49)", async () => {
    const at = "2026-11-20T09:30:00Z";
    serve(makeProduct({ off_sale_at: at }));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(new RegExp(`Снят с продажи ${formatDateTime(at)}`))).toBeInTheDocument();
    expect(screen.getByText(/Товар скрыт из списка/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: t.ui.trackedLabel })).toBeDisabled();
  });

  it("без off_sale_at — строки нет, переключатель доступен (Т49)", async () => {
    serve(makeProduct());
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.queryByText(/Снят с продажи/)).toBeNull();
    expect(screen.getByRole("checkbox", { name: t.ui.trackedLabel })).toBeEnabled();
  });

  it("409 product_off_sale при включении — текст из ru.ts (Т49)", async () => {
    fetchMock.mockImplementation((url: unknown, init?: RequestInit) => {
      if (isJournal(url)) return Promise.resolve(jsonResponse(200, { items: [] }));
      if (init?.method === "PATCH") return Promise.resolve(jsonResponse(409, { code: "product_off_sale" }));
      return Promise.resolve(jsonResponse(200, makeProduct()));
    });
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    fireEvent.click(screen.getByRole("checkbox", { name: t.ui.trackedLabel }));
    fireEvent.click(screen.getByRole("button", { name: t.ui.save }));
    expect(await screen.findByText(t.errors.product_off_sale)).toBeInTheDocument();
    expect(t.errors.product_off_sale).toBe("Товар снят с продажи: включить отслеживание нельзя");
  });

  it("не отслеживается — строки «Проверка» нет", async () => {
    serve(makeProduct({ decision_reason: "out_of_bounds" }));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.queryByText(t.ui.colCheck)).toBeNull();
  });

  it.each([
    ["out_of_bounds", t.reason.out_of_bounds],
    ["own_offer_missing", t.reason.own_offer_missing],
  ])("решение %s: причина и время проверки (Т59)", async (code, text) => {
    const at = "2026-11-15T10:00:00Z";
    serve(
      makeProduct({
        tracked: true,
        min_price: 600,
        max_price: 800,
        decision_reason: code,
        last_checked_at: at,
      }),
    );
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    const value = screen.getByText(new RegExp(text));
    expect(value).toHaveTextContent(fill(t.ui.decisionNoChange, { reason: text }));
    expect(value).toHaveTextContent(fill(t.ui.lastCheck, { time: formatDateTime(at) }));
  });

  it("решение «менять» показывает итог записи (Т59)", async () => {
    serve(
      makeProduct({
        tracked: true,
        min_price: 600,
        max_price: 800,
        decision_reason: "undercut_first",
        decision_target_price: 699,
        decision_write: "dry_run",
      }),
    );
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(new RegExp(t.write.dry_run))).toBeInTheDocument();
  });

  it("итог not_live показывается текстом словаря (Т34)", async () => {
    serve(
      makeProduct({
        tracked: true,
        min_price: 600,
        max_price: 800,
        decision_reason: "undercut_first",
        decision_target_price: 699,
        decision_write: "not_live",
      }),
    );
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(new RegExp(t.write.not_live))).toBeInTheDocument();
  });

  it("без границ — строка «Проверка» с noBounds (Т29)", async () => {
    serve(makeProduct({ tracked: true }));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    expect(screen.getByText(t.ui.colCheck)).toBeInTheDocument();
    expect(screen.getAllByText(t.ui.noBounds).length).toBeGreaterThan(0);
  });

  it("без границ с bounds_missing — текст решения и время проверки (Т34)", async () => {
    const at = "2026-11-15T10:00:00Z";
    serve(makeProduct({ tracked: true, decision_reason: "bounds_missing", last_checked_at: at }));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    const value = screen.getByText(/Цена не меняется: границы цены не заданы/);
    expect(value).toHaveTextContent(fill(t.ui.lastCheck, { time: formatDateTime(at) }));
  });

  it("раздел «Цены в карточке Kaspi»: кнопка обновляет цифры карточки (Т83)", async () => {
    serve(makeProduct());
    const { container } = render(<ProductPage />);
    expect(await screen.findByRole("heading", { name: t.ui.priceReadTitle })).toBeInTheDocument();
    const field = (name: string) => container.querySelector(`[data-field='${name}']`);
    expect(field("current_price")).toHaveTextContent("—");

    const fresh = makeProduct({
      current_price: 2998,
      position: 3,
      competitors_count: 6,
      first_place_price: 2643,
    });
    fetchMock.mockImplementation((url: unknown, init?: RequestInit) =>
      Promise.resolve(
        isJournal(url)
          ? jsonResponse(200, { items: [] })
          : init?.method === "POST"
            ? jsonResponse(200, fresh)
            : jsonResponse(200, makeProduct()),
      ),
    );
    const before = productCalls().length;
    fireEvent.click(screen.getByRole("button", { name: t.ui.priceRead }));
    await waitFor(() => expect(field("current_price")?.textContent).toBe(formatPrice(2998)));
    expect(field("position")?.textContent).toBe("3");
    expect(field("competitors_count")?.textContent).toBe("6");
    expect(field("first_place_price")?.textContent).toBe(formatPrice(2643));
    expect(productCalls().filter((c) => (c[1] as RequestInit).method === "GET")).toHaveLength(before);
  });

  it("404 — «Не найдено»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(404, { code: "not_found" }));
    render(<ProductPage />);
    expect(await screen.findByText(t.errors.not_found)).toBeInTheDocument();
  });

  it("журнал товара: запрос с product_id, без ссылки на карточку (Т41)", async () => {
    serve(makeProduct());
    render(<ProductPage />);
    expect(await screen.findByText(t.reason.undercut_first)).toBeInTheDocument();
    const journal = fetchMock.mock.calls.find((c) => isJournal(c[0]));
    expect(String(journal?.[0])).toContain(`product_id=${P.id}&limit=11&offset=0`);
    expect(screen.queryByRole("link", { name: P.title })).toBeNull();
  });

  it("«Обновить» страницы перечитывает и товар, и журнал", async () => {
    serve(makeProduct());
    render(<ProductPage />);
    await screen.findByText(t.reason.undercut_first);
    const journalCalls = () => fetchMock.mock.calls.filter((c) => isJournal(c[0])).length;
    const before = { journal: journalCalls(), product: productCalls().length };
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await waitFor(() => expect(journalCalls()).toBe(before.journal + 1));
    expect(productCalls().length).toBe(before.product + 1);
  });

  it("ключевые числа — в dl.key-figures по порядку, «Конкурентов» — в dl.product-fields (Т21)", async () => {
    serve(makeProduct({ tracked: true, current_price: 2998, position: 3, first_place_price: 2643 }));
    const { container } = render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    const figures = container.querySelector("dl.key-figures")!;
    expect(Array.from(figures.querySelectorAll("dt")).map((e) => e.textContent)).toEqual([
      t.ui.colPrice,
      t.ui.colPosition,
      t.ui.colFirstPrice,
    ]);
    expect(Array.from(figures.querySelectorAll("dd")).map((e) => e.getAttribute("data-field"))).toEqual([
      "current_price",
      "position",
      "first_place_price",
    ]);
    const fields = container.querySelector("dl.product-fields")!;
    expect(fields.querySelector("[data-field='competitors_count']")).not.toBeNull();
    expect(fields.querySelector("[data-field='current_price']")).toBeNull();
    expect(container.querySelector(".product-layout .product-journal")).not.toBeNull();
  });
});

describe("ProductPage: ссылка на сайт Kaspi (Т29, ADR 0052)", () => {
  function serveShop(shop: () => Response) {
    fetchMock.mockImplementation((url: unknown) =>
      Promise.resolve(
        isShop(url)
          ? shop()
          : isJournal(url)
            ? jsonResponse(200, { items: [] })
            : jsonResponse(200, makeProduct({ master_sku: "108382478" })),
      ),
    );
  }

  it("город магазина 750000000 — ссылка с ?c=750000000, в новой вкладке", async () => {
    serveShop(() => jsonResponse(200, makeShop({ id: P.shop_id, city_id: "750000000" })));
    render(<ProductPage />);
    const link = await screen.findByRole("link", { name: t.ui.kaspiLink });
    expect(link).toHaveAttribute("href", "https://kaspi.kz/shop/p/-108382478/?c=750000000");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link).toHaveTextContent("Посмотреть товар на сайте");
  });

  it("у магазина нет города — ссылка с ?c=710000000", async () => {
    serveShop(() => jsonResponse(200, makeShop({ id: P.shop_id, city_id: null })));
    render(<ProductPage />);
    const link = await screen.findByRole("link", { name: t.ui.kaspiLink });
    expect(link).toHaveAttribute("href", "https://kaspi.kz/shop/p/-108382478/?c=710000000");
  });

  it("запрос магазина упал — ссылки нет, карточка работает", async () => {
    serveShop(() => jsonResponse(500, {}));
    render(<ProductPage />);
    await screen.findByRole("heading", { name: P.title });
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => isShop(c[0]))).toBe(true));
    expect(screen.queryByRole("link", { name: t.ui.kaspiLink })).toBeNull();
  });
});

describe("ProductPage: автообновление (Т34, Т35, Т52, Т53)", () => {
  let visibility: "visible" | "hidden";
  const open = (o: Partial<ReturnType<typeof makeProduct>> = {}) =>
    makeProduct({
      tracked: true,
      min_price: 1000,
      max_price: 2000,
      pending_write: makePendingWrite({ status: "receipt" }),
      ...o,
    });
  const getCalls = () =>
    productCalls().filter((c) => ((c[1] as RequestInit | undefined)?.method ?? "GET") === "GET");
  const journalCalls = () => fetchMock.mock.calls.filter((c) => isJournal(c[0]));
  const settle = (ms = 0) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  const min = () => screen.getByLabelText(t.ui.minPriceLabel);
  const max = () => screen.getByLabelText(t.ui.maxPriceLabel);

  beforeEach(() => {
    vi.useFakeTimers();
    visibility = "visible";
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  });
  afterEach(() => {
    vi.useRealTimers();
    // @ts-expect-error: возвращаем встроенное свойство документа
    delete document.visibilityState;
  });

  async function mount(...products: ReturnType<typeof makeProduct>[]) {
    serve(...products);
    render(<ProductPage />);
    await settle();
    expect(getCalls()).toHaveLength(1);
  }

  it("запись открыта: через 30 с по одному повторному getProduct и listPriceChanges (Т34)", async () => {
    await mount(open());
    const journal = journalCalls().length;
    await settle(29_999);
    expect(getCalls()).toHaveLength(1);
    await settle(1);
    expect(getCalls()).toHaveLength(2);
    expect(journalCalls()).toHaveLength(journal + 1);
  });

  it("записи нет: за 120 с повторов нет (Т34)", async () => {
    await mount(open({ pending_write: null }));
    await settle(120_000);
    expect(getCalls()).toHaveLength(1);
  });

  it("запись подтверждена: повторов нет (Т34)", async () => {
    await mount(open({ pending_write: makePendingWrite({ status: "confirmed" }) }));
    await settle(120_000);
    expect(getCalls()).toHaveLength(1);
  });

  it("вкладка скрыта: повторов нет (Т34)", async () => {
    visibility = "hidden";
    await mount(open());
    await settle(120_000);
    expect(getCalls()).toHaveLength(1);
  });

  it("перечитывание тихое: журнал не показывает «Загружаем…», время обновления сбрасывается", async () => {
    await mount(open());
    await settle(29_000);
    expect(screen.getByText("обновлено 29 с назад")).toBeInTheDocument();
    await settle(1_000);
    expect(screen.queryByText(t.ui.loadingMore)).toBeNull();
    expect(screen.getByText(t.ui.updatedJustNow)).toBeInTheDocument();
  });

  it("Т35: набранный минимум и «Сохранить» переживают перечитывание того же товара", async () => {
    await mount(open());
    fireEvent.change(min(), { target: { value: "1500" } });
    await settle(30_000);
    expect(getCalls()).toHaveLength(2);
    expect(min()).toHaveValue("1500");
    expect(screen.getByRole("button", { name: t.ui.save })).toBeEnabled();
  });

  it("Т35: изменённая форма не принимает новый максимум, патч — только свои поля", async () => {
    await mount(open(), open({ max_price: 3000 }));
    fireEvent.change(min(), { target: { value: "1500" } });
    await settle(30_000);
    expect(min()).toHaveValue("1500");
    expect(max()).toHaveValue("2000");
    expect(screen.getByText(t.ui.formServerChanged)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: t.ui.save }));
    const patch = fetchMock.mock.calls.findIndex((c) => (c[1] as RequestInit | undefined)?.method === "PATCH");
    expect(sentBody(fetchMock, patch)).toEqual({ min_price: 1500 });
  });

  it("Т35: неизменённая форма принимает новый максимум", async () => {
    await mount(open(), open({ max_price: 3000 }));
    await settle(30_000);
    expect(max()).toHaveValue("3000");
    expect(screen.queryByText(t.ui.formServerChanged)).toBeNull();
  });

  it("Т52: старый ответ getProduct после сохранения границ отброшен", async () => {
    let finishGet: (r: Response) => void = () => {};
    let gets = 0;
    fetchMock.mockImplementation((url: unknown, init?: RequestInit) => {
      if (isShop(url)) return Promise.resolve(jsonResponse(200, makeShop({ id: P.shop_id })));
      if (isJournal(url)) return Promise.resolve(jsonResponse(200, { items: [] }));
      if (init?.method === "PATCH") return Promise.resolve(jsonResponse(200, open({ min_price: 1500 })));
      gets += 1;
      return gets === 1
        ? Promise.resolve(jsonResponse(200, open()))
        : new Promise<Response>((resolve) => (finishGet = resolve));
    });
    render(<ProductPage />);
    await settle();
    await settle(30_000);
    expect(gets).toBe(2);
    fireEvent.change(min(), { target: { value: "1500" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.save }));
    await settle();
    expect(min()).toHaveValue("1500");
    finishGet(jsonResponse(200, open({ min_price: 1000 })));
    await settle();
    expect(min()).toHaveValue("1500");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Т53: ошибка перечитывания — карточка и форма на месте, текст ошибки, следующий запрос не раньше чем через 30 с", async () => {
    let gets = 0;
    fetchMock.mockImplementation((url: unknown) => {
      if (isShop(url)) return Promise.resolve(jsonResponse(200, makeShop({ id: P.shop_id })));
      if (isJournal(url)) return Promise.resolve(jsonResponse(200, { items: [] }));
      gets += 1;
      return Promise.resolve(gets === 2 ? jsonResponse(500, {}) : jsonResponse(200, open()));
    });
    render(<ProductPage />);
    await settle();
    await settle(30_000);
    expect(gets).toBe(2);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: P.title })).toBeInTheDocument();
    expect(min()).toHaveValue("1000");
    await settle(29_999);
    expect(gets).toBe(2);
    await settle(1);
    expect(gets).toBe(3);
  });
});
