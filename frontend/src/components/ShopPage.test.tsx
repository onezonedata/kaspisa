import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fill, t } from "@/i18n";
import { makeShop } from "@/test/fixtures";
import { jsonResponse, type stubFetch } from "@/test/http";
import { ShopPage } from "./ShopPage";
import { ShellShopProvider, ShellUserProvider } from "./shell-shop";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ shopId: "11111111-1111-4111-8111-111111111111" }),
}));

// Справочник городов отвечает отдельно: fetchMock видит только запросы магазина,
// поэтому порядок ответов и число вызовов в тестах не зависят от /api/cities.
let fetchMock: ReturnType<typeof stubFetch>;
let citiesCalls: number;
let citiesResponse: () => Response;
beforeEach(() => {
  fetchMock = vi.fn();
  citiesCalls = 0;
  citiesResponse = () => jsonResponse(200, []);
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    if (url === "/api/cities") {
      citiesCalls += 1;
      return Promise.resolve(citiesResponse());
    }
    return (fetchMock as unknown as (u: string, i?: RequestInit) => Promise<Response>)(url, init);
  });
});
afterEach(() => vi.unstubAllGlobals());

const ID = "11111111-1111-4111-8111-111111111111";
const halted = () =>
  makeShop({
    connection_state: "connected",
    merchant_uid: "30000001",
    halt_reason: "write_errors",
    halted_at: "2026-11-15T09:00:00Z",
  });

describe("ShopPage: остановка бота (Т24)", () => {
  it("«Подключён» и «Бот остановлен» видны одновременно; остановку можно снять", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, halted()))
      .mockResolvedValueOnce(jsonResponse(200, { ...halted(), halt_reason: null, halted_at: null }));
    render(<ShopPage />);
    expect(await screen.findByText(t.connectionState.connected)).toBeInTheDocument();
    expect(
      screen.getByText(`${t.ui.haltedPrefix}: ${t.haltReason.write_errors}`),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: t.ui.clearHalt }));
    await vi.waitFor(() => expect(screen.queryByText(new RegExp(t.ui.haltedPrefix))).toBeNull());
    expect(fetchMock.mock.calls[1][0]).toBe(`/api/shops/${ID}/halt/clear`);
    expect((fetchMock.mock.calls[1][1] as RequestInit).method).toBe("POST");
    expect(screen.queryByText(new RegExp(t.ui.haltedPrefix))).toBeNull();
    expect(screen.getByText(t.connectionState.connected)).toBeInTheDocument();
  });

  it("без halt_reason баннера нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    render(<ShopPage />);
    await screen.findByText(t.connectionState.connected);
    expect(screen.queryByText(new RegExp(t.ui.haltedPrefix))).toBeNull();
  });

  it("при login_errors есть подсказка, что повторное подключение остановку не снимает", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ halt_reason: "login_errors" })));
    render(<ShopPage />);
    expect(await screen.findByText(t.ui.haltLoginHint)).toBeInTheDocument();
  });
});

describe("ShopPage: запрет записи на сервере (Т29)", () => {
  it("server_dry_run = true — баннер о запрете, баннера об обработчике нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ bot_mode: "live", server_dry_run: true })));
    render(<ShopPage />);
    expect(await screen.findByText(t.ui.bannerServerDryRun)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.bannerWorkerSilent)).toBeNull();
  });

  it("server_dry_run = null — баннер «Обработчик не отвечает»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ server_dry_run: null })));
    render(<ShopPage />);
    expect(await screen.findByText(t.ui.bannerWorkerSilent)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.bannerServerDryRun)).toBeNull();
  });

  it("server_dry_run = false — баннеров нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ bot_mode: "live", server_dry_run: false })));
    render(<ShopPage />);
    await screen.findByText(t.connectionState.not_connected);
    expect(screen.queryByText(t.ui.bannerServerDryRun)).toBeNull();
    expect(screen.queryByText(t.ui.bannerWorkerSilent)).toBeNull();
  });
});

describe("ShopPage: «Обновить» (Т47)", () => {
  it("перечитывает магазин и показывает новый halt_reason", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, makeShop()))
      .mockResolvedValueOnce(jsonResponse(200, makeShop({ halt_reason: "store_anomalies" })));
    render(<ShopPage />);
    await screen.findByText(t.connectionState.not_connected);
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    expect(
      await screen.findByText(`${t.ui.haltedPrefix}: ${t.haltReason.store_anomalies}`),
    ).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe(`/api/shops/${ID}`);
  });

  it("404 при загрузке — нейтральный текст", async () => {
    fetchMock.mockResolvedValue(jsonResponse(404, { code: "not_found" }));
    render(<ShopPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(t.errors.not_found);
  });
});

describe("ShopPage: сводка каталога (П1)", () => {
  it("у подключённого магазина с каталогом видны число товаров и отслеживаемые; «Обновить» перечитывает сводку", async () => {
    const shop = makeShop({
      connection_state: "connected",
      catalog_synced_at: "2026-11-15T10:00:00Z",
    });
    fetchMock.mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith("/catalog-summary")
          ? jsonResponse(200, { total: 272, tracked: 1 })
          : jsonResponse(200, shop),
      ),
    );
    render(<ShopPage />);
    expect(await screen.findByText(/Товаров в каталоге: 272/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Отслеживается: 1" })).toHaveAttribute(
      "href",
      `/shops/${ID}/products?tracked=true`,
    );
    const summaryCalls = () =>
      fetchMock.mock.calls.filter((c) => String(c[0]).endsWith("/catalog-summary")).length;
    expect(summaryCalls()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await vi.waitFor(() => expect(summaryCalls()).toBe(2));
  });
});

describe("ShopPage: каталог загружается", () => {
  it("статус «Каталог загружается» один, кнопка загрузки отключена", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, makeShop({ connection_state: "connected", catalog_loading: true })),
    );
    render(<ShopPage />);
    expect(await screen.findByRole("button", { name: t.ui.syncCatalog })).toBeDisabled();
    expect(screen.getAllByText(t.ui.catalogLoading)).toHaveLength(1);
    expect(
      screen.getAllByRole("status").filter((n) => n.textContent === t.ui.catalogLoading),
    ).toHaveLength(1);
  });
});

describe("ShopPage: список городов (Т26, ADR 0052)", () => {
  const options = () =>
    within(screen.getByLabelText(t.ui.cityLabel))
      .getAllByRole("option")
      .map((o) => o.textContent);

  it("справочник недоступен (500) — форма без ошибки, пункты: код магазина и «Другой код»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "750000000" })));
    citiesResponse = () => jsonResponse(500, { code: "internal_error" });
    render(<ShopPage />);
    await screen.findByLabelText(t.ui.cityLabel);
    await vi.waitFor(() => expect(citiesCalls).toBe(1));
    expect(options()).toEqual(["750000000", t.ui.cityOther]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("три города из справочника попадают в список", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "750000000" })));
    citiesResponse = () =>
      jsonResponse(200, [
        { city_id: "710000000", name: "Астана" },
        { city_id: "750000000", name: "Алматы" },
        { city_id: "591010000", name: "Петропавловск" },
      ]);
    render(<ShopPage />);
    await screen.findByLabelText(t.ui.cityLabel);
    await vi.waitFor(() => expect(options()).toContain("Алматы — 750000000"));
    expect(options()).toEqual([
      "Астана — 710000000",
      "Алматы — 750000000",
      "Петропавловск — 591010000",
      t.ui.cityOther,
    ]);
  });
});

describe("ShopPage: каталог", () => {
  it("у подключённого магазина есть кнопка загрузки каталога, у неподключённого нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    const { unmount } = render(<ShopPage />);
    expect(await screen.findByRole("button", { name: t.ui.syncCatalog })).toBeInTheDocument();
    unmount();
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop()));
    render(<ShopPage />);
    await screen.findByText(t.connectionState.not_connected);
    expect(screen.queryByRole("button", { name: t.ui.syncCatalog })).toBeNull();
  });
});

describe("ShopPage: каркас (Т19)", () => {
  const OTHER = "22222222-2222-4222-8222-222222222222";
  const productsHref = `/shops/${ID}/products`;
  const journalHref = `/shops/${ID}/journal`;

  it("без магазина в меню ссылки на товары и журнал есть", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    render(
      <ShellShopProvider value={{ shop: null, update: vi.fn() }}>
        <ShopPage />
      </ShellShopProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.getByRole("link", { name: t.ui.toProducts })).toHaveAttribute("href", productsHref);
    expect(screen.getByRole("link", { name: t.ui.toJournal })).toHaveAttribute("href", journalHref);
  });

  it("пока список магазинов каркаса не пришёл, ссылок нет: они не исчезнут и не сдвинут страницу (Н14)", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    render(
      <ShellShopProvider value={{ shop: null, pending: true, update: vi.fn() }}>
        <ShopPage />
      </ShellShopProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.queryByRole("link", { name: t.ui.toProducts })).toBeNull();
    expect(screen.queryByRole("link", { name: t.ui.toJournal })).toBeNull();
  });

  it("при другом магазине в меню ссылки на товары и журнал есть", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    render(
      <ShellShopProvider value={{ shop: makeShop({ id: OTHER }), update: vi.fn() }}>
        <ShopPage />
      </ShellShopProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.getByRole("link", { name: t.ui.toProducts })).toHaveAttribute("href", productsHref);
    expect(screen.getByRole("link", { name: t.ui.toJournal })).toHaveAttribute("href", journalHref);
  });

  it("если магазин меню этот же, ссылок нет — их заменяет меню", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ connection_state: "connected" })));
    render(
      <ShellShopProvider value={{ shop: makeShop({ id: ID }), update: vi.fn() }}>
        <ShopPage />
      </ShellShopProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.queryByRole("link", { name: t.ui.toProducts })).toBeNull();
    expect(screen.queryByRole("link", { name: t.ui.toJournal })).toBeNull();
    expect(screen.queryByRole("link", { name: t.ui.productsLink })).toBeNull();
    expect(screen.queryByRole("link", { name: t.ui.navPriceJournal })).toBeNull();
  });

  it("сообщает каркасу загруженный магазин и магазин после сохранения режима", async () => {
    const update = vi.fn();
    const loaded = makeShop({ city_id: "750000000", bot_mode: "off" });
    fetchMock
      .mockResolvedValueOnce(jsonResponse(200, loaded))
      .mockResolvedValueOnce(jsonResponse(200, { ...loaded, bot_mode: "dry_run" }));
    render(
      <ShellShopProvider value={{ shop: null, update }}>
        <ShopPage />
      </ShellShopProvider>,
    );
    await screen.findByLabelText(t.botMode.dry_run);
    expect(update).toHaveBeenCalledWith(loaded);
    // Режим сохраняется сразу при выборе, кнопка «Сохранить» формы не нужна.
    fireEvent.click(screen.getByLabelText(t.botMode.dry_run));
    await vi.waitFor(() =>
      expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ bot_mode: "dry_run" })),
    );
  });
});

describe("ShopPage: удаление магазина только администратору (Т40)", () => {
  it("обычный пользователь не видит кнопку, администратор видит", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, halted())));
    const staff = render(
      <ShellUserProvider isAdmin={false}>
        <ShopPage />
      </ShellUserProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.queryByRole("button", { name: t.ui.deleteShop })).toBeNull();
    staff.unmount();

    render(
      <ShellUserProvider isAdmin>
        <ShopPage />
      </ShellUserProvider>,
    );
    expect(await screen.findByRole("button", { name: t.ui.deleteShop })).toBeInTheDocument();
  });
});

describe("ShopPage: порядок блоков (Т3, Т14)", () => {
  const follows = (a: Element, b: Element) =>
    Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

  it("Т3: «Режим бота» — после баннеров, до подключения и «Правил цены»; радиокнопок режима в форме нет", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        200,
        makeShop({ connection_state: "connected", server_dry_run: true, bot_mode: "dry_run", city_id: "750000000" }),
      ),
    );
    render(<ShopPage />);
    const group = await screen.findByRole("radiogroup", { name: t.ui.botModeLabel });
    const banner = screen.getByText(t.ui.bannerServerDryRun);
    const connection = screen.getByText(t.connectionState.connected);
    const rules = screen.getByRole("heading", { name: t.ui.priceRulesTitle });
    expect(follows(banner, group)).toBe(true);
    expect(follows(group, connection)).toBe(true);
    expect(follows(group, rules)).toBe(true);
    const form = rules.closest("form") as HTMLFormElement;
    expect(within(form).queryByRole("radio", { name: t.botMode.live })).toBeNull();
    expect(within(group).getAllByRole("radio")).toHaveLength(3);
  });

  it("Т14: у администратора «Удалить магазин» в «Опасной зоне» — последней секции main", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, halted()));
    render(
      <ShellUserProvider isAdmin>
        <ShopPage />
      </ShellUserProvider>,
    );
    const button = await screen.findByRole("button", { name: t.ui.deleteShop });
    const sections = Array.from(document.querySelectorAll("main section"));
    const last = sections[sections.length - 1];
    expect(last).toHaveClass("danger-zone");
    expect(last).toContainElement(button);
    expect(within(last as HTMLElement).getByRole("heading", { name: t.ui.dangerZoneTitle })).toBeInTheDocument();
  });

  it("Т14: у не-администратора секции «Опасная зона» нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, halted()));
    render(
      <ShellUserProvider isAdmin={false}>
        <ShopPage />
      </ShellUserProvider>,
    );
    await screen.findByText(t.connectionState.connected);
    expect(screen.queryByRole("heading", { name: t.ui.dangerZoneTitle })).toBeNull();
    expect(document.querySelector(".danger-zone")).toBeNull();
  });
});

describe("ShopPage: режим и форма не мешают друг другу (Т10, Т49)", () => {
  const base = () => makeShop({ city_id: "750000000", bot_mode: "off", default_step: 1 });
  const stepField = () => screen.getByLabelText(t.ui.defaultStepLabel);
  const save = () => screen.getByRole("button", { name: t.ui.save });

  /** GET отвечает сразу; PATCH ждёт, пока тест не вызовет resolve. */
  function pendingPatch(reply: () => unknown) {
    let resolve: () => void = () => {};
    const gate = new Promise<void>((r) => (resolve = r));
    fetchMock.mockImplementation((_url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") return gate.then(() => jsonResponse(200, reply()));
      return Promise.resolve(jsonResponse(200, base()));
    });
    return resolve;
  }
  const patches = () =>
    fetchMock.mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === "PATCH");

  it("Т10: набранный шаг переживает смену режима; «Сохранить» остаётся активной", async () => {
    fetchMock.mockImplementation((_url: string, init?: RequestInit) =>
      Promise.resolve(
        jsonResponse(200, init?.method === "PATCH" ? { ...base(), bot_mode: "dry_run" } : base()),
      ),
    );
    render(<ShopPage />);
    await screen.findByRole("radiogroup", { name: t.ui.botModeLabel });
    fireEvent.change(stepField(), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("radio", { name: t.botMode.dry_run }));
    await vi.waitFor(() => expect(screen.getByRole("radio", { name: t.botMode.dry_run })).toBeChecked());
    expect(stepField()).toHaveValue("7");
    expect(save()).toBeEnabled();
    expect(screen.queryByText(t.ui.formServerChanged)).toBeNull();
  });

  it("Т49: пока идёт PATCH формы, выбор режима запроса не шлёт", async () => {
    const resolve = pendingPatch(() => ({ ...base(), default_step: 5 }));
    render(<ShopPage />);
    await screen.findByRole("radiogroup", { name: t.ui.botModeLabel });
    fireEvent.change(stepField(), { target: { value: "5" } });
    fireEvent.click(save());
    await vi.waitFor(() => expect(patches()).toHaveLength(1));
    fireEvent.click(screen.getByRole("radio", { name: t.botMode.dry_run }));
    expect(patches()).toHaveLength(1);
    expect(screen.getByRole("radio", { name: t.botMode.off })).toBeChecked();
    resolve();
    await vi.waitFor(() => expect(save()).toBeDisabled());
    // После ответа формы выбор снова работает.
    fireEvent.click(screen.getByRole("radio", { name: t.botMode.dry_run }));
    await vi.waitFor(() => expect(patches()).toHaveLength(2));
  });

  it("Т49: пока идёт PATCH режима, «Сохранить» формы неактивна", async () => {
    const resolve = pendingPatch(() => ({ ...base(), bot_mode: "dry_run" }));
    render(<ShopPage />);
    await screen.findByRole("radiogroup", { name: t.ui.botModeLabel });
    fireEvent.change(stepField(), { target: { value: "5" } });
    expect(save()).toBeEnabled();
    fireEvent.click(screen.getByRole("radio", { name: t.botMode.dry_run }));
    await vi.waitFor(() => expect(patches()).toHaveLength(1));
    expect(save()).toBeDisabled();
    fireEvent.submit(save().closest("form") as HTMLFormElement);
    expect(patches()).toHaveLength(1);
    resolve();
    await vi.waitFor(() => expect(save()).toBeEnabled());
    expect(stepField()).toHaveValue("5");
  });

  it("Т49: после ответа режим на экране равен bot_mode из последнего принятого ответа", async () => {
    // Сервер ответил другим режимом, чем выбран: на экране — режим из ответа.
    fetchMock.mockImplementation((_url: string, init?: RequestInit) =>
      Promise.resolve(
        jsonResponse(200, init?.method === "PATCH" ? { ...base(), bot_mode: "off" } : base()),
      ),
    );
    render(<ShopPage />);
    await screen.findByRole("radiogroup", { name: t.ui.botModeLabel });
    fireEvent.click(screen.getByRole("radio", { name: t.botMode.dry_run }));
    await vi.waitFor(() => expect(patches()).toHaveLength(1));
    await vi.waitFor(() => expect(screen.getByText(t.ui.saved)).toBeInTheDocument());
    expect(screen.getByRole("radio", { name: t.botMode.off })).toBeChecked();
    expect(screen.getByRole("radio", { name: t.botMode.dry_run })).not.toBeChecked();
  });
});

describe("ShopPage: шапка и крошки (Т17, Н25)", () => {
  it("до ответа крошка «Магазин», заголовок «Настройки магазина»; после — «Магазин 30000001»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ merchant_uid: "30000001" })));
    render(<ShopPage />);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    expect(within(nav).getByText(t.ui.shopTitle)).toHaveAttribute("title", t.ui.shopTitle);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(t.ui.settingsTitle);
    const uid = fill(t.ui.crumbShop, { uid: "30000001" });
    expect(await within(nav).findByText(uid)).toBeInTheDocument();
    const items = within(nav).getAllByRole("listitem");
    expect(items).toHaveLength(1);
    expect(items[0]).toHaveAttribute("aria-current", "page");
    expect(within(nav).queryByRole("link")).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(t.ui.settingsTitle);
  });

  it("merchant_uid = null — крошка «Магазин»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ merchant_uid: null })));
    render(<ShopPage />);
    await screen.findByText(t.connectionState.not_connected);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    expect(within(nav).getByRole("listitem")).toHaveTextContent(new RegExp(`^${t.ui.shopTitle}$`));
  });
});
