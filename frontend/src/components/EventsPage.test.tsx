import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Activity } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { OwnerEvent } from "@/api/types";
import { fill, t } from "@/i18n";
import { formatDateTime } from "@/lib/format";
import { jsonResponse, stubFetch } from "@/test/http";
import { EventsPage } from "./EventsPage";

/** Название вида есть и в списке «Вид события»; события ищем только в ячейках таблицы. */
const TD = { selector: "td" };
const SHOP ="11111111-1111-4111-8111-111111111111";
let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

const event = (o: Partial<OwnerEvent>): OwnerEvent => ({
  id: 1,
  kind: "login",
  ip: "203.0.113.7",
  shop_id: null,
  sku: null,
  old_value: null,
  new_value: null,
  changes: null,
  user_email: "boss@example.kz",
  created_at: "2026-11-19T10:00:00Z",
  ...o,
});

describe("EventsPage: пользователи и «Кто» (Т36)", () => {
  it("user_added — адрес из new_value, user_removed — из old_value; колонка «Кто»", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({ id: 2, kind: "user_removed", old_value: "gone@example.kz", user_email: "other@example.kz" }),
        event({ id: 1, kind: "user_added", new_value: "added@example.kz" }),
      ]),
    );
    render(<EventsPage />);
    expect(await screen.findByText(t.ownerEvent.user_added, TD)).toBeInTheDocument();
    expect(screen.getByText(t.ownerEvent.user_removed, TD)).toBeInTheDocument();
    expect(screen.getByText("added@example.kz")).toBeInTheDocument();
    expect(screen.getByText("gone@example.kz")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: t.ui.colEventUser })).toBeInTheDocument();
    expect(screen.getByText("boss@example.kz")).toBeInTheDocument();
    expect(screen.getByText("other@example.kz")).toBeInTheDocument();
  });
});

describe("EventsPage: настройки магазина (Т48)", () => {
  it("изменения словами интерфейса через «; », город кодом, null — «—», неизвестный код как есть", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({
          id: 3,
          kind: "shop_settings_changed",
          shop_id: SHOP,
          changes: [
            { field: "strategy", old: "below", new: "match" },
            { field: "default_step", old: "1", new: "5" },
          ],
        }),
        event({
          id: 2,
          kind: "shop_settings_changed",
          shop_id: SHOP,
          changes: [
            { field: "min_reached", old: "next_place", new: "recommended" },
            { field: "city_id", old: null, new: "710000000" },
          ],
        }),
        event({
          id: 1,
          kind: "shop_settings_changed",
          shop_id: SHOP,
          changes: [{ field: "new_field", old: "x", new: "y" }],
        }),
      ]),
    );
    render(<EventsPage />);
    expect(
      await screen.findByText("Стратегия: Ниже конкурента → Равняться на конкурента; Шаг по умолчанию: 1 → 5"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Что делать при достижении минимальной цены: Бороться за следующее место → Поставить рекомендованную цену; Город сверки: — → 710000000",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("new_field: x → y")).toBeInTheDocument();
    expect(screen.getAllByText(t.ownerEvent.shop_settings_changed, TD)).toHaveLength(3);
  });

  it("seller_bonus: «выключено → включено» (Т39)", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({
          kind: "shop_settings_changed",
          shop_id: SHOP,
          changes: [{ field: "seller_bonus", old: "off", new: "on" }],
        }),
      ]),
    );
    render(<EventsPage />);
    expect(
      await screen.findByText("Учитывать цену с бонусами продавца: выключено → включено"),
    ).toBeInTheDocument();
  });

  it("неизвестное значение известного поля показано кодом, страница не падает", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({
          kind: "shop_settings_changed",
          changes: [{ field: "strategy", old: "below", new: "future_strategy" }],
        }),
      ]),
    );
    render(<EventsPage />);
    expect(await screen.findByText("Стратегия: Ниже конкурента → future_strategy")).toBeInTheDocument();
  });

  it("событие без changes показывает «—»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, [event({ kind: "shop_settings_changed" })]));
    render(<EventsPage />);
    expect(await screen.findByText(t.ownerEvent.shop_settings_changed, TD)).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "—" })).toBeInTheDocument();
  });
});

describe("EventsPage: уведомления и доступы (Т49)", () => {
  it("notifications_changed — какое уведомление включено или выключено", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({
          kind: "notifications_changed",
          changes: [
            { field: "bot_halted", old: "on", new: "off" },
            { field: "new_device", old: "off", new: "on" },
            { field: "future_kind", old: "on", new: "off" },
          ],
        }),
      ]),
    );
    render(<EventsPage />);
    expect(
      await screen.findByText(
        "Бот остановлен: включено → выключено; Вход с нового устройства: выключено → включено; future_kind: включено → выключено",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(t.ownerEvent.notifications_changed, TD)).toBeInTheDocument();
  });

  it("shop_credentials_changed — название события и «—», без значений", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [event({ kind: "shop_credentials_changed", shop_id: SHOP })]),
    );
    render(<EventsPage />);
    expect(await screen.findByText(t.ownerEvent.shop_credentials_changed, TD)).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "—" })).toBeInTheDocument();
  });
});

/** События с id от `from` вниз, `count` штук. */
const events = (from: number, count: number): OwnerEvent[] =>
  Array.from({ length: count }, (_, i) => event({ id: from - i }));
const kindSelect = () => screen.getByRole("combobox", { name: t.ui.eventsKindLabel });
const rowCount = () => screen.getAllByRole("row").length - 1;
const moreButton = () => screen.queryByRole("button", { name: t.ui.eventsMore });
const urls = () => fetchMock.mock.calls.map((c) => String(c[0]));

describe("EventsPage: фильтр и подгрузка (Т104–Т109)", () => {
  it("Т104: список «Вид события» — «Все события» и одиннадцать видов словаря", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, [event({})]));
    render(<EventsPage />);
    await screen.findByText(t.ownerEvent.login, { selector: "td" });
    const options = within(kindSelect()).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([
      t.ui.eventsKindAll,
      ...Object.values(t.ownerEvent),
    ]);
    expect(options).toHaveLength(12);
    expect(kindSelect()).toHaveValue("");
  });

  it("Т105: выбор вида — новый запрос с kind и без before, таблица заменена", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(200, [event({ id: 2, kind: "login" }), event({ id: 1, kind: "shop_settings_changed" })]),
    );
    fetchMock.mockResolvedValueOnce(jsonResponse(200, [event({ id: 3, kind: "shop_credentials_changed" })]));
    render(<EventsPage />);
    await screen.findByText(t.ownerEvent.shop_settings_changed, { selector: "td" });
    fireEvent.change(kindSelect(), { target: { value: "shop_credentials_changed" } });
    await screen.findByText(t.ownerEvent.shop_credentials_changed, { selector: "td" });
    const url = new URL(urls()[1], "http://x");
    expect(url.searchParams.get("kind")).toBe("shop_credentials_changed");
    expect(url.searchParams.get("limit")).toBe("51");
    expect(url.searchParams.has("before")).toBe(false);
    expect(rowCount()).toBe(1);
    expect(screen.queryByText(t.ownerEvent.login, { selector: "td" })).toBeNull();
  });

  it("Т106: 51 событие — 50 строк и «Показать ещё»; подгрузка по before, кнопка исчезает", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(100, 3)));
    render(<EventsPage />);
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    await waitFor(() => expect(rowCount()).toBe(53));
    const url = new URL(urls()[1], "http://x");
    expect(url.searchParams.get("before")).toBe("102");
    expect(url.searchParams.get("limit")).toBe("51");
    expect(moreButton()).toBeNull();
  });

  it("Т106: подгрузка при выбранном виде несёт и kind, и before", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, [event({})]));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(100, 2)));
    render(<EventsPage />);
    await screen.findByRole("table");
    fireEvent.change(kindSelect(), { target: { value: "login" } });
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    await waitFor(() => expect(rowCount()).toBe(52));
    const url = new URL(urls()[2], "http://x");
    expect(url.searchParams.get("kind")).toBe("login");
    expect(url.searchParams.get("before")).toBe("102");
  });

  it("Т106: первый ответ из 50 событий — 50 строк, кнопки нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, events(150, 50)));
    render(<EventsPage />);
    await screen.findAllByRole("row");
    expect(rowCount()).toBe(50);
    expect(moreButton()).toBeNull();
  });

  it("Т107: ответ подгрузки после смены вида отбрасывается", async () => {
    let finishMore: (r: Response) => void = () => {};
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => (finishMore = resolve)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(9, 2)));
    render(<EventsPage />);
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    fireEvent.change(kindSelect(), { target: { value: "login" } });
    await waitFor(() => expect(rowCount()).toBe(2));
    expect(new URL(urls()[2], "http://x").searchParams.has("before")).toBe(false);
    finishMore(jsonResponse(200, events(100, 3)));
    await new Promise((r) => setTimeout(r, 20));
    expect(rowCount()).toBe(2);
    expect(moreButton()).toBeNull();
  });

  it("Т107: «Обновить» после подгрузки — запрос без before, только новые строки", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(100, 3)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(9, 2)));
    render(<EventsPage />);
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    await waitFor(() => expect(rowCount()).toBe(53));
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    await waitFor(() => expect(rowCount()).toBe(2));
    expect(new URL(urls()[2], "http://x").searchParams.has("before")).toBe(false);
  });

  it("Т107: возврат на страницу после подгрузки — первая страница перечитана, подгруженное сброшено", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(100, 3)));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(153, 51)));
    const page = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <EventsPage />
      </Activity>
    );
    const { rerender } = render(page("visible"));
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    await waitFor(() => expect(rowCount()).toBe(53));
    rerender(page("hidden"));
    rerender(page("visible"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(rowCount()).toBe(50));
    expect(new URL(urls()[2], "http://x").searchParams.has("before")).toBe(false);
    expect(moreButton()).not.toBeNull();
  });

  it("Т108: пустой результат с фильтром — «Событий этого вида нет», список остаётся", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, [event({})]));
    fetchMock.mockResolvedValueOnce(jsonResponse(200, []));
    render(<EventsPage />);
    await screen.findByRole("table");
    fireEvent.change(kindSelect(), { target: { value: "shop_removed" } });
    expect(await screen.findByText(t.ui.eventsEmptyKind)).toBeInTheDocument();
    expect(t.ui.eventsEmptyKind).toBe("Событий этого вида нет");
    expect(screen.queryByText(t.ui.eventsEmpty)).toBeNull();
    expect(kindSelect()).toHaveValue("shop_removed");
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("Т109: ошибка подгрузки — текст под таблицей, строки и кнопка остаются", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, events(151, 51)));
    fetchMock.mockResolvedValueOnce(jsonResponse(500, { code: "internal_error" }));
    render(<EventsPage />);
    fireEvent.click(await screen.findByRole("button", { name: t.ui.eventsMore }));
    expect(await screen.findByRole("alert")).toHaveTextContent(t.errors.internal_error);
    expect(rowCount()).toBe(50);
    expect(moreButton()).toBeEnabled();
  });
});

describe("EventsPage (Т32)", () => {
  it("строки четырёх видов: вид, адрес, время и значения", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({ id: 4, kind: "bounds_changed", shop_id: SHOP, sku: "SKU-9", old_value: "1000–5000", new_value: "800–5000", ip: "198.51.100.4" }),
        event({ id: 3, kind: "bot_mode_changed", shop_id: SHOP, old_value: "off", new_value: "live" }),
        event({ id: 2, kind: "password_confirm_failed" }),
        event({ id: 1, kind: "login" }),
      ]),
    );
    render(<EventsPage />);
    expect(await screen.findByText(t.ownerEvent.login, TD)).toBeInTheDocument();
    expect(screen.getByText(t.ownerEvent.password_confirm_failed, TD)).toBeInTheDocument();
    expect(screen.getByText(t.ownerEvent.bot_mode_changed, TD)).toBeInTheDocument();
    expect(screen.getByText(t.ownerEvent.bounds_changed, TD)).toBeInTheDocument();
    expect(
      screen.getByText(fill(t.ui.eventModeChange, { old: t.botMode.off, new: t.botMode.live })),
    ).toBeInTheDocument();
    expect(
      screen.getByText(fill(t.ui.eventBoundsChange, { sku: "SKU-9", old: "1000–5000", new: "800–5000" })),
    ).toBeInTheDocument();
    expect(screen.getByText("198.51.100.4")).toBeInTheDocument();
    expect(screen.getAllByText("203.0.113.7")).toHaveLength(3);
    expect(screen.getAllByText(formatDateTime("2026-11-19T10:00:00Z"))).toHaveLength(4);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/events?limit=51");
    expect(screen.queryByRole("button", { name: t.ui.eventsMore })).toBeNull();
  });

  it("добавление и удаление магазина: номер магазина или «—» (Т76)", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        event({ id: 3, kind: "shop_removed", shop_id: SHOP, old_value: null }),
        event({ id: 2, kind: "shop_removed", shop_id: SHOP, old_value: "30001" }),
        event({ id: 1, kind: "shop_added", shop_id: SHOP }),
      ]),
    );
    render(<EventsPage />);
    await screen.findAllByText(t.ownerEvent.shop_removed, TD);
    const details = screen.getAllByRole("row").slice(1).map((row) => {
      const cells = within(row).getAllByRole("cell");
      return [cells[1].textContent, cells.find((c) => c.className === "wrap")?.textContent];
    });
    expect(details).toEqual([
      [t.ownerEvent.shop_removed, "—"],
      [t.ownerEvent.shop_removed, "30001"],
      [t.ownerEvent.shop_added, "—"],
    ]);
  });

  it("пустой журнал — «Событий нет»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, []));
    render(<EventsPage />);
    expect(await screen.findByText(t.ui.eventsEmpty)).toBeInTheDocument();
    expect(t.ui.eventsEmpty).toBe("Событий нет");
  });

  it("ошибка загрузки — текст ошибки", async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    render(<EventsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(t.errors.internal_error);
  });
});
