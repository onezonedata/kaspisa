import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Product, ProductPage } from "@/api/types";
import { fill, refusalText, t } from "@/i18n";
import { COLUMNS_KEY, DEFAULT_PREFS, moveColumn, parseColumnPrefs } from "@/lib/columns";
import { formatDateTime, formatPrice } from "@/lib/format";
import { checkNotice } from "@/lib/product-view";
import { makeProduct } from "@/test/fixtures";
import { jsonResponse, sentBody, stubFetch } from "@/test/http";
import { ProductsTable } from "./ProductsTable";

const SHOP = makeProduct().shop_id;
let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  localStorage.clear();
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

function page(items: Product[], total = items.length): ProductPage {
  return { items, total };
}
const rows = (n: number, from = 1): Product[] =>
  Array.from({ length: n }, (_, i) =>
    makeProduct({ id: from + i, sku: `SKU-${from + i}`, title: `Товар ${from + i}` }),
  );
const listUrls = () =>
  fetchMock.mock.calls
    .filter((c) => (c[1] as RequestInit).method === "GET")
    .map((c) => c[0] as string);
const lastList = () => listUrls().at(-1) as string;
const row = (sku: string) => screen.getByText(sku).closest("tr") as HTMLElement;
const cell = (sku: string, column: string) => {
  const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
  const index = headers.indexOf(column);
  return within(row(sku)).getAllByRole("cell")[index];
};

describe("ProductsTable: правило показа цен (Т29)", () => {
  const data = {
    id: 5,
    sku: "A-1",
    current_price: 12990,
    position: 2,
    competitors_count: 5,
    first_place_price: 12500,
  };

  it("tracked false без данных — в четырёх ячейках «—»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ id: 5, sku: "A-1", tracked: false })])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    for (const column of [t.ui.colPrice, t.ui.colPosition, t.ui.colCompetitors, t.ui.colFirstPrice]) {
      expect(cell("A-1", column)).toHaveTextContent("—");
    }
  });

  it("tracked false с данными (прочитаны кнопкой) — значения показаны (ADR 0033)", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ ...data, tracked: false })])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    expect(cell("A-1", t.ui.colPrice).textContent).toBe(formatPrice(12990));
    expect(cell("A-1", t.ui.colPosition).textContent).toBe("2");
    expect(cell("A-1", t.ui.colCompetitors).textContent).toBe("5");
    expect(cell("A-1", t.ui.colFirstPrice).textContent).toBe(formatPrice(12500));
  });

  it("tracked true — значения показаны", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ ...data, tracked: true })])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    expect(cell("A-1", t.ui.colPrice).textContent).toBe(formatPrice(12990));
    expect(cell("A-1", t.ui.colPosition)).toHaveTextContent("2");
    expect(cell("A-1", t.ui.colCompetitors)).toHaveTextContent("5");
    expect(cell("A-1", t.ui.colFirstPrice).textContent).toBe(formatPrice(12500));
  });

  it("своего магазина нет среди прочитанных — позиция «20+» (ADR 0016)", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([makeProduct({ ...data, tracked: true, position: null, position_over: 20 })]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    expect(cell("A-1", t.ui.colPosition).textContent).toBe("20+");
  });

  it("tracked true и current_price null — «—»", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, page([makeProduct({ ...data, tracked: true, current_price: null })])),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    expect(cell("A-1", t.ui.colPrice)).toHaveTextContent("—");
  });

  it("отказ показан текстом с пометкой о повторе (Т35)", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([makeProduct({ id: 5, sku: "A-1", refusal_reason: "permanent:stock_counted" })]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    const problems = cell("A-1", t.ui.colRefusal);
    const badge = problems.querySelector('[data-status="check-problem"]') as HTMLElement;
    expect(badge).not.toBeNull();
    expect(badge.textContent).toBe(t.refusal.stock_counted);
    // Пометка о повторе — только в подсказке, в видимой плашке её нет.
    expect(badge.textContent).not.toContain(t.refusal.permanentNote);
    const button = within(problems).getByRole("button");
    expect(button).toHaveAccessibleDescription(refusalText("permanent:stock_counted"));
  });

  it("Т21. отказ без повтора — плашка без кнопки; нет отказа — пустая ячейка", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({ id: 5, sku: "A-1", refusal_reason: "stock_counted" }),
          makeProduct({ id: 6, sku: "A-2", refusal_reason: null }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("A-1");
    const withRefusal = cell("A-1", t.ui.colRefusal);
    expect(withRefusal.querySelector('[data-status="check-problem"]')).not.toBeNull();
    expect(within(withRefusal).queryByRole("button")).toBeNull();
    expect(cell("A-2", t.ui.colRefusal)).toBeEmptyDOMElement();
  });
});

describe("ProductsTable: выключатель «Отслеживать» (Т30)", () => {
  it("тело ровно {tracked:true}, строка обновляется из ответа", async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", tracked: true, current_price: 777 }))
          : jsonResponse(200, page(rows(2))),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-1" })));
    await vi.waitFor(() => expect(cell("SKU-1", t.ui.colPrice).textContent).toBe(formatPrice(777)));
    const patch = fetchMock.mock.calls.find((c) => (c[1] as RequestInit).method === "PATCH");
    expect(patch?.[0]).toBe(`/api/shops/${SHOP}/products/1`);
    expect(JSON.parse((patch?.[1] as RequestInit).body as string)).toEqual({ tracked: true });
    expect(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-1" }))).toBeChecked();
  });

  it("ответ 409 — переключатель вернулся, ошибка видна", async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(409, { code: "operation_not_allowed" })
          : jsonResponse(200, page(rows(1))),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const toggle = screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-1" }));
    fireEvent.click(toggle);
    expect(await screen.findByText(t.errors.operation_not_allowed)).toBeInTheDocument();
    expect(toggle).not.toBeChecked();
    expect(toggle).toBeEnabled();
  });
});

describe("ProductsTable: «глаз» отслеживания (Т31, ADR 0052)", () => {
  const twoRows = () =>
    page([
      makeProduct({ id: 1, sku: "SKU-1", tracked: true }),
      makeProduct({ id: 2, sku: "SKU-2", tracked: false }),
    ]);

  it("кнопка-переключатель: постоянное имя, состояние в aria-checked и title, текста состояния нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, twoRows()));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const on = within(row("SKU-1")).getByRole("switch", { name: "Отслеживать SKU-1" });
    const off = within(row("SKU-2")).getByRole("switch", { name: "Отслеживать SKU-2" });
    expect(on.tagName).toBe("BUTTON");
    expect(on).toHaveAttribute("aria-checked", "true");
    expect(on).toHaveAttribute("title", t.ui.trackedOn);
    expect(on).not.toHaveAttribute("data-tone");
    expect(off).toHaveAttribute("aria-checked", "false");
    expect(off).toHaveAttribute("title", t.ui.trackedOff);
    expect(off).toHaveAttribute("data-tone", "untracked");
    expect(within(row("SKU-1")).queryByText(t.ui.trackedOn)).toBeNull();
    expect(within(row("SKU-2")).queryByText(t.ui.trackedOff)).toBeNull();
    // Флажок выбора строки — другой элемент и другая роль.
    const pick = within(row("SKU-1")).getByRole("checkbox");
    expect(pick).not.toBe(on);
    expect(pick).not.toBeChecked();
  });

  it("нажатие шлёт PATCH {tracked:false}, после ответа aria-checked=false", async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", tracked: false }))
          : jsonResponse(200, twoRows()),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("switch", { name: "Отслеживать SKU-1" }));
    await vi.waitFor(() =>
      expect(screen.getByRole("switch", { name: "Отслеживать SKU-1" })).toHaveAttribute(
        "aria-checked",
        "false",
      ),
    );
    const patch = fetchMock.mock.calls.find((c) => (c[1] as RequestInit).method === "PATCH");
    expect(JSON.parse((patch?.[1] as RequestInit).body as string)).toEqual({ tracked: false });
  });

  it("заголовки «Выбор» и «Отслеживать» остаются в тексте (скрыты только визуально)", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, twoRows()));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toContain("Выбор");
    expect(headers).toContain("Отслеживать");
    for (const name of [t.ui.colSelect, t.ui.colTrack]) {
      expect(screen.getByText(name, { selector: "th span" })).toHaveClass("sr-only");
    }
  });
});

describe("ProductsTable: «Проблемы» (Т30, ADR 0052)", () => {
  it("заголовок «Проблемы», слова «Отказ» нет; подпись фильтра «Есть проблема»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(1))));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toContain("Проблемы");
    expect(headers).not.toContain("Отказ");
    expect(screen.getByLabelText("Есть проблема")).toBeInTheDocument();
  });
});

describe("ProductsTable: колонки (Т64)", () => {
  it("13 столбцов: «Товар» вместо «Артикул» и «Название», без «Автоснижение» и «Автоповышение», «Макс.» стала «Рек.»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ sku: "SKU-1" })], 1)));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toHaveLength(13);
    expect(headers).toContain("Товар");
    expect(headers).not.toContain("Артикул");
    expect(headers).not.toContain("Название");
    expect(headers).not.toContain("Автоснижение");
    expect(headers).not.toContain("Автоповышение");
    expect(headers).not.toContain("Макс.");
    expect(headers).toContain("Рек.");
    expect(within(row("SKU-1")).getAllByRole("cell")).toHaveLength(13);
  });
});

describe("ProductsTable: столбец «Товар» (Т32, ADR 0052)", () => {
  it("название — ссылка на карточку, артикул — в отдельном .sku", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(1))));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const product = cell("SKU-1", t.ui.colProduct);
    expect(product).toHaveClass("product-cell");
    const link = within(product).getByRole("link", { name: "Товар 1" });
    expect(link).toHaveAttribute("href", `/shops/${SHOP}/products/1`);
    const sku = product.querySelector(".sku");
    expect(sku).toHaveTextContent("SKU-1");
    expect(link).not.toContainElement(sku as HTMLElement);
  });
});

describe("ProductsTable: ссылка на сайт Kaspi (Т28, ADR 0052)", () => {
  const linkName = fill(t.ui.kaspiLinkRow, { sku: "SKU-1" });
  const product = () => [makeProduct({ id: 1, sku: "SKU-1", master_sku: "108382478" })];

  it("город магазина известен — ссылка-иконка в новой вкладке", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(product())));
    render(<ProductsTable shopId={SHOP} cityId="710000000" />);
    await screen.findByText("SKU-1");
    const link = within(row("SKU-1")).getByRole("link", { name: linkName });
    expect(link).toHaveAttribute("href", "https://kaspi.kz/shop/p/-108382478/?c=710000000");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link).toHaveAttribute("title", t.ui.kaspiLink);
  });

  it("у магазина нет города (null) — ссылка в Астану", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(product())));
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    expect(within(row("SKU-1")).getByRole("link", { name: linkName })).toHaveAttribute(
      "href",
      "https://kaspi.kz/shop/p/-108382478/?c=710000000",
    );
  });

  it("город неизвестен (магазин не загружен) — ссылки нет, на её месте невидимая заглушка", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(product())));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(within(row("SKU-1")).queryByRole("link", { name: linkName })).toBeNull();
    const stub = row("SKU-1").querySelector("span.ext-link");
    expect(stub).not.toBeNull();
    expect(stub).toHaveAttribute("aria-hidden", "true");
  });
});

const badgeOf = (sku: string) =>
  cell(sku, t.ui.colCheck).querySelector(".status-badge") as HTMLElement;
const tipOf = (sku: string) =>
  within(cell(sku, t.ui.colCheck)).getByRole("button") as HTMLElement;

describe("ProductsTable: проверка товара (Т28)", () => {
  it("отслеживаемый без границ — noBoundsShort с полным текстом в подсказке; с границами и причиной — текст словаря", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({ id: 1, sku: "SKU-1", tracked: true }),
          makeProduct({
            id: 2,
            sku: "SKU-2",
            tracked: true,
            min_price: 1000,
            max_price: 2000,
            skip_reason: "response_format",
            skipped_at: "2026-11-15T10:00:00Z",
          }),
          makeProduct({ id: 3, sku: "SKU-3", tracked: true, min_price: 1000, max_price: 2000 }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(badgeOf("SKU-1")).toHaveTextContent(t.ui.noBoundsShort);
    expect(badgeOf("SKU-1")).not.toHaveTextContent(t.ui.noBounds);
    expect(tipOf("SKU-1")).toHaveAccessibleDescription(t.ui.noBounds);
    expect(badgeOf("SKU-2")).toHaveTextContent(t.checkShort.skipped);
    expect(tipOf("SKU-2")).toHaveAccessibleDescription(t.skipReason.response_format);
    expect(badgeOf("SKU-3")).toHaveTextContent(t.checkShort.awaiting);
    expect(tipOf("SKU-3")).toHaveAccessibleDescription(t.ui.awaitingCheck);
    expect(cell("SKU-3", t.ui.colCheck)).not.toHaveTextContent(/последняя проверка/);
  });

  it("без границ с bounds_missing и цифрами — решение, время и цифры (Т33)", async () => {
    const at = "2026-11-15T10:00:00Z";
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({
            id: 1,
            sku: "SKU-1",
            tracked: true,
            decision_reason: "bounds_missing",
            last_checked_at: at,
            current_price: 2998,
            position: 3,
            competitors_count: 6,
            first_place_price: 2643,
          }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(badgeOf("SKU-1")).toHaveTextContent(t.ui.noBoundsShort);
    expect(tipOf("SKU-1")).toHaveAccessibleDescription("Цена не меняется: границы цены не заданы");
    expect(cell("SKU-1", t.ui.colCheck).querySelector("small")).toHaveTextContent(
      fill(t.ui.lastCheck, { time: formatDateTime(at) }),
    );
    expect(cell("SKU-1", t.ui.colPrice).textContent).toBe(formatPrice(2998));
    expect(cell("SKU-1", t.ui.colPosition).textContent).toBe("3");
    expect(cell("SKU-1", t.ui.colCompetitors).textContent).toBe("6");
    expect(cell("SKU-1", t.ui.colFirstPrice).textContent).toBe(formatPrice(2643));
  });

  it("у не отслеживаемого товара есть «Узнать цены» и нажатие обновляет строку (Т82)", async () => {
    const answer = makeProduct({
      id: 1,
      sku: "SKU-1",
      tracked: false,
      current_price: 2998,
      position: 3,
      competitors_count: 6,
      first_place_price: 2643,
      last_checked_at: "2026-11-22T10:00:00Z",
    });
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === "POST" && url.endsWith("/price-read")
          ? jsonResponse(200, answer)
          : jsonResponse(200, page([makeProduct({ id: 1, sku: "SKU-1" })])),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    for (const column of [t.ui.colPrice, t.ui.colPosition, t.ui.colCompetitors, t.ui.colFirstPrice]) {
      expect(cell("SKU-1", column)).toHaveTextContent("—");
    }
    fireEvent.click(within(cell("SKU-1", t.ui.colPriceRead)).getByRole("button", { name: t.ui.priceRead }));
    await waitFor(() => expect(cell("SKU-1", t.ui.colPrice).textContent).toBe(formatPrice(2998)));
    expect(cell("SKU-1", t.ui.colPosition).textContent).toBe("3");
    expect(cell("SKU-1", t.ui.colCompetitors).textContent).toBe("6");
    expect(cell("SKU-1", t.ui.colFirstPrice).textContent).toBe(formatPrice(2643));
    expect(cell("SKU-1", t.ui.colCheck).textContent).toContain(
      fill(t.ui.lastCheck, { time: formatDateTime("2026-11-22T10:00:00Z") }),
    );
    // В «Цены Kaspi» только кнопка; список не перезагружался.
    expect(cell("SKU-1", t.ui.colPriceRead).textContent).toBe(t.ui.priceRead);
    expect(listUrls().filter((u) => u.includes("/products"))).toHaveLength(1);
  });

  it("решение «не менять» и время проверки в строке (Т58)", async () => {
    const at = "2026-11-15T10:00:00Z";
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({
            id: 1,
            sku: "SKU-1",
            tracked: true,
            min_price: 600,
            max_price: 800,
            decision_reason: "own_offer_missing",
            last_checked_at: at,
          }),
          makeProduct({
            id: 2,
            sku: "SKU-2",
            tracked: true,
            min_price: 600,
            max_price: 800,
            decision_reason: "out_of_bounds",
            last_checked_at: at,
          }),
          makeProduct({ id: 3, sku: "SKU-3" }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const time = fill(t.ui.lastCheck, { time: formatDateTime(at) });
    expect(badgeOf("SKU-1")).toHaveTextContent(t.checkShort.noChange);
    expect(tipOf("SKU-1")).toHaveAccessibleDescription(new RegExp(t.reason.own_offer_missing));
    expect(cell("SKU-1", t.ui.colCheck).querySelector("small")).toHaveTextContent(time);
    expect(badgeOf("SKU-2")).toHaveTextContent(t.checkShort.noChange);
    expect(tipOf("SKU-2")).toHaveAccessibleDescription(new RegExp(t.reason.out_of_bounds));
    expect(cell("SKU-2", t.ui.colCheck).querySelector("small")).toHaveTextContent(time);
    expect(cell("SKU-3", t.ui.colCheck)).toBeEmptyDOMElement();
  });
});

describe("ProductsTable: подсказка о порядке (Т37)", () => {
  it("после переключения видна подсказка, строка на месте; «Обновить» её снимает", async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(200, makeProduct({ id: 2, sku: "SKU-2", tracked: true }))
          : jsonResponse(200, page(rows(2))),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(screen.queryByText(t.ui.orderHint)).toBeNull();
    fireEvent.click(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-2" })));
    expect(await screen.findByText(t.ui.orderHint)).toBeInTheDocument();
    const order = screen.getAllByRole("row").map((r) => r.textContent);
    expect(order[1]).toContain("SKU-1");
    expect(order[2]).toContain("SKU-2");
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await vi.waitFor(() => expect(screen.queryByText(t.ui.orderHint)).toBeNull());
  });
});

describe("ProductsTable: начальный фильтр", () => {
  it("initialTracked=true — запрос с tracked=true, в фильтре «Да»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(1))));
    render(<ProductsTable shopId={SHOP} initialTracked="true" />);
    await screen.findByText("SKU-1");
    expect(listUrls()[0]).toContain("tracked=true");
    expect(screen.getByLabelText(t.ui.filterTracked)).toHaveValue("true");
  });
});

describe("ProductsTable: быстрые переключения", () => {
  it("два ответа в обратном порядке — обе строки остаются включёнными", async () => {
    const resolvers = new Map<number, (r: Response) => void>();
    fetchMock.mockImplementation((url: string, init: RequestInit) => {
      if (init.method !== "PATCH") return Promise.resolve(jsonResponse(200, page(rows(2))));
      const id = Number(url.split("/").at(-1));
      return new Promise<Response>((resolve) => resolvers.set(id, resolve));
    });
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-1" })));
    fireEvent.click(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-2" })));
    await vi.waitFor(() => expect(resolvers.size).toBe(2));
    resolvers.get(2)?.(jsonResponse(200, makeProduct({ id: 2, sku: "SKU-2", tracked: true })));
    await vi.waitFor(() =>
      expect(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-2" }))).toBeChecked(),
    );
    resolvers.get(1)?.(jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", tracked: true })));
    await vi.waitFor(() =>
      expect(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-1" }))).toBeChecked(),
    );
    expect(screen.getByLabelText(fill(t.ui.trackToggle, { sku: "SKU-2" }))).toBeChecked();
  });
});

describe("ProductsTable: поиск и фильтры (Т31)", () => {
  beforeEach(() => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, page(rows(1), 120))));
  });

  it("первая загрузка — limit=50, offset=0", async () => {
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(lastList()).toBe(`/api/shops/${SHOP}/products?limit=50&offset=0`);
  });

  it("поиск по Enter передаёт q", async () => {
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const input = screen.getByLabelText(t.ui.searchLabel);
    expect(input).toHaveAttribute("maxlength", "100");
    fireEvent.change(input, { target: { value: "кабель" } });
    fireEvent.submit(input.closest("form") as HTMLFormElement);
    await vi.waitFor(() => expect(lastList()).toContain("q=%D0%BA%D0%B0%D0%B1%D0%B5%D0%BB%D1%8C"));
    expect(new URL(lastList(), "http://x").searchParams.get("q")).toBe("кабель");
    expect(lastList()).toContain("limit=50&offset=0");
  });

  it.each([
    [t.ui.filterTracked, "true", "tracked=true"],
    [t.ui.filterHasBounds, "false", "has_bounds=false"],
    [t.ui.filterHasRefusal, "true", "has_refusal=true"],
  ])("фильтр «%s» → %s", async (label, value, param) => {
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    await vi.waitFor(() => expect(lastList()).toContain(param));
  });

  it("«Все» убирает параметр", async () => {
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.change(screen.getByLabelText(t.ui.filterTracked), { target: { value: "true" } });
    await vi.waitFor(() => expect(lastList()).toContain("tracked=true"));
    fireEvent.change(screen.getByLabelText(t.ui.filterTracked), { target: { value: "" } });
    await vi.waitFor(() => expect(lastList()).not.toContain("tracked"));
  });

  it("со страницы 2 смена фильтра сбрасывает offset", async () => {
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(lastList()).toContain("offset=50"));
    fireEvent.change(screen.getByLabelText(t.ui.filterTracked), { target: { value: "true" } });
    await vi.waitFor(() => expect(lastList()).toContain("tracked=true"));
    expect(lastList()).toContain("offset=0");
  });
});

describe("ProductsTable: страницы (Т32) и пустой каталог", () => {
  it("1–50 из 120, «Назад» заблокирована; «Далее» → offset=50; на offset 100 «Далее» заблокирована", async () => {
    fetchMock.mockImplementation((url: string) => {
      const offset = Number(new URL(url, "http://x").searchParams.get("offset"));
      return Promise.resolve(
        jsonResponse(200, page(rows(Math.min(50, 120 - offset), offset + 1), 120)),
      );
    });
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(screen.getByText(fill(t.ui.pageRange, { a: 1, b: 50, total: 120 }))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t.ui.pagePrev })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await screen.findByText("SKU-51");
    expect(lastList()).toContain("offset=50");
    expect(screen.getByText(fill(t.ui.pageRange, { a: 51, b: 100, total: 120 }))).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await screen.findByText("SKU-101");
    expect(screen.getByRole("button", { name: t.ui.pageNext })).toBeDisabled();
  });

  it("пока грузится следующая страница, строки прежней не показаны и их нельзя выбрать", async () => {
    let finish: (r: Response) => void = () => {};
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, page(rows(3), 120)))
      .mockReturnValueOnce(new Promise<Response>((resolve) => (finish = resolve)));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(lastList()).toContain("offset=50"));
    expect(screen.queryByText("SKU-1")).toBeNull();
    expect(screen.queryByLabelText(t.ui.selectAll)).toBeNull();
    expect(screen.getByRole("button", { name: t.ui.refreshing })).toHaveAttribute("aria-disabled", "true");
    finish(jsonResponse(200, page(rows(1, 51), 120)));
    await screen.findByText("SKU-51");
  });

  it("опустевшая страница не пишет «51–50»", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, page(rows(1), 120)))
      .mockResolvedValue(jsonResponse(200, page([], 50)));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    expect(screen.queryByText(/51–50/)).toBeNull();
  });

  it("total 0 без фильтров — «Каталог не загружен» и ссылка на магазин", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([], 0)));
    render(<ProductsTable shopId={SHOP} />);
    expect(await screen.findByText(t.ui.catalogEmpty)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: t.ui.toShop })).toHaveAttribute("href", `/shops/${SHOP}`);
  });

  it("total 0 с фильтром — «Нет товаров»", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, page(rows(1), 1)))
      .mockResolvedValue(jsonResponse(200, page([], 0)));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.change(screen.getByLabelText(t.ui.filterTracked), { target: { value: "true" } });
    expect(await screen.findByText(t.ui.noProducts)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.catalogEmpty)).toBeNull();
  });
});

describe("ProductsTable: массовая правка (Т33, Т34)", () => {
  function setup(skipped = 0) {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(200, { updated: 2, skipped })
          : jsonResponse(200, page([makeProduct({ id: 7, sku: "S7" }), makeProduct({ id: 9, sku: "S9" }), makeProduct({ id: 11, sku: "S11" })], 120)),
      ),
    );
  }
  const pick = (sku: string) =>
    fireEvent.click(screen.getByLabelText(fill(t.ui.selectRow, { sku })));
  const bulkCalls = () =>
    fetchMock.mock.calls.filter((c) => (c[1] as RequestInit).method === "PATCH");

  const actions: [string, Record<string, boolean>][] = [
    [t.ui.bulkTrackOn, { tracked: true }],
    [t.ui.bulkTrackOff, { tracked: false }],
  ];

  it("Выбрано: 2; каждое действие — тело с одним полем; после успеха выбор снят, список перезапрошен", async () => {
    setup();
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    expect(screen.queryByText(fill(t.ui.bulkSelected, { n: 2 }))).toBeNull();
    pick("S7");
    pick("S9");
    expect(screen.getByText(fill(t.ui.bulkSelected, { n: 2 }))).toBeInTheDocument();

    for (const [label, changes] of actions) {
      const before = bulkCalls().length;
      const listsBefore = listUrls().length;
      fireEvent.click(screen.getByRole("button", { name: label }));
      await vi.waitFor(() => expect(bulkCalls().length).toBe(before + 1));
      const call = bulkCalls().at(-1) as unknown[];
      expect(call[0]).toBe(`/api/shops/${SHOP}/products`);
      expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({
        product_ids: [7, 9],
        changes,
      });
      await vi.waitFor(() => expect(listUrls().length).toBeGreaterThan(listsBefore));
      expect(screen.queryByText(fill(t.ui.bulkSelected, { n: 2 }))).toBeNull();
      expect(screen.getByText(fill(t.ui.bulkDone, { n: 2 }))).toBeInTheDocument();
      pick("S7");
      pick("S9");
    }
  });

  it.each([
    [2, true],
    [0, false],
  ])("skipped = %i: текст «Пропущено снятых с продажи» показан: %s (Т58)", async (skipped, shown) => {
    setup(skipped);
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    pick("S7");
    pick("S9");
    fireEvent.click(screen.getByRole("button", { name: t.ui.bulkTrackOn }));
    expect(await screen.findByText(fill(t.ui.bulkDone, { n: 2 }), { exact: false })).toBeInTheDocument();
    const text = fill(t.ui.bulkSkippedOffSale, { n: skipped });
    if (shown) expect(screen.getByText(text, { exact: false })).toBeInTheDocument();
    else expect(screen.queryByText(/Пропущено снятых/)).toBeNull();
  });

  it("шаг 5 → changes {step:5}; ключи changes — ровно один из допустимых, без границ", async () => {
    setup();
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    pick("S7");
    pick("S9");
    fireEvent.change(screen.getByLabelText(t.ui.bulkStepLabel), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.bulkStepApply }));
    await vi.waitFor(() => expect(bulkCalls().length).toBe(1));
    expect(sentBody(fetchMock, fetchMock.mock.calls.indexOf(bulkCalls()[0]))).toEqual({
      product_ids: [7, 9],
      changes: { step: 5 },
    });

    // свойство для всех действий-переключателей
    pick("S7");
    for (const [label] of actions) {
      fireEvent.click(screen.getByRole("button", { name: label }));
      await vi.waitFor(() => expect(screen.queryByText(fill(t.ui.bulkSelected, { n: 1 }))).toBeNull());
      pick("S7");
    }
    for (const call of bulkCalls()) {
      const keys = Object.keys(
        (JSON.parse((call[1] as RequestInit).body as string) as { changes: object }).changes,
      );
      expect(keys).toHaveLength(1);
      expect(["tracked", "step"]).toContain(keys[0]);
    }
  });

  it.each([
    ["0", t.ui.range],
    ["1.5", t.ui.invalidInt],
    ["", t.ui.required],
    ["100000001", t.ui.range],
  ])("шаг «%s» — запрос не уходит, текст у поля", async (value, text) => {
    setup();
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    pick("S7");
    const calls = fetchMock.mock.calls.length;
    fireEvent.change(screen.getByLabelText(t.ui.bulkStepLabel), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.bulkStepApply }));
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it("«выбрать все на странице» выбирает все строки; смена страницы снимает выбор", async () => {
    setup();
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    fireEvent.click(screen.getByLabelText(t.ui.selectAll));
    expect(screen.getByText(fill(t.ui.bulkSelected, { n: 3 }))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(lastListHas("offset=50")).toBe(true));
    expect(screen.queryByText(fill(t.ui.bulkSelected, { n: 3 }))).toBeNull();
  });

  it("404 — текст «Часть товаров не найдена, ничего не изменено»", async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(404, { code: "not_found" })
          : jsonResponse(200, page([makeProduct({ id: 7, sku: "S7" })])),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("S7");
    pick("S7");
    fireEvent.click(screen.getByRole("button", { name: t.ui.bulkTrackOn }));
    expect(await screen.findByText(t.ui.bulkNotFound)).toBeInTheDocument();
  });

  function lastListHas(part: string) {
    return lastList().includes(part);
  }
});

describe("ProductsTable: вид таблицы (Т22)", () => {
  const tracked = { tracked: true, min_price: 100, max_price: 200, decision_reason: "undercut_first" } as const;

  it("тон состояния в ячейке «Проверка», «Отслеживать» и «Проблемы»", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({ ...tracked, id: 1, sku: "T-1", position: 1 }),
          makeProduct({ ...tracked, id: 2, sku: "T-2", min_price: null }),
          makeProduct({ ...tracked, id: 3, sku: "T-3", decision_reason: null }),
          makeProduct({ id: 4, sku: "T-4", tracked: false }),
          makeProduct({ ...tracked, id: 5, sku: "T-5", refusal_reason: "kaspi_rejected" }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("T-1");
    const tone = (sku: string, column: string) =>
      cell(sku, column).querySelector("[data-tone]")?.getAttribute("data-tone") ?? null;
    expect(tone("T-1", t.ui.colCheck)).toBe("first");
    expect(tone("T-2", t.ui.colCheck)).toBe("nobounds");
    expect(tone("T-3", t.ui.colCheck)).toBe("pending");
    expect(tone("T-4", t.ui.colCheck)).toBeNull();
    expect(tone("T-4", t.ui.colTrack)).toBe("untracked");
    expect(tone("T-1", t.ui.colTrack)).toBeNull();
    expect(tone("T-5", t.ui.colRefusal)).toBe("problem");
  });

  it("цифровые колонки имеют класс num", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ ...tracked, sku: "N-1" })])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("N-1");
    for (const column of [
      t.ui.colMin,
      t.ui.colMax,
      t.ui.colStep,
      t.ui.colPrice,
      t.ui.colPosition,
      t.ui.colCompetitors,
      t.ui.colFirstPrice,
    ]) {
      expect(cell("N-1", column)).toHaveClass("num");
    }
  });

  it("выбранная строка помечена data-selected", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(2))));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByLabelText(fill(t.ui.selectRow, { sku: "SKU-1" })));
    expect(row("SKU-1")).toHaveAttribute("data-selected", "true");
    expect(row("SKU-2")).not.toHaveAttribute("data-selected");
  });
});

describe("ProductsTable: «Обновить» (Т47)", () => {
  it("на странице 2 с фильтром — повторный запрос с теми же параметрами", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, page(rows(1), 120))));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.change(screen.getByLabelText(t.ui.filterTracked), { target: { value: "true" } });
    await vi.waitFor(() => expect(lastList()).toContain("tracked=true"));
    fireEvent.click(await screen.findByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(lastList()).toContain("offset=50"));
    await screen.findByRole("button", { name: t.ui.refresh });
    const last = lastList();
    const count = listUrls().length;
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await vi.waitFor(() => expect(listUrls().length).toBe(count + 1));
    expect(lastList()).toBe(last);
    expect(last).toContain("tracked=true");
  });
});

describe("ProductsTable: меню «Столбцы» (Т35–Т39, Т52, Т53, ADR 0052)", () => {
  const headers = () => screen.getAllByRole("columnheader").map((h) => h.textContent);
  const stored = () => parseColumnPrefs(localStorage.getItem(COLUMNS_KEY));
  const up = (name: string) => screen.getByRole("button", { name: fill(t.ui.columnUp, { name }) });
  const down = (name: string) => screen.getByRole("button", { name: fill(t.ui.columnDown, { name }) });
  const summary = () => screen.getByText(t.ui.columnsMenu, { selector: "summary" });

  async function renderTable() {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(1))));
    const view = render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    return view;
  }

  it("Т35: «Выше: Мин.» ставит «Мин.» третьим, «Отслеживать» четвёртым; настройка сохранена", async () => {
    await renderTable();
    fireEvent.click(up(t.ui.colMin));
    expect(headers().slice(0, 4)).toEqual(["Выбор", "Товар", "Мин.", "Отслеживать"]);
    expect(stored()).toEqual(moveColumn(DEFAULT_PREFS, "min", -1));
  });

  it("Т36: снятие галочки «Шаг» убирает столбец; новая отрисовка читает сохранённое", async () => {
    const first = await renderTable();
    expect(headers()).toContain(t.ui.colStep);
    fireEvent.click(screen.getByRole("checkbox", { name: t.ui.colStep }));
    expect(headers()).not.toContain(t.ui.colStep);
    expect(within(row("SKU-1")).getAllByRole("cell")).toHaveLength(12);
    expect(stored().hidden).toEqual(["step"]);
    first.unmount();
    await renderTable();
    expect(headers()).not.toContain(t.ui.colStep);
  });

  it("Т37: «Сбросить» возвращает порядок, все 13 столбцов и удаляет ключ хранилища", async () => {
    await renderTable();
    fireEvent.click(up(t.ui.colMin));
    fireEvent.click(screen.getByRole("checkbox", { name: t.ui.colStep }));
    expect(headers()).toHaveLength(12);
    fireEvent.click(screen.getByRole("button", { name: t.ui.columnsReset }));
    expect(headers()).toHaveLength(13);
    expect(headers()[2]).toBe("Отслеживать");
    expect(headers()[3]).toBe("Мин.");
    expect(localStorage.getItem(COLUMNS_KEY)).toBeNull();
  });

  it("Т38: закреплённые столбцы нельзя скрыть или сдвинуть правкой хранилища; в меню их нет", async () => {
    localStorage.setItem(
      COLUMNS_KEY,
      JSON.stringify({ order: ["price", "select", "product"], hidden: ["select", "product"] }),
    );
    await renderTable();
    expect(headers().slice(0, 3)).toEqual(["Выбор", "Товар", "Текущая цена"]);
    expect(screen.queryByRole("checkbox", { name: t.ui.colSelect })).toBeNull();
    expect(screen.queryByRole("checkbox", { name: t.ui.colProduct })).toBeNull();
    expect(screen.getByText(t.ui.columnsPinnedHint)).toBeInTheDocument();
  });

  it("Т39: устаревшие ключи отбрасываются, остальные столбцы идут по умолчанию", async () => {
    localStorage.setItem(
      COLUMNS_KEY,
      JSON.stringify({ order: ["sku", "autoLower", "check"], hidden: ["sku", "title"] }),
    );
    await renderTable();
    expect(headers()).toHaveLength(13);
    expect(headers().slice(0, 3)).toEqual(["Выбор", "Товар", t.ui.colCheck]);
    expect(headers().slice(3)).toEqual([
      "Отслеживать",
      t.ui.colMin,
      t.ui.colMax,
      t.ui.colStep,
      t.ui.colPrice,
      t.ui.colPosition,
      t.ui.colCompetitors,
      t.ui.colFirstPrice,
      t.ui.colPriceRead,
      t.ui.colRefusal,
    ]);
  });

  it("Т52: на краю фокус остаётся на кнопке с aria-disabled, нажатие ничего не меняет", async () => {
    await renderTable();
    const minUp = up(t.ui.colMin);
    minUp.focus();
    fireEvent.click(minUp);
    expect(document.activeElement).toBe(up(t.ui.colMin));
    expect(up(t.ui.colMin)).toHaveAttribute("aria-disabled", "true");
    const order = headers();
    const saved = localStorage.getItem(COLUMNS_KEY);
    fireEvent.click(up(t.ui.colMin));
    expect(headers()).toEqual(order);
    expect(localStorage.getItem(COLUMNS_KEY)).toBe(saved);
    expect(document.activeElement).toBe(up(t.ui.colMin));
    for (const button of within(summary().closest("details") as HTMLElement).getAllByRole("button")) {
      expect(button).not.toHaveAttribute("disabled");
    }
    expect(down(t.ui.colRefusal)).toHaveAttribute("aria-disabled", "true");
    expect(down(t.ui.colMin)).not.toHaveAttribute("aria-disabled", "true");
  });

  it("Т53: Esc закрывает открытое меню и возвращает фокус на «Столбцы»; в закрытом ничего не делает", async () => {
    await renderTable();
    const details = summary().closest("details") as HTMLDetailsElement;
    details.open = true;
    const checkbox = screen.getByRole("checkbox", { name: t.ui.colStep });
    checkbox.focus();
    fireEvent.keyDown(checkbox, { key: "Escape" });
    expect(details.open).toBe(false);
    expect(document.activeElement).toBe(summary());
    summary().focus();
    fireEvent.keyDown(summary(), { key: "Escape" });
    expect(details.open).toBe(false);
    expect(document.activeElement).toBe(summary());
  });
});

describe("ProductsTable: короткий итог «Проверки» (Т10)", () => {
  const decided = {
    tracked: true,
    min_price: 1000,
    max_price: 2000,
    decision_reason: "undercut_first",
    decision_target_price: 1399,
    position: 2,
    last_checked_at: "2026-11-15T10:00:00Z",
  } as const;

  it("отправлено: кнопка с плашкой и суммой, описание — полный текст, время рядом", async () => {
    const sent = makeProduct({ ...decided, id: 1, sku: "SKU-1", decision_write: "sent" });
    fetchMock.mockResolvedValue(jsonResponse(200, page([sent])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const button = tipOf("SKU-1");
    expect(button).toHaveAccessibleName(
      new RegExp(`${t.checkShort.sent}.*${formatPrice(1399).replace(/\s/g, "\\s")}`),
    );
    expect(button).toHaveAccessibleDescription(checkNotice(sent)!);
    expect(badgeOf("SKU-1")).toHaveAttribute("data-status", "check-neutral");
    expect(cell("SKU-1", t.ui.colCheck).querySelector("small")).toHaveTextContent(
      fill(t.ui.lastCheck, { time: formatDateTime("2026-11-15T10:00:00Z") }),
    );
  });

  it("лимит записей — плашка «Не отправлено» тона notsent", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, page([makeProduct({ ...decided, id: 1, sku: "SKU-1", decision_write: "quota" })])),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(badgeOf("SKU-1")).toHaveAttribute("data-status", "check-notsent");
    expect(badgeOf("SKU-1")).toHaveTextContent(t.checkShort.notSent);
  });

  it("не отслеживается: ни кнопки, ни плашки", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, page([makeProduct({ id: 1, sku: "SKU-1", tracked: false })])),
    );
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    expect(within(cell("SKU-1", t.ui.colCheck)).queryByRole("button")).toBeNull();
    expect(badgeOf("SKU-1")).toBeNull();
  });
});

describe("ProductsTable: название и остановки Tab (Т2, Т8)", () => {
  it("Т2. у ссылки-названия title — полное название, имя ссылки то же", async () => {
    const title = `Длинное название товара ${"очень-длинное-слово ".repeat(10)}`.slice(0, 200);
    fetchMock.mockResolvedValue(jsonResponse(200, page([makeProduct({ id: 1, sku: "SKU-1", title })])));
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    const link = within(row("SKU-1")).getByRole("link", { name: title });
    expect(title).toHaveLength(200);
    expect(link).toHaveAttribute("title", title);
  });

  const stops = (sku: string) =>
    row(sku).querySelectorAll("a[href], button:not([disabled]), input").length;

  it("Т8. остановок Tab в строке: отслеживаемый с решением — 6, с отказом с повтором — 7, не отслеживаемый — 5", async () => {
    const decided = { tracked: true, min_price: 100, max_price: 200, decision_reason: "undercut_first" };
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        page([
          makeProduct({ id: 1, sku: "SKU-1", ...decided }),
          makeProduct({ id: 3, sku: "SKU-3", ...decided, refusal_reason: "permanent:stock_counted" }),
          makeProduct({ id: 2, sku: "SKU-2", tracked: false }),
        ]),
      ),
    );
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    expect(stops("SKU-1")).toBe(6);
    expect(stops("SKU-3")).toBe(7);
    expect(stops("SKU-2")).toBe(5);
  });
});

describe("ProductsTable: карточки на телефоне (Т31–Т33)", () => {
  type Listener = () => void;
  /** Подмена matchMedia: возвращает переключатель ширины. */
  function stubWidth(phone: boolean) {
    const listeners = new Set<Listener>();
    let matches = phone;
    vi.stubGlobal("matchMedia", (query: string) => ({
      get matches() {
        return matches;
      },
      media: query,
      addEventListener: (_: string, l: Listener) => listeners.add(l),
      removeEventListener: (_: string, l: Listener) => listeners.delete(l),
    }));
    return (next: boolean) => {
      matches = next;
      act(() => listeners.forEach((l) => l()));
    };
  }

  const three = (): Product[] => [
    makeProduct({
      id: 1,
      sku: "SKU-1",
      title: "Первый товар",
      tracked: true,
      min_price: 1000,
      max_price: 2000,
      decision_reason: "undercut_first",
      decision_target_price: 1399,
      decision_write: "sent",
      position: 2,
      refusal_reason: "permanent:stock_counted",
      last_checked_at: "2026-11-15T10:00:00Z",
    }),
    makeProduct({ id: 2, sku: "SKU-2", title: "Второй товар", tracked: true, min_price: null, max_price: null }),
    makeProduct({
      id: 3,
      sku: "SKU-3",
      title: "Третий товар",
      tracked: false,
      current_price: 2998,
      position: 3,
    }),
  ];
  const cards = () => within(screen.getByRole("list")).getAllByRole("listitem");

  it("Т31. нет таблицы; карточка: ссылка, артикул, глаз, цена, позиция, плашки, время", async () => {
    stubWidth(true);
    fetchMock.mockResolvedValue(jsonResponse(200, page(three())));
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    expect(screen.queryByRole("table")).toBeNull();
    expect(cards()).toHaveLength(3);

    const [first, , third] = cards();
    const links = within(first).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAccessibleName("Первый товар");
    expect(links[0]).toHaveAttribute("href", `/shops/${SHOP}/products/1`);
    expect(links[0]).toHaveAttribute("title", "Первый товар");
    expect(within(first).getByText("SKU-1")).toBeInTheDocument();
    expect(within(first).getByRole("switch", { name: fill(t.ui.trackToggle, { sku: "SKU-1" }) })).toBeInTheDocument();
    expect(first.querySelector('[data-status="check-neutral"]')).not.toBeNull();
    expect(first.querySelector('[data-status="check-problem"]')).toHaveTextContent(
      refusalText("permanent:stock_counted"),
    );
    expect(within(first).getByText(new RegExp(formatDateTime("2026-11-15T10:00:00Z")))).toBeInTheDocument();

    const dd = (card: HTMLElement, label: string) => within(card).getByText(label).nextElementSibling;
    expect(dd(third, t.ui.colPrice)?.textContent).toBe(formatPrice(2998));
    expect(dd(third, t.ui.colPosition)).toHaveTextContent("3");
    expect(third.querySelector('[data-status^="check-"]')).toBeNull();

    expect(screen.queryByRole("button", { name: t.ui.priceRead })).toBeNull();
    expect(screen.queryByRole("link", { name: fill(t.ui.kaspiLinkRow, { sku: "SKU-1" }) })).toBeNull();
    expect(document.querySelector(".tip-trigger")).toBeNull();
    expect(screen.queryByText(t.ui.columnsMenu)).toBeNull();
  });

  it("Т31. карточка с решением показывает сумму рядом с плашкой; без суммы и без решения её нет", async () => {
    stubWidth(true);
    fetchMock.mockResolvedValue(jsonResponse(200, page(three())));
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    const [first, second, third] = cards();
    // Сырая строка: toHaveTextContent схлопывает неразрывный пробел.
    expect(first.querySelector(".product-card-badges .num")?.textContent).toBe(formatPrice(1399));
    expect(second.querySelector(".product-card-badges .num")).toBeNull();
    expect(third.querySelector(".product-card-badges")).toBeNull();
  });

  it("Т32. флажок карточки отражает выбор: отмечен и подсвечен, после снятия — нет", async () => {
    stubWidth(true);
    fetchMock.mockResolvedValue(jsonResponse(200, page(three())));
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    const box = screen.getByRole("checkbox", { name: fill(t.ui.selectRow, { sku: "SKU-2" }) });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    expect(box).toBeChecked();
    expect(cards()[1]).toHaveAttribute("data-selected", "true");
    expect(cards()[0]).not.toHaveAttribute("data-selected");
    fireEvent.click(box);
    expect(box).not.toBeChecked();
    expect(cards()[1]).not.toHaveAttribute("data-selected");
  });

  it("Т32. выбор и глаз работают; смена ширины на компьютер сохраняет выбор", async () => {
    const setPhone = stubWidth(true);
    fetchMock.mockImplementation((url: string, init: RequestInit) =>
      Promise.resolve(
        init.method === "PATCH"
          ? jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", tracked: false }))
          : jsonResponse(200, page(three())),
      ),
    );
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    const bulk = (n: number) => fill(t.ui.bulkSelected, { n });

    fireEvent.click(screen.getByRole("checkbox", { name: fill(t.ui.selectRow, { sku: "SKU-1" }) }));
    expect(screen.getByText(bulk(1))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: t.ui.selectAll }));
    expect(screen.getByText(bulk(3))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: t.ui.selectAll }));
    expect(screen.queryByText(bulk(3))).toBeNull();
    expect(screen.queryByText(/Выбрано/)).toBeNull();

    fireEvent.click(screen.getByRole("switch", { name: fill(t.ui.trackToggle, { sku: "SKU-1" }) }));
    await vi.waitFor(() => expect(fetchMock.mock.calls.some((c) => (c[1] as RequestInit).method === "PATCH")).toBe(true));
    const patch = fetchMock.mock.calls.find((c) => (c[1] as RequestInit).method === "PATCH");
    expect(patch?.[0]).toBe(`/api/shops/${SHOP}/products/1`);
    expect(JSON.parse((patch?.[1] as RequestInit).body as string)).toEqual({ tracked: false });

    fireEvent.click(screen.getByRole("checkbox", { name: fill(t.ui.selectRow, { sku: "SKU-2" }) }));
    setPhone(false);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(document.querySelector(".product-cards")).toBeNull();
    expect(screen.getByText(bulk(1))).toBeInTheDocument();
    expect(within(row("SKU-2")).getByRole("checkbox")).toBeChecked();
  });

  it("Т32а. фильтр без совпадений: карточек нет и «Выбрать все на странице» не выводится", async () => {
    stubWidth(true);
    fetchMock.mockImplementation((url: string) =>
      Promise.resolve(jsonResponse(200, page(url.includes("q=") ? [] : three()))),
    );
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    expect(screen.getByRole("checkbox", { name: t.ui.selectAll })).toBeInTheDocument();
    const input = screen.getByLabelText(t.ui.searchLabel);
    fireEvent.change(input, { target: { value: "нет такого" } });
    fireEvent.submit(input.closest("form") as HTMLFormElement);
    // Ждём итог запроса: пустой список карточек уже на экране, загрузка закончилась.
    await vi.waitFor(() => {
      expect(screen.getByRole("list")).toBeInTheDocument();
      expect(within(screen.getByRole("list")).queryAllByRole("listitem")).toHaveLength(0);
    });
    expect(screen.queryByRole("checkbox", { name: t.ui.selectAll })).toBeNull();
  });

  it("Т33. без matchMedia — таблица и меню «Столбцы», карточек нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(three())));
    render(<ProductsTable shopId={SHOP} cityId={null} />);
    await screen.findByText("SKU-1");
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(document.querySelector(".product-cards")).toBeNull();
    expect(screen.getByText(t.ui.columnsMenu)).toBeInTheDocument();
  });
});


describe("ProductsTable: автообновление (Т36, Т37)", () => {
  let visibility: "visible" | "hidden";
  const settle = (ms = 0) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  const sent = (n: number, from = 1) =>
    Array.from({ length: n }, (_, i) =>
      makeProduct({ id: from + i, sku: `SKU-${from + i}`, title: `Товар ${from + i}`, decision_write: "sent" }),
    );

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

  it("строка с decision_write sent: через 30 с повторный запрос с теми же параметрами; ввод и выбор целы", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(sent(2))));
    render(<ProductsTable shopId={SHOP} />);
    await settle();
    expect(listUrls()).toHaveLength(1);
    fireEvent.change(screen.getByPlaceholderText(t.ui.searchLabel), { target: { value: "кабель" } });
    fireEvent.click(screen.getByLabelText(fill(t.ui.selectRow, { sku: "SKU-1" })));
    await settle(29_999);
    expect(listUrls()).toHaveLength(1);
    await settle(1);
    expect(listUrls()).toHaveLength(2);
    expect(listUrls()[1]).toBe(listUrls()[0]);
    expect(screen.getByPlaceholderText(t.ui.searchLabel)).toHaveValue("кабель");
    expect(screen.getByLabelText(fill(t.ui.selectRow, { sku: "SKU-1" }))).toBeChecked();
  });

  it("без строк sent за 120 с повторов нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(rows(2))));
    render(<ProductsTable shopId={SHOP} />);
    await settle(120_000);
    expect(listUrls()).toHaveLength(1);
  });

  it("вкладка скрыта: повторов нет", async () => {
    visibility = "hidden";
    fetchMock.mockResolvedValue(jsonResponse(200, page(sent(1))));
    render(<ProductsTable shopId={SHOP} />);
    await settle(120_000);
    expect(listUrls()).toHaveLength(1);
  });

  it("идёт переключение отслеживания в строке: срабатывание пропускается", async () => {
    let finish: (r: Response) => void = () => {};
    fetchMock.mockImplementation((_url: string, init: RequestInit) =>
      init.method === "PATCH"
        ? new Promise<Response>((resolve) => (finish = resolve))
        : Promise.resolve(jsonResponse(200, page(sent(1)))),
    );
    render(<ProductsTable shopId={SHOP} />);
    await settle();
    fireEvent.click(screen.getByRole("switch", { name: fill(t.ui.trackToggle, { sku: "SKU-1" }) }));
    await settle(60_000);
    expect(listUrls()).toHaveLength(1);
    finish(jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", decision_write: "sent", tracked: true })));
    await settle(0);
  });

  it("ответ переключения отслеживания во время загрузки новой страницы не отбрасывает её ответ (ревью, п. 1)", async () => {
    vi.useRealTimers();
    let finishPatch: (r: Response) => void = () => {};
    let finishPage2: (r: Response) => void = () => {};
    fetchMock.mockImplementation((url: string, init: RequestInit) => {
      if (init.method === "PATCH") return new Promise<Response>((r) => (finishPatch = r));
      if (url.includes("offset=50")) return new Promise<Response>((r) => (finishPage2 = r));
      return Promise.resolve(jsonResponse(200, page(rows(3), 120)));
    });
    render(<ProductsTable shopId={SHOP} />);
    await screen.findByText("SKU-1");
    fireEvent.click(screen.getByRole("switch", { name: fill(t.ui.trackToggle, { sku: "SKU-1" }) }));
    fireEvent.click(screen.getByRole("button", { name: t.ui.pageNext }));
    await vi.waitFor(() => expect(lastList()).toContain("offset=50"));
    finishPatch(jsonResponse(200, makeProduct({ id: 1, sku: "SKU-1", tracked: true })));
    await Promise.resolve();
    finishPage2(jsonResponse(200, page(rows(1, 51), 120)));
    expect(await screen.findByText("SKU-51")).toBeInTheDocument();
    expect(screen.queryByText("SKU-1")).toBeNull();
  });

  it("серия не длиннее 20 срабатываний", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, page(sent(1))));
    render(<ProductsTable shopId={SHOP} />);
    await settle(15 * 60_000);
    expect(listUrls()).toHaveLength(21);
  });

  it("Т37: выбраны 1 и 2, перечитывание вернуло страницу без 2 — «Выбрано: 1», действие только с id 1", async () => {
    let lists = 0;
    fetchMock.mockImplementation((_url: string, init: RequestInit) => {
      if (init.method === "PATCH") return Promise.resolve(jsonResponse(200, { updated: 1, skipped: 0 }));
      lists += 1;
      return Promise.resolve(jsonResponse(200, page(lists === 1 ? sent(2) : sent(1))));
    });
    render(<ProductsTable shopId={SHOP} />);
    await settle();
    fireEvent.click(screen.getByLabelText(fill(t.ui.selectRow, { sku: "SKU-1" })));
    fireEvent.click(screen.getByLabelText(fill(t.ui.selectRow, { sku: "SKU-2" })));
    expect(screen.getByText(fill(t.ui.bulkSelected, { n: 2 }))).toBeInTheDocument();
    await settle(30_000);
    expect(screen.getByText(fill(t.ui.bulkSelected, { n: 1 }))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: t.ui.bulkTrackOn }));
    await settle();
    const patch = fetchMock.mock.calls.findIndex((c) => (c[1] as RequestInit).method === "PATCH");
    expect(sentBody(fetchMock, patch)).toEqual({ product_ids: [1], changes: { tracked: true } });
  });
});
