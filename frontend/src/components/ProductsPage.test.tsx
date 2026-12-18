import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Shop } from "@/api/types";
import { fill, t } from "@/i18n";
import { makeProduct, makeShop } from "@/test/fixtures";
import { jsonResponse, stubFetch } from "@/test/http";
import { ProductsPage } from "./ProductsPage";
import { ProductsTable, trackedKey } from "./ProductsTable";
import { ShellShopProvider } from "./shell-shop";

const SHOP = makeProduct().shop_id;
const nav = vi.hoisted(() => ({ query: "" }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ shopId: "11111111-1111-4111-8111-111111111111" }),
  useSearchParams: () => new URLSearchParams(nav.query),
}));

let fetchMock: ReturnType<typeof stubFetch>;
let summary: () => Response;
const url = (call: unknown[]) => String(call[0]);
const method = (call: unknown[]) => ((call[1] as RequestInit | undefined)?.method ?? "GET");
const listCalls = () =>
  fetchMock.mock.calls.filter((c) => method(c) === "GET" && url(c).includes("/products?"));
const summaryCalls = () => fetchMock.mock.calls.filter((c) => url(c).endsWith("/catalog-summary"));

beforeEach(() => {
  sessionStorage.clear();
  nav.query = "";
  summary = () => jsonResponse(200, { total: 1, tracked: 0 });
  fetchMock = stubFetch();
  fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
    const address = String(input);
    if (address.endsWith("/catalog-summary")) return Promise.resolve(summary());
    if (address === `/api/shops/${SHOP}`) {
      return Promise.resolve(jsonResponse(200, makeShop({ id: SHOP, city_id: "750000000" })));
    }
    if (init?.method === "POST") return Promise.resolve(jsonResponse(500, {}));
    return Promise.resolve(jsonResponse(200, { items: [makeProduct()], total: 1 }));
  });
});
afterEach(() => vi.unstubAllGlobals());

function renderPage(shop: Shop | null, update: (shop: Shop) => void = () => {}) {
  return render(
    <ShellShopProvider value={{ shop, update }}>
      <ProductsPage />
    </ShellShopProvider>,
  );
}

describe("ProductsPage: ссылка на сайт Kaspi (Т28, ADR 0052)", () => {
  it("город берётся из магазина страницы, а не из каркаса", async () => {
    renderPage(null);
    const link = await screen.findByRole("link", { name: fill(t.ui.kaspiLinkRow, { sku: "SKU-1" }) });
    expect(link).toHaveAttribute("href", "https://kaspi.kz/shop/p/-SKU-1/?c=750000000");
  });
});

describe("ProductsPage: фильтр из адреса (Т30)", () => {
  it("?tracked=true — первый запрос с tracked=true, в фильтре «Да»", async () => {
    nav.query = "tracked=true";
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(url(listCalls()[0])).toBe(`/api/shops/${SHOP}/products?tracked=true&limit=50&offset=0`);
    expect(screen.getByLabelText(t.ui.filterTracked)).toHaveValue("true");
  });

  it("без параметра — «Отслеживаются»: первый запрос с tracked=true, фильтр «Да»", async () => {
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(listCalls()).toHaveLength(1);
    expect(url(listCalls()[0])).toBe(`/api/shops/${SHOP}/products?tracked=true&limit=50&offset=0`);
    expect(screen.getByLabelText(t.ui.filterTracked)).toHaveValue("true");
  });
});

describe("ProductsPage: откат на «Все» и память вкладки (Т23–Т27)", () => {
  const key = trackedKey(SHOP);
  const empty = () => jsonResponse(200, { items: [], total: 0 });
  const one = () => jsonResponse(200, { items: [makeProduct()], total: 1 });
  const hasTracked = (address: string) => address.includes("tracked=");
  /** Ответ списка по адресу запроса; остальные запросы — как в beforeEach. */
  function answer(handler: (address: string) => Response | Promise<Response>) {
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const address = String(input);
      if (address.endsWith("/catalog-summary")) return Promise.resolve(summary());
      if (address === `/api/shops/${SHOP}`) return Promise.resolve(jsonResponse(200, makeShop({ id: SHOP })));
      if (init?.method === "POST") return Promise.resolve(jsonResponse(500, {}));
      return Promise.resolve(handler(address));
    });
  }
  const filter = () => screen.getByLabelText(t.ui.filterTracked);

  beforeEach(() => sessionStorage.clear());

  it("Т23. пустой ответ на tracked=true — до второго ответа «Загрузка», затем «Все»; откат не запоминается", async () => {
    let release!: (response: Response) => void;
    const second = new Promise<Response>((resolve) => {
      release = resolve;
    });
    answer((address) => (hasTracked(address) ? empty() : second));
    renderPage(null);
    await waitFor(() => expect(listCalls()).toHaveLength(2));
    expect(url(listCalls()[1])).toBe(`/api/shops/${SHOP}/products?limit=50&offset=0`);
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.noProducts)).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(filter()).toHaveValue("");
    release(one());
    await screen.findByText("SKU-1");
    expect(listCalls()).toHaveLength(2);
    expect(sessionStorage.length).toBe(0);
  });

  it("Т24. оба ответа пустые — «каталог пуст», запросов два", async () => {
    answer(() => empty());
    renderPage(null);
    expect(await screen.findByText(t.ui.catalogEmpty)).toBeInTheDocument();
    expect(listCalls()).toHaveLength(2);
  });

  it("Т25а. «Все», затем «Да» без товаров — «Нет товаров» без отката; выбор запомнен", async () => {
    answer((address) => (address.includes("tracked=true") && listCalls().length > 1 ? empty() : one()));
    renderPage(null);
    await screen.findByText("SKU-1");
    fireEvent.change(filter(), { target: { value: "" } });
    await waitFor(() => expect(listCalls()).toHaveLength(2));
    await screen.findByText("SKU-1");
    fireEvent.change(filter(), { target: { value: "true" } });
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    expect(filter()).toHaveValue("true");
    expect(listCalls()).toHaveLength(3);
    expect(listCalls().filter((c) => !hasTracked(url(c)))).toHaveLength(1);
    expect(sessionStorage.getItem(key)).toBe("true");
  });

  it("Т25б. выбранное «Все» помнится при возврате: первый запрос без tracked", async () => {
    answer(() => one());
    const first = renderPage(null);
    await screen.findByText("SKU-1");
    fireEvent.change(filter(), { target: { value: "" } });
    await waitFor(() => expect(sessionStorage.getItem(key)).toBe(""));
    first.unmount();
    fetchMock.mockClear();
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(listCalls()).toHaveLength(1);
    expect(hasTracked(url(listCalls()[0]))).toBe(false);
    expect(filter()).toHaveValue("");
  });

  it("Т25в. сохранённое «Да» с пустым ответом — «Нет товаров», отката нет", async () => {
    sessionStorage.setItem(key, "true");
    answer(() => empty());
    renderPage(null);
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    expect(filter()).toHaveValue("true");
    expect(listCalls()).toHaveLength(1);
  });

  it("Т25г. испорченное сохранённое значение — как без него", async () => {
    sessionStorage.setItem(key, "bad");
    answer(() => one());
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(url(listCalls()[0])).toContain("tracked=true");
    expect(filter()).toHaveValue("true");
  });

  it("Т25д. перечитка после загрузки каталога при выбранном пользователем «Да» не откатывает", async () => {
    answer((address) => (address.includes("tracked=true") && listCalls().length > 1 ? empty() : one()));
    const view = render(<ProductsTable shopId={SHOP} initialTracked="auto" reloadKey={0} />);
    await screen.findByText("SKU-1");
    fireEvent.change(filter(), { target: { value: "" } });
    await waitFor(() => expect(listCalls()).toHaveLength(2));
    fireEvent.change(filter(), { target: { value: "true" } });
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    view.rerender(<ProductsTable shopId={SHOP} initialTracked="auto" reloadKey={1} />);
    await waitFor(() => expect(listCalls()).toHaveLength(4));
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    expect(filter()).toHaveValue("true");
    expect(listCalls()).toHaveLength(4);
  });

  it("Т26. адрес: tracked=all, false, неизвестное значение; адрес важнее сохранённого и не пишется", async () => {
    nav.query = "tracked=all";
    answer(() => empty());
    const all = renderPage(null);
    await screen.findByText(t.ui.catalogEmpty);
    expect(hasTracked(url(listCalls()[0]))).toBe(false);
    expect(filter()).toHaveValue("");
    expect(listCalls()).toHaveLength(1);
    all.unmount();

    fetchMock.mockClear();
    nav.query = "tracked=false";
    answer(() => one());
    const no = renderPage(null);
    await screen.findByText("SKU-1");
    expect(url(listCalls()[0])).toContain("tracked=false");
    no.unmount();

    fetchMock.mockClear();
    nav.query = "tracked=yes";
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(url(listCalls()[0])).toContain("tracked=true");
    expect(sessionStorage.length).toBe(0);
  });

  it("Т26. адрес важнее сохранённого выбора; значение из адреса не запоминается", async () => {
    sessionStorage.setItem(key, "");
    nav.query = "tracked=true";
    answer(() => one());
    renderPage(null);
    await screen.findByText("SKU-1");
    expect(url(listCalls()[0])).toContain("tracked=true");
    expect(sessionStorage.getItem(key)).toBe("");
  });

  it("Т27. ошибка первого ответа не снимает откат: «Обновить» с пустым ответом даёт «Все»", async () => {
    let calls = 0;
    answer((address) => {
      calls += 1;
      if (calls === 1) return jsonResponse(500, {});
      return hasTracked(address) ? empty() : one();
    });
    renderPage(null);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(filter()).toHaveValue("true");
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await screen.findByText("SKU-1");
    expect(hasTracked(url(listCalls().at(-1)!))).toBe(false);
    expect(filter()).toHaveValue("");
  });
});

describe("ProductsPage: загрузка каталога над таблицей (Т34)", () => {
  const connected = makeShop({ id: SHOP, connection_state: "connected", catalog_loading: false });

  it("после загрузки магазин каркаса обновлён, список перечитан с тем же фильтром", async () => {
    nav.query = "tracked=true";
    const fresh = makeShop({ id: SHOP, connection_state: "connected", bot_mode: "live" });
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      if (String(input).endsWith("/catalog-summary")) return Promise.resolve(summary());
      if (init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(200, { outcome: "synced", added: 1, updated: 0, hidden: 0, hiding_skipped: false, shop: fresh }),
        );
      }
      return Promise.resolve(jsonResponse(200, { items: [makeProduct()], total: 1 }));
    });
    const update = vi.fn();
    renderPage(connected, update);
    await screen.findByText("SKU-1");
    expect(listCalls()).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: t.ui.syncCatalog }));

    await waitFor(() => expect(update).toHaveBeenCalledWith(fresh));
    await waitFor(() => expect(listCalls()).toHaveLength(2));
    expect(url(listCalls()[1])).toBe(url(listCalls()[0]));
    expect(await screen.findByText(fill(t.ui.syncDone, { added: 1, updated: 0, hidden: 0 }))).toBeVisible();
    expect(
      fetchMock.mock.calls.filter((c) => method(c) === "POST" && url(c) === `/api/shops/${SHOP}/products/sync`),
    ).toHaveLength(1);
  });

  it.each([
    ["магазина в каркасе нет", null],
    ["магазин другой", makeShop({ id: "22222222-2222-4222-8222-222222222222", connection_state: "connected" })],
    ["магазин не подключён", makeShop({ id: SHOP, connection_state: "not_connected" })],
  ])("кнопки нет: %s", async (_name, shop) => {
    renderPage(shop);
    await screen.findByText("SKU-1");
    expect(screen.queryByRole("button", { name: t.ui.syncCatalog })).toBeNull();
  });
});

describe("ProductsPage: крошки (Т17, Т18)", () => {
  it("«Магазин» → «Товары»; ссылки «К странице магазина» нет", async () => {
    renderPage(null);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    expect(within(nav).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      t.ui.shopTitle,
      t.ui.productsTitle,
    ]);
    expect(within(nav).getAllByRole("listitem")[1]).toHaveAttribute("aria-current", "page");
    await screen.findByText("SKU-1");
    expect(screen.queryByRole("link", { name: t.ui.toShop })).toBeNull();
  });

  it("после ответа магазина первая крошка — «Магазин 30000001» со ссылкой на магазин", async () => {
    const base = fetchMock.getMockImplementation() as (i: unknown, o?: RequestInit) => Promise<Response>;
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) =>
      String(input) === `/api/shops/${SHOP}`
        ? Promise.resolve(jsonResponse(200, makeShop({ id: SHOP, merchant_uid: "30000001" })))
        : base(input, init),
    );
    renderPage(null);
    const link = await screen.findByRole("link", { name: fill(t.ui.crumbShop, { uid: "30000001" }) });
    expect(link).toHaveAttribute("href", `/shops/${SHOP}`);
  });
});

describe("ProductsPage: счётчик каталога (Т35)", () => {
  it("всего и отслеживается; имя заголовка не меняется", async () => {
    summary = () => jsonResponse(200, { total: 272, tracked: 5 });
    renderPage(null);
    expect(await screen.findByText(fill(t.ui.productsCount, { total: 272, tracked: 5 }))).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: t.ui.productsTitle })).toBeInTheDocument();
  });

  it("снято с продажи рядом со счётчиком; при нуле строки нет (Т47)", async () => {
    summary = () => jsonResponse(200, { total: 302, tracked: 1, off_sale: 15 });
    const shown = renderPage(null);
    expect(await screen.findByText("снято с продажи: 15")).toBeInTheDocument();
    shown.unmount();

    summary = () => jsonResponse(200, { total: 302, tracked: 1, off_sale: 0 });
    renderPage(null);
    await screen.findByText(fill(t.ui.productsCount, { total: 302, tracked: 1 }));
    expect(screen.queryByText(/снято с продажи/)).toBeNull();
  });

  it("каталог слишком велик — только отслеживаемые", async () => {
    summary = () => jsonResponse(200, { total: null, tracked: 3 });
    renderPage(null);
    expect(await screen.findByText(fill(t.ui.trackedCount, { n: 3 }))).toBeInTheDocument();
  });

  it("нет и числа отслеживаемых — ноль", async () => {
    summary = () => jsonResponse(200, { total: null, tracked: null });
    renderPage(null);
    expect(await screen.findByText(fill(t.ui.trackedCount, { n: 0 }))).toBeInTheDocument();
  });

  it("ошибка сводки — счётчика и сообщения нет, таблица показана", async () => {
    summary = () => jsonResponse(500, {});
    renderPage(null);
    await screen.findByText("SKU-1");
    await waitFor(() => expect(summaryCalls()).toHaveLength(1));
    expect(screen.queryByText(/Отслеживается: \d|·/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("после загрузки каталога сводка запрошена снова", async () => {
    const connected = makeShop({ id: SHOP, connection_state: "connected" });
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      if (String(input).endsWith("/catalog-summary")) return Promise.resolve(summary());
      if (init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(200, { outcome: "synced", added: 1, updated: 0, hidden: 0, hiding_skipped: false, shop: connected }),
        );
      }
      return Promise.resolve(jsonResponse(200, { items: [makeProduct()], total: 1 }));
    });
    renderPage(connected);
    await screen.findByText("SKU-1");
    await waitFor(() => expect(summaryCalls()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: t.ui.syncCatalog }));
    await waitFor(() => expect(summaryCalls()).toHaveLength(2));
  });
});
