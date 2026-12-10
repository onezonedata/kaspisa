import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { NotificationKind } from "@/api/types";
import { t } from "@/i18n";
import { jsonResponse, sentBody, stubFetch } from "@/test/http";
import { NotifyChoiceCard } from "./NotifyChoiceCard";
import { ShellUserProvider } from "./shell-shop";

const URL = "/api/notifications/settings";
const KINDS: NotificationKind[] = [
  "new_device", "min_price_lowered", "bot_live", "user_added", "user_removed",
  "shop_added_removed", "bot_halted", "new_version", "stock_reset",
];
/** Новые виды этапа 30 по группам, в порядке показа (ADR 0049). */
const NEW_SERVICE: NotificationKind[] = ["reauth_needed", "worker_idle", "catalog_stale"];
const NEW_KASPI: NotificationKind[] = [
  "write_refused", "write_unconfirmed", "product_missing", "check_failing",
];
const NEW_PRICE: NotificationKind[] = [
  "recommended_no_competitors", "recommended_all_at_min", "recommended_by_option",
  "capped_at_recommended", "min_by_option", "min_floor", "not_first_place",
  "own_offer_missing", "price_out_of_bounds", "bounds_missing", "competitors_unseen",
  "daily_summary",
];
const NEW_KINDS = [...NEW_SERVICE, ...NEW_KASPI, ...NEW_PRICE];
/** Выключены по умолчанию (ADR 0049): сервер присылает их выключенными. */
const OFF_BY_DEFAULT: NotificationKind[] = [
  "catalog_stale", "write_unconfirmed", "check_failing", "capped_at_recommended",
  "bounds_missing", "competitors_unseen", "daily_summary",
];
const ALL_KINDS = [...KINDS, ...NEW_KINDS];

let fetchMock: ReturnType<typeof stubFetch>;
/** Выбор на «сервере». */
let server: Record<string, boolean>;
/** Ответы на PUT по очереди; пустая очередь — успех с применением тела. */
let queue: Response[];

beforeEach(() => {
  fetchMock = stubFetch();
  server = Object.fromEntries(ALL_KINDS.map((k) => [k, !OFF_BY_DEFAULT.includes(k)]));
  queue = [];
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/api/auth/confirm-password") return Promise.resolve(new Response(null, { status: 204 }));
    if (method === "GET") return Promise.resolve(jsonResponse(200, { settings: server }));
    const next = queue.shift();
    if (next !== undefined) return Promise.resolve(next);
    const body = JSON.parse(init?.body as string) as { settings: Record<string, boolean> };
    server = { ...server, ...body.settings };
    return Promise.resolve(jsonResponse(200, { settings: server }));
  });
});
afterEach(() => vi.unstubAllGlobals());

async function loaded(opts: { configured?: boolean; isAdmin?: boolean } = {}) {
  render(
    <ShellUserProvider isAdmin={opts.isAdmin ?? true}>
      <NotifyChoiceCard configured={opts.configured ?? true} />
    </ShellUserProvider>,
  );
  await screen.findAllByRole("switch");
}
const sw = (kind: NotificationKind) =>
  screen.getByRole("switch", { name: t.notifyKind[kind] }) as HTMLInputElement;
const group = (name: string) => screen.getByRole("group", { name });
const save = () => screen.getByRole("button", { name: t.ui.save });
const puts = () =>
  fetchMock.mock.calls.flatMap((c, i) =>
    c[0] === URL && (c[1] as RequestInit | undefined)?.method === "PUT" ? [i] : [],
  );

describe("NotifyChoiceCard: показ (Т41)", () => {
  it("Т71: четыре группы, 28 переключателей, у каждого название и пояснение", async () => {
    server.bot_halted = false;
    server.user_added = false;
    await loaded();
    expect(screen.getByRole("heading", { name: t.ui.notifyTitle })).toBeInTheDocument();
    expect(Object.values(t.notifyGroup)).toHaveLength(4);
    for (const name of Object.values(t.notifyGroup)) expect(group(name)).toBeInTheDocument();
    expect(screen.getAllByRole("switch")).toHaveLength(28);
    for (const kind of KINDS) {
      expect(sw(kind).checked, kind).toBe(kind !== "bot_halted" && kind !== "user_added");
    }
    expect(within(group(t.notifyGroup.account)).getAllByRole("switch")).toHaveLength(6);
    expect(within(group(t.notifyGroup.service)).getAllByRole("switch")).toHaveLength(5);
    expect(within(group(t.notifyGroup.kaspi)).getAllByRole("switch")).toHaveLength(5);
    expect(within(group(t.notifyGroup.price)).getAllByRole("switch")).toHaveLength(12);
    const inGroup = (name: string, kinds: NotificationKind[]) => {
      for (const kind of kinds) expect(group(name).contains(sw(kind)), kind).toBe(true);
    };
    inGroup(t.notifyGroup.service, NEW_SERVICE);
    inGroup(t.notifyGroup.kaspi, NEW_KASPI);
    inGroup(t.notifyGroup.price, NEW_PRICE);
    expect(t.notifyHint.product_missing).toBe(
      "Товара нет в списке кабинета Kaspi или он снят с продажи; также — товар снова в продаже или появился новый товар",
    );
    for (const kind of NEW_KINDS) {
      // Пояснения двух видов («по настройке») совпадают дословно, поэтому ищем внутри строки.
      expect(within(sw(kind).closest("li")!).getByText(t.notifyHint[kind]), kind).toBeInTheDocument();
      expect(sw(kind)).toHaveAccessibleDescription(t.notifyHint[kind]);
      expect(t.notifyHint[kind].length, kind).toBeGreaterThan(0);
    }
    expect(screen.getByText(t.notifyHint.new_device)).toBeInTheDocument();
  });

  it("Т72: выключенные по умолчанию виды показаны выключенными по ответу сервера", async () => {
    await loaded();
    for (const kind of NEW_KINDS) {
      expect(sw(kind).checked, kind).toBe(!OFF_BY_DEFAULT.includes(kind));
    }
    expect(save()).toBeDisabled();
  });

  it("Т100: «Добавлен или удалён магазин» — после «Удалён пользователь», с пояснением", async () => {
    await loaded();
    const account = group(t.notifyGroup.account);
    const added = sw("shop_added_removed");
    const removed = sw("user_removed");
    expect(account.contains(added)).toBe(true);
    expect(
      removed.compareDocumentPosition(added) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      added.compareDocumentPosition(screen.getByText(t.ui.notifyTelegramTitle)) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getByText(t.notifyHint.shop_added_removed)).toBeInTheDocument();
  });

  it("А6: название, пояснение и «всегда включено», переключателя нет", async () => {
    await loaded();
    const account = within(group(t.notifyGroup.account));
    expect(account.getByText(t.ui.notifyTelegramTitle)).toBeInTheDocument();
    expect(account.getByText(t.ui.notifyTelegramHint)).toBeInTheDocument();
    expect(account.getByText(t.ui.notifyAlways)).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: t.ui.notifyTelegramTitle })).toBeNull();
    expect(screen.getByText(t.ui.notifyPasswordHint)).toBeInTheDocument();
  });

  it("вид, которого нет в константе интерфейса, не показывается", async () => {
    server.future_kind = false;
    await loaded();
    expect(screen.getAllByRole("switch")).toHaveLength(28);
  });
});

describe("NotifyChoiceCard: Telegram не настроен (Т42)", () => {
  it("сохранённый выбор виден, переключатели и кнопки неактивны, есть подсказка (Т68)", async () => {
    server.bot_halted = false;
    server.new_device = false;
    await loaded({ configured: false });
    for (const kind of KINDS) {
      expect(sw(kind).checked, kind).toBe(kind !== "bot_halted" && kind !== "new_device");
    }
    for (const s of screen.getAllByRole("switch")) expect(s).toBeDisabled();
    for (const b of screen.getAllByRole("button")) expect(b).toBeDisabled();
    expect(screen.getByText(t.ui.notifyConfigureFirst)).toBeInTheDocument();
    expect(t.ui.notifyConfigureFirst).toContain("Сохранённый выбор не сбрасывается");
    expect(puts()).toHaveLength(0);
  });

  it("настроен — подсказки нет, переключатели активны", async () => {
    await loaded();
    for (const s of screen.getAllByRole("switch")) expect(s).toBeEnabled();
    expect(screen.queryByText(t.ui.notifyConfigureFirst)).toBeNull();
  });
});

describe("NotifyChoiceCard: не администратор (Т43)", () => {
  it("переключатели неактивны, кнопок нет, есть пояснение", async () => {
    await loaded({ isAdmin: false });
    for (const s of screen.getAllByRole("switch")) expect(s).toBeDisabled();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(t.ui.tgAdminOnly)).toBeInTheDocument();
  });
});

describe("NotifyChoiceCard: кнопки группы (Т44)", () => {
  it("«Выключить все» и «Включить все» меняют только свою группу, запроса нет", async () => {
    await loaded();
    fireEvent.click(within(group(t.notifyGroup.service)).getByRole("button", { name: t.ui.notifyAllOff }));
    expect(sw("bot_halted").checked).toBe(false);
    expect(sw("new_version").checked).toBe(false);
    for (const kind of NEW_SERVICE) expect(sw(kind).checked, kind).toBe(false);
    for (const kind of ["new_device", "user_removed", "shop_added_removed", "stock_reset"] as const) {
      expect(sw(kind).checked, kind).toBe(true);
    }
    fireEvent.click(within(group(t.notifyGroup.service)).getByRole("button", { name: t.ui.notifyAllOn }));
    expect(sw("bot_halted").checked).toBe(true);
    fireEvent.click(within(group(t.notifyGroup.account)).getByRole("button", { name: t.ui.notifyAllOff }));
    expect(sw("bot_live").checked).toBe(false);
    expect(sw("bot_halted").checked).toBe(true);
    expect(sw("shop_added_removed").checked).toBe(false);
    expect(puts()).toHaveLength(0);
  });
});

describe("NotifyChoiceCard: новые виды (Т73)", () => {
  it("«Выключить все» в «Крайних случаях цены» отправляет только изменённые виды, без пароля", async () => {
    await loaded();
    fireEvent.click(within(group(t.notifyGroup.price)).getByRole("button", { name: t.ui.notifyAllOff }));
    for (const kind of NEW_PRICE) expect(sw(kind).checked, kind).toBe(false);
    expect(sw("min_floor").checked).toBe(false);
    expect(sw("stock_reset").checked).toBe(true);
    fireEvent.click(save());
    await waitFor(() => expect(puts()).toHaveLength(1));
    const sent = (sentBody(fetchMock, puts()[0]) as { settings: Record<string, boolean> }).settings;
    const changed = NEW_PRICE.filter((k) => !OFF_BY_DEFAULT.includes(k));
    expect(Object.keys(sent).sort()).toEqual([...changed].sort());
    expect(Object.values(sent).every((v) => v === false)).toBe(true);
    await waitFor(() => expect(save()).toBeDisabled());
    expect(screen.queryByText(t.ui.passwordTitle)).toBeNull();
  });

  it("включение выключенного по умолчанию вида идёт без пароля", async () => {
    await loaded();
    fireEvent.click(sw("daily_summary"));
    fireEvent.click(sw("catalog_stale"));
    fireEvent.click(save());
    await waitFor(() => expect(server.daily_summary).toBe(true));
    expect(sentBody(fetchMock, puts()[0])).toEqual({
      settings: { daily_summary: true, catalog_stale: true },
    });
    expect(screen.queryByText(t.ui.passwordTitle)).toBeNull();
  });
});

describe("NotifyChoiceCard: сохранение (Т45)", () => {
  it("без правок «Сохранить» неактивна; возврат правки её снова гасит", async () => {
    await loaded();
    expect(save()).toBeDisabled();
    fireEvent.click(sw("stock_reset"));
    expect(save()).toBeEnabled();
    fireEvent.click(sw("stock_reset"));
    expect(save()).toBeDisabled();
  });

  it("PUT только с изменёнными видами; после ответа кнопка неактивна", async () => {
    await loaded();
    fireEvent.click(sw("bot_halted"));
    fireEvent.click(sw("stock_reset"));
    fireEvent.click(save());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(sentBody(fetchMock, puts()[0])).toEqual({ settings: { bot_halted: false, stock_reset: false } });
    await waitFor(() => expect(save()).toBeDisabled());
    expect(sw("bot_halted").checked).toBe(false);
  });

  it("включение отправляется без пароля", async () => {
    server.new_device = false;
    await loaded();
    fireEvent.click(sw("new_device"));
    fireEvent.click(save());
    await waitFor(() => expect(sw("new_device").checked).toBe(true));
    expect(sentBody(fetchMock, puts()[0])).toEqual({ settings: { new_device: true } });
    expect(screen.queryByText(t.ui.passwordTitle)).toBeNull();
  });
});

describe("NotifyChoiceCard: пароль (Т46)", () => {
  const needPassword = () => jsonResponse(403, { code: "password_required" });

  it("password_required — форма пароля; после подтверждения ровно один повтор", async () => {
    await loaded();
    queue.push(needPassword());
    fireEvent.click(sw("new_device"));
    fireEvent.click(save());
    await screen.findByText(t.ui.passwordTitle);
    expect(puts()).toHaveLength(1);
    fireEvent.change(screen.getByLabelText(t.ui.password), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.passwordConfirm }));
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(sentBody(fetchMock, puts()[1])).toEqual({ settings: { new_device: false } });
    await waitFor(() => expect(screen.queryByText(t.ui.passwordTitle)).toBeNull());
    expect(server.new_device).toBe(false);
  });

  it("выключение «Добавлен или удалён магазин» с паролем: форма и повтор с этим видом", async () => {
    await loaded();
    queue.push(needPassword());
    fireEvent.click(sw("shop_added_removed"));
    fireEvent.click(save());
    await screen.findByText(t.ui.passwordTitle);
    fireEvent.change(screen.getByLabelText(t.ui.password), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.passwordConfirm }));
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(sentBody(fetchMock, puts()[1])).toEqual({ settings: { shop_added_removed: false } });
    await waitFor(() => expect(server.shop_added_removed).toBe(false));
  });

  it("пока открыто подтверждение, переключатели и кнопки неактивны; после отмены активны", async () => {
    await loaded();
    queue.push(needPassword());
    fireEvent.click(sw("new_device"));
    fireEvent.click(save());
    await screen.findByText(t.ui.passwordTitle);
    for (const s of screen.getAllByRole("switch")) expect(s).toBeDisabled();
    for (const name of [t.ui.notifyAllOn, t.ui.notifyAllOff]) {
      for (const b of screen.getAllByRole("button", { name })) expect(b).toBeDisabled();
    }
    expect(save()).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: t.ui.passwordCancel }));
    for (const s of screen.getAllByRole("switch")) expect(s).toBeEnabled();
    expect(save()).toBeEnabled();
  });

  it("отмена оставляет черновик и не шлёт запрос", async () => {
    await loaded();
    queue.push(needPassword());
    fireEvent.click(sw("new_device"));
    fireEvent.click(save());
    await screen.findByText(t.ui.passwordTitle);
    fireEvent.click(screen.getByRole("button", { name: t.ui.passwordCancel }));
    expect(screen.queryByText(t.ui.passwordTitle)).toBeNull();
    expect(puts()).toHaveLength(1);
    expect(sw("new_device").checked).toBe(false);
    expect(save()).toBeEnabled();
  });
});

describe("NotifyChoiceCard: ошибки (Т47, Т63)", () => {
  it.each([
    ["telegram_unavailable", 502],
    ["telegram_token_invalid", 409],
    ["telegram_chat_invalid", 409],
    ["telegram_token_unreadable", 409],
    ["telegram_not_configured", 409],
  ])("%s — текст ошибки, черновик сохранён", async (code, status) => {
    await loaded();
    queue.push(jsonResponse(status, { code }));
    fireEvent.click(sw("bot_halted"));
    fireEvent.click(save());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(t.errors[code as keyof typeof t.errors]);
    expect(sw("bot_halted").checked).toBe(false);
    expect(save()).toBeEnabled();
  });

  it("notify_settings_conflict — текст, выбор перечитан, черновик сброшен", async () => {
    await loaded();
    queue.push(jsonResponse(409, { code: "notify_settings_conflict" }));
    server.new_device = false; // «другое окно» выключило А1
    fireEvent.click(sw("bot_halted"));
    fireEvent.click(save());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(t.errors.notify_settings_conflict);
    await waitFor(() => expect(sw("new_device").checked).toBe(false));
    expect(sw("bot_halted").checked).toBe(true);
    expect(save()).toBeDisabled();
  });
});

describe("NotifyChoiceCard: разметка строк", () => {
  it("список без маркеров, переключатель и название — в одном label, пояснение отдельно", async () => {
    await loaded();
    const row = sw("bot_halted").closest("li")!;
    expect(row.closest("ul")).toHaveClass("notify-list");
    const label = sw("bot_halted").closest("label")!;
    expect(label).toHaveTextContent(t.notifyKind.bot_halted);
    expect(label).not.toHaveTextContent(t.notifyHint.bot_halted);
    expect(within(row).getByText(t.notifyHint.bot_halted).closest("label")).toBeNull();
  });

  it("«всегда включено» и пояснение Telegram — разные элементы, текст не слипается", async () => {
    await loaded();
    const hint = screen.getByText(t.ui.notifyTelegramHint);
    const always = screen.getByText(t.ui.notifyAlways);
    expect(hint).not.toContainElement(always);
    expect(always).not.toContainElement(hint);
    expect(hint.textContent).toBe(t.ui.notifyTelegramHint);
    const title = screen.getByText(t.ui.notifyTelegramTitle);
    expect(title.parentElement).toContainElement(always);
    expect(title.parentElement).not.toContainElement(hint);
    expect(hint.closest("li")).toBe(always.closest("li"));
  });
});
