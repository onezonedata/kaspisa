import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BotMode, Shop } from "@/api/types";
import { t } from "@/i18n";
import { makeShop } from "@/test/fixtures";
import { jsonResponse, sentBody, stubFetch } from "@/test/http";
import { BotModeSwitch } from "./BotModeSwitch";

let fetchMock: ReturnType<typeof stubFetch>;
const onSaving = vi.fn();
beforeEach(() => {
  fetchMock = stubFetch();
  onSaving.mockReset();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function Harness({ initial, saving = false }: { initial: Shop; saving?: boolean }) {
  const [shop, setShop] = useState(initial);
  return <BotModeSwitch shop={shop} onShop={setShop} saving={saving} onSaving={onSaving} />;
}

const shopIn = (mode: BotMode, extra: Partial<Shop> = {}) =>
  makeShop({ bot_mode: mode, city_id: "750000000", server_dry_run: false, ...extra });
const radio = (mode: BotMode) => screen.getByRole("radio", { name: t.botMode[mode] });
const pick = (mode: BotMode) => fireEvent.click(radio(mode));

describe("BotModeSwitch: разметка (Т2)", () => {
  it("radiogroup «Режим бота» с тремя положениями по порядку; отмечен текущий", () => {
    render(<Harness initial={shopIn("dry_run")} />);
    const group = screen.getByRole("radiogroup", { name: t.ui.botModeLabel });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((r) => (r as HTMLInputElement).value)).toEqual(["off", "dry_run", "live"]);
    expect(radios.map((r) => r.closest("label")?.textContent)).toEqual([
      t.botMode.off,
      t.botMode.dry_run,
      t.botMode.live,
    ]);
    expect(radio("dry_run")).toBeChecked();
    expect(radio("off")).not.toBeChecked();
    expect(radio("live")).not.toBeChecked();
  });
});

describe("BotModeSwitch: сохранение при выборе (Т4)", () => {
  it.each([
    ["off", "dry_run"],
    ["live", "off"],
  ] as const)("%s → %s: один PATCH с телом ровно из bot_mode, confirm не вызван", async (from, to) => {
    const confirm = vi.spyOn(window, "confirm");
    fetchMock.mockResolvedValue(jsonResponse(200, shopIn(to)));
    render(<Harness initial={shopIn(from)} />);
    pick(to);
    await vi.waitFor(() => expect(radio(to)).toBeChecked());
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/shops/${makeShop().id}/settings`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("PATCH");
    expect(sentBody(fetchMock)).toEqual({ bot_mode: to });
    expect(confirm).not.toHaveBeenCalled();
    expect(onSaving.mock.calls).toEqual([[true], [false]]);
  });

  it("выбор уже отмеченного положения запроса не шлёт", () => {
    render(<Harness initial={shopIn("dry_run")} />);
    pick("dry_run");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("BotModeSwitch: подтверждение «Работает» (Т5, Т6)", () => {
  it("Т5: «Отмена» — запросов нет, отмечен прежний режим", () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={shopIn("dry_run")} />);
    pick("live");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(radio("dry_run")).toBeChecked();
    expect(radio("live")).not.toBeChecked();
  });

  it("Т6: «ОК» — тело ровно {bot_mode:'live'}", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fetchMock.mockResolvedValue(jsonResponse(200, shopIn("live")));
    render(<Harness initial={shopIn("dry_run")} />);
    pick("live");
    await vi.waitFor(() => expect(radio("live")).toBeChecked());
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "live" });
  });

  it.each([true, null])("Т6: server_dry_run = %s — в тексте подтверждения предупреждение", (flag) => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={shopIn("dry_run", { server_dry_run: flag })} />);
    pick("live");
    expect(confirm).toHaveBeenCalledWith(`${t.ui.liveConfirm} ${t.ui.liveConfirmServerBlocked}`);
  });

  it("Т6: server_dry_run = false — только основной текст", () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={shopIn("dry_run")} />);
    pick("live");
    expect(confirm).toHaveBeenCalledWith(t.ui.liveConfirm);
  });
});

describe("BotModeSwitch: статус после сохранения (Т7)", () => {
  it("live → dry_run: виден leftLiveNotice, он держится до следующего выбора", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopIn("dry_run")));
    render(<Harness initial={shopIn("live")} />);
    expect(screen.queryByText(t.ui.leftLiveNotice)).toBeNull();
    pick("dry_run");
    expect(await screen.findByText(t.ui.leftLiveNotice)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.saved)).toBeNull();

    fetchMock.mockResolvedValue(jsonResponse(200, shopIn("off")));
    pick("off");
    await vi.waitFor(() => expect(radio("off")).toBeChecked());
    expect(screen.getByText(t.ui.saved)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.leftLiveNotice)).toBeNull();
  });

  it("off → dry_run: leftLiveNotice нет, виден «Сохранено»", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopIn("dry_run")));
    render(<Harness initial={shopIn("off")} />);
    pick("dry_run");
    expect(await screen.findByText(t.ui.saved)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.leftLiveNotice)).toBeNull();
  });
});

describe("BotModeSwitch: общий флаг сохранения (Т8)", () => {
  it("пока флаг поднят, выбор игнорируется: запросов нет, фокус на отмеченной кнопке", () => {
    const confirm = vi.spyOn(window, "confirm");
    render(<Harness initial={shopIn("dry_run")} saving />);
    expect(screen.getByRole("radiogroup", { name: t.ui.botModeLabel })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    radio("off").focus();
    pick("off");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(radio("dry_run")).toBeChecked();
    expect(radio("dry_run")).toHaveFocus();
  });

  it("без флага aria-disabled нет", () => {
    render(<Harness initial={shopIn("dry_run")} />);
    expect(screen.getByRole("radiogroup", { name: t.ui.botModeLabel })).not.toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });
});

describe("BotModeSwitch: магазин без города (Т9, Н21)", () => {
  const noCity = (mode: BotMode) => shopIn(mode, { city_id: null });

  it("строка «Город сверки не сохранён» видна всегда; с городом её нет", () => {
    const { unmount } = render(<Harness initial={noCity("off")} />);
    expect(screen.getByText(t.ui.modeCityMissing)).toBeInTheDocument();
    unmount();
    render(<Harness initial={shopIn("off")} />);
    expect(screen.queryByText(t.ui.modeCityMissing)).toBeNull();
  });

  it("off → dry_run: тело ровно {bot_mode} без города; 422 по городу — текст и прежний режим", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, { code: "validation_error", fields: ["body.city_id"] }),
    );
    render(<Harness initial={noCity("off")} />);
    pick("dry_run");
    expect(await screen.findByText(t.ui.cityRequired)).toBeInTheDocument();
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "dry_run" });
    expect(radio("off")).toBeChecked();
    expect(screen.queryByText(t.ui.saved)).toBeNull();
    expect(onSaving.mock.calls.at(-1)).toEqual([false]);
  });
});

describe("BotModeSwitch: отклик и сброс ошибки города (ревью, п. 4, 5)", () => {
  it("пока идёт запрос, выбранный сегмент помечен и виден «Сохраняем…»; после ответа метка снята", async () => {
    let finish: (r: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise<Response>((r) => (finish = r)));
    render(<Harness initial={shopIn("off")} />);
    pick("dry_run");
    expect(radio("dry_run").closest("label")).toHaveAttribute("data-pending", "true");
    expect(screen.getByText(t.ui.saving)).toBeInTheDocument();
    finish(jsonResponse(200, shopIn("dry_run")));
    expect(await screen.findByText(t.ui.saved)).toBeInTheDocument();
    expect(radio("dry_run").closest("label")).not.toHaveAttribute("data-pending");
    expect(screen.queryByText(t.ui.saving)).toBeNull();
  });

  it("после ошибки метка ожидания снята", async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    render(<Harness initial={shopIn("off")} />);
    pick("dry_run");
    await screen.findByRole("alert");
    expect(radio("dry_run").closest("label")).not.toHaveAttribute("data-pending");
    expect(screen.queryByText(t.ui.saving)).toBeNull();
  });

  it("«Укажите город сверки» снимается, когда город сохранён", async () => {
    fetchMock.mockResolvedValue(jsonResponse(422, { code: "validation_error", fields: ["body.city_id"] }));
    const noCityShop = shopIn("off", { city_id: null });
    const { rerender } = render(
      <BotModeSwitch shop={noCityShop} onShop={vi.fn()} saving={false} onSaving={onSaving} />,
    );
    pick("dry_run");
    expect(await screen.findByText(t.ui.cityRequired)).toBeInTheDocument();
    rerender(
      <BotModeSwitch shop={{ ...noCityShop, city_id: "750000000" }} onShop={vi.fn()} saving={false} onSaving={onSaving} />,
    );
    expect(screen.queryByText(t.ui.cityRequired)).toBeNull();
  });
});

describe("BotModeSwitch: постоянная строка статуса", () => {
  it("строка статуса постоянна: тот же узел до выбора, во время запроса и после", async () => {
    let finish: (r: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise<Response>((r) => (finish = r)));
    render(<Harness initial={shopIn("off")} />);
    const node = screen.getByRole("status");
    expect(node).toHaveTextContent("");
    expect(node.textContent).toBe("");
    pick("dry_run");
    expect(screen.getByRole("status")).toBe(node);
    expect(node).toHaveTextContent(t.ui.saving);
    finish(jsonResponse(200, shopIn("dry_run")));
    await vi.waitFor(() => expect(node).toHaveTextContent(t.ui.saved));
    expect(screen.getByRole("status")).toBe(node);
    expect(screen.getAllByRole("status")).toHaveLength(1);
  });

  it("при ошибке статус пуст, ошибка — role=alert внутри строки статуса", async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    const { container } = render(<Harness initial={shopIn("off")} />);
    pick("dry_run");
    const alert = await screen.findByRole("alert");
    expect(screen.getByRole("status").textContent).toBe("");
    const slot = container.querySelector(".mode-status");
    expect(slot).not.toBeNull();
    expect(slot).toContainElement(alert);
    expect(slot).toContainElement(screen.getByRole("status"));
  });
});

describe("BotModeSwitch: фокус и ошибки (Т48)", () => {
  it("после отмены confirm фокус на отмеченной радиокнопке прежнего режима", () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={shopIn("dry_run")} />);
    radio("live").focus();
    pick("live");
    expect(document.activeElement).toBe(radio("dry_run"));
    expect(radio("dry_run")).toBeChecked();
  });

  it("после ответа с ошибкой фокус на отмеченной радиокнопке прежнего режима", async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    render(<Harness initial={shopIn("off")} />);
    radio("dry_run").focus();
    pick("dry_run");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(document.activeElement).toBe(radio("off"));
    expect(radio("off")).toBeChecked();
  });

  it("после успеха фокус остаётся на выбранной кнопке", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopIn("dry_run")));
    render(<Harness initial={shopIn("off")} />);
    radio("dry_run").focus();
    pick("dry_run");
    await vi.waitFor(() => expect(radio("dry_run")).toBeChecked());
    expect(radio("dry_run")).toHaveFocus();
  });
});
