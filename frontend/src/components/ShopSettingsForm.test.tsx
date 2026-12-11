import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BotMode, City, Shop } from "@/api/types";
import { t } from "@/i18n";
import { CITY_OTHER } from "@/lib/cities";
import { makeShop } from "@/test/fixtures";
import { jsonResponse, sentBody, stubFetch } from "@/test/http";
import { ShopSettingsForm, shopPatch } from "./ShopSettingsForm";

let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  fetchMock = stubFetch();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function Harness({ initial, next, cities }: { initial: Shop; next?: Shop; cities?: City[] }) {
  const [shop, setShop] = useState(initial);
  return (
    <>
      <ShopSettingsForm shop={shop} onShop={setShop} cities={cities} />
      {next ? <button onClick={() => setShop(next)}>родитель</button> : null}
    </>
  );
}

const save = () => screen.getByRole("button", { name: t.ui.save });
const change = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
/** Город вводится вручную: «Другой код», затем поле кода (Т27). */
const typeCity = (value: string) => {
  fireEvent.change(screen.getByLabelText(t.ui.cityLabel), { target: { value: CITY_OTHER } });
  change(t.ui.cityCodeLabel, value);
};
const THREE: City[] = [
  { city_id: "710000000", name: "Астана" },
  { city_id: "750000000", name: "Алматы" },
  { city_id: "591010000", name: "Петропавловск" },
];
const optionLabels = () =>
  within(screen.getByLabelText(t.ui.cityLabel)).getAllByRole("option").map((o) => o.textContent);
const pickMode =(mode: BotMode) => fireEvent.click(screen.getByLabelText(t.botMode[mode]));

describe("ShopSettingsForm: режим бота (Т27)", () => {
  it("три режима видны, отмечен текущий", () => {
    render(<Harness initial={makeShop({ bot_mode: "dry_run", city_id: "750000000" })} />);
    // Три режима бота и три варианта опции «при достижении минимальной цены».
    expect(screen.getAllByRole("radio")).toHaveLength(6);
    for (const mode of ["off", "dry_run", "live"] as const) {
      expect(screen.getByLabelText(t.botMode[mode])).toBeInTheDocument();
    }
    expect(screen.getByLabelText(t.botMode.dry_run)).toBeChecked();
  });

  it("shopPatch кладёт bot_mode только при изменении", () => {
    const shop = makeShop({ bot_mode: "dry_run", city_id: "750000000" });
    const input = (botMode: BotMode) => ({
      strategy: shop.strategy,
      minReached: shop.min_reached,
      cityId: "750000000",
      defaultStep: String(shop.default_step),
      botMode,
      sellerBonus: shop.seller_bonus,
    });
    expect(shopPatch(shop, input("dry_run")).patch).toEqual({});
    expect(shopPatch(shop, input("live")).patch).toEqual({ bot_mode: "live" });
    expect(shopPatch(shop, input("off")).patch).toEqual({ bot_mode: "off" });
  });
});

describe("ShopSettingsForm: подтверждение live (Т28)", () => {
  const dryShop = (extra: Partial<Shop> = {}) =>
    makeShop({ bot_mode: "dry_run", city_id: "750000000", server_dry_run: false, ...extra });

  it("«Отмена» в confirm — запроса нет", () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={dryShop()} />);
    pickMode("live");
    fireEvent.click(save());
    expect(confirm).toHaveBeenCalledWith(t.ui.liveConfirm);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("«ОК» — запрос с bot_mode live", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fetchMock.mockResolvedValue(jsonResponse(200, dryShop({ bot_mode: "live" })));
    render(<Harness initial={dryShop()} />);
    pickMode("live");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "live" });
  });

  it.each([true, null])("server_dry_run = %s — в тексте подтверждения запрет на сервере", (flag) => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={dryShop({ server_dry_run: flag })} />);
    pickMode("live");
    fireEvent.click(save());
    const text = confirm.mock.calls[0][0] as string;
    expect(text).toContain(t.ui.liveConfirm);
    expect(text).toContain(t.ui.liveConfirmServerBlocked);
    expect(text).toContain("запрещена на сервере");
  });

  it("server_dry_run = false — фразы о запрете нет", () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Harness initial={dryShop()} />);
    pickMode("live");
    fireEvent.click(save());
    expect(confirm.mock.calls[0][0]).not.toContain("запрещена на сервере");
  });

  it("live → off без confirm; после сохранения — текст про уже отправленную цену", async () => {
    const confirm = vi.spyOn(window, "confirm");
    fetchMock.mockResolvedValue(jsonResponse(200, dryShop({ bot_mode: "off" })));
    render(<Harness initial={dryShop({ bot_mode: "live" })} />);
    expect(screen.queryByText(t.ui.leftLiveNotice)).toBeNull();
    pickMode("off");
    fireEvent.click(save());
    expect(await screen.findByText(t.ui.leftLiveNotice)).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "off" });
  });

  it("off → dry_run: текста про отправленную цену нет", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, dryShop()));
    render(<Harness initial={dryShop({ bot_mode: "off" })} />);
    pickMode("dry_run");
    fireEvent.click(save());
    await screen.findByText(t.ui.saved);
    expect(screen.queryByText(t.ui.leftLiveNotice)).toBeNull();
  });
});

describe("ShopSettingsForm: частичный PATCH (Т25)", () => {
  it("без изменений «Сохранить» заблокирована", () => {
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    expect(screen.getByLabelText(t.ui.cityLabel)).toHaveValue("750000000");
    expect(screen.queryByText(t.ui.cityDefaulted)).toBeNull();
    expect(save()).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("изменена только стратегия — тело ровно из одного поля; ответ заменяет исходный", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, makeShop({ city_id: "750000000", strategy: "match" })),
    );
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    change(t.ui.strategyLabel, "match");
    expect(save()).toBeEnabled();
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/shops/${makeShop().id}/settings`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("PATCH");
    expect(sentBody(fetchMock)).toEqual({ strategy: "match" });
    await vi.waitFor(() => expect(save()).toBeDisabled());
    expect(screen.getByLabelText(t.ui.strategyLabel)).toHaveValue("match");
  });

  it("очищенный город — city_id null", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop()));
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    typeCity("  ");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ city_id: null });
  });

  it("изменена только опция — тело ровно из одного поля min_reached", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, makeShop({ city_id: "750000000", min_reached: "min_price" })),
    );
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    fireEvent.click(screen.getByLabelText(t.minReached.min_price));
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ min_reached: "min_price" });
  });
});

describe("ShopSettingsForm: стратегия и опция с пояснениями (Т61)", () => {
  const shop = () => makeShop({ city_id: "750000000" });

  it("две стратегии с пояснениями; фраза про рекомендованную цену в обоих", () => {
    render(<Harness initial={shop()} />);
    const select = screen.getByLabelText(t.ui.strategyLabel) as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.value)).toEqual(["below", "match"]);
    expect(screen.getByRole("option", { name: "Ниже конкурента" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Равняться на конкурента" })).toBeInTheDocument();
    // Видно пояснение только выбранной стратегии: два абзаца подряд читались как один.
    expect(select.value).toBe("below");
    expect(screen.getByText(t.ui.strategyBelowHint)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.strategyMatchHint)).toBeNull();
    fireEvent.change(select, { target: { value: "match" } });
    expect(screen.getByText(t.ui.strategyMatchHint)).toBeInTheDocument();
    expect(screen.queryByText(t.ui.strategyBelowHint)).toBeNull();
    for (const text of [t.ui.strategyBelowHint, t.ui.strategyMatchHint, t.ui.minReachedHint]) {
      expect(text).toContain("если конкурентов нет, ставится рекомендованная");
    }
  });

  it("три варианта опции с пояснениями и общим текстом; отмечена текущая", () => {
    render(<Harness initial={makeShop({ city_id: "750000000", min_reached: "recommended" })} />);
    expect(screen.getByText(t.ui.minReachedLabel)).toBeInTheDocument();
    expect(screen.getByText(t.ui.minReachedHint)).toBeInTheDocument();
    for (const key of ["next_place", "min_price", "recommended"] as const) {
      expect(screen.getByLabelText(t.minReached[key])).toBeInTheDocument();
    }
    expect(screen.getByLabelText(t.minReached.recommended)).toBeChecked();
    expect(screen.getByText(t.ui.minReachedNextPlaceHint)).toBeInTheDocument();
    expect(screen.getByText(t.ui.minReachedMinPriceHint)).toBeInTheDocument();
    expect(screen.getByText(t.ui.minReachedRecommendedHint)).toBeInTheDocument();
  });

  it("пояснение «следующего места» называет оба порога и число прочитанных продавцов (В3)", () => {
    expect(t.ui.minReachedNextPlaceHint).toContain("равна минимальной или ниже");
    expect(t.ui.minReachedNextPlaceHint).toContain("ниже минимальной");
    expect(t.ui.minReachedNextPlaceHint).toContain("первые 20 продавцов карточки");
    expect(t.ui.minReachedNextPlaceHint).not.toContain("10 продавцов");
  });

  it("полей «Исключённые магазины» и «Автоповышение цены» нет", () => {
    render(<Harness initial={shop()} />);
    expect(screen.queryByText(/Исключённые магазины/)).toBeNull();
    expect(screen.queryByText(/Автоповышение/)).toBeNull();
    expect(screen.queryByRole("textbox", { name: /Исключ/ })).toBeNull();
  });

  it("shopPatch: strategy и min_reached — только если изменены", () => {
    const s = shop();
    const base = {
      strategy: s.strategy,
      minReached: s.min_reached,
      cityId: "750000000",
      defaultStep: String(s.default_step),
      botMode: s.bot_mode,
      sellerBonus: s.seller_bonus,
    };
    expect(shopPatch(s, base).patch).toEqual({});
    expect(shopPatch(s, { ...base, strategy: "match" }).patch).toEqual({ strategy: "match" });
    expect(shopPatch(s, { ...base, minReached: "next_place" }).patch).toEqual({});
    expect(shopPatch(s, { ...base, minReached: "min_price" }).patch).toEqual({
      min_reached: "min_price",
    });
  });
});

describe("ShopSettingsForm: шаг скрыт при «Равняться» (Т62)", () => {
  it("выбор match скрывает «Шаг по умолчанию», below показывает", () => {
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    expect(screen.getByLabelText(t.ui.defaultStepLabel)).toBeInTheDocument();
    change(t.ui.strategyLabel, "match");
    expect(screen.queryByLabelText(t.ui.defaultStepLabel)).toBeNull();
    change(t.ui.strategyLabel, "below");
    expect(screen.getByLabelText(t.ui.defaultStepLabel)).toHaveValue("1");
  });

  it("у магазина с match шаг скрыт сразу; при неизменном шаге default_step не уходит", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "750000000", strategy: "match" })));
    render(<Harness initial={makeShop({ city_id: "750000000", strategy: "match" })} />);
    expect(screen.queryByLabelText(t.ui.defaultStepLabel)).toBeNull();
    fireEvent.click(screen.getByLabelText(t.minReached.recommended));
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ min_reached: "recommended" });
  });

  it("правка шага, затем match: шаг не отправляется и не блокирует сохранение", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "750000000", strategy: "match" })));
    render(<Harness initial={makeShop({ city_id: "750000000" })} />);
    change(t.ui.defaultStepLabel, "abc");
    change(t.ui.strategyLabel, "match");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ strategy: "match" });
  });
});

describe("ShopSettingsForm: бонусы продавца (Т36, Т37)", () => {
  const shopWith = (extra: Partial<Shop> = {}) => makeShop({ city_id: "750000000", ...extra });

  it("флажок выключен по умолчанию, пояснение видно", () => {
    render(<Harness initial={shopWith()} />);
    expect(screen.getByLabelText(t.ui.sellerBonusLabel)).not.toBeChecked();
    expect(screen.getByText(t.ui.sellerBonusHint)).toBeInTheDocument();
  });

  it("включённая настройка отмечена; без правки seller_bonus не уходит", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopWith({ seller_bonus: true, bot_mode: "dry_run" })));
    render(<Harness initial={shopWith({ seller_bonus: true })} />);
    expect(screen.getByLabelText(t.ui.sellerBonusLabel)).toBeChecked();
    pickMode("dry_run");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "dry_run" });
  });

  it("клик по флажку делает форму изменённой и отправляет seller_bonus", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopWith({ seller_bonus: true })));
    render(<Harness initial={shopWith()} />);
    expect(save()).toBeDisabled();
    fireEvent.click(screen.getByLabelText(t.ui.sellerBonusLabel));
    expect(save()).toBeEnabled();
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ seller_bonus: true });
    expect(await screen.findByLabelText(t.ui.sellerBonusLabel)).toBeChecked();
  });

  it("шаг при «Равняться» виден, если настройка включена, и скрыт, если выключена", () => {
    const { unmount } = render(<Harness initial={shopWith({ strategy: "match" })} />);
    expect(screen.queryByLabelText(t.ui.defaultStepLabel)).toBeNull();
    unmount();
    render(<Harness initial={shopWith({ strategy: "match", seller_bonus: true })} />);
    expect(screen.getByLabelText(t.ui.defaultStepLabel)).toBeInTheDocument();
  });

  it("при «Равняться» и включении флажка в форме шаг появляется, а при выключении — нет и не уходит", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, shopWith({ strategy: "match" })));
    render(<Harness initial={shopWith({ strategy: "match", seller_bonus: true, default_step: 3 })} />);
    change(t.ui.defaultStepLabel, "5");
    fireEvent.click(screen.getByLabelText(t.ui.sellerBonusLabel));
    expect(screen.queryByLabelText(t.ui.defaultStepLabel)).toBeNull();
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ seller_bonus: false });
  });
});

describe("ShopSettingsForm: ошибки (Т26)", () => {
  it("422 по городу при включении бота — подсказка у поля города", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, { code: "validation_error", fields: ["body.city_id"] }),
    );
    render(<Harness initial={makeShop()} />);
    typeCity("");
    pickMode("dry_run");
    fireEvent.click(save());
    expect(await screen.findByText(t.ui.cityRequired)).toBeInTheDocument();
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "dry_run" });
    expect(screen.getByLabelText(t.botMode.dry_run)).toBeChecked();
  });

  it("422 по городу и другому полю — подсказка у города и остальные поля общим текстом", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, { code: "validation_error", fields: ["body.city_id", "body.step"] }),
    );
    render(<Harness initial={makeShop()} />);
    typeCity("");
    pickMode("dry_run");
    fireEvent.click(save());
    expect(await screen.findByText(t.ui.cityRequired)).toBeInTheDocument();
    const alerts = screen.getAllByRole("alert").map((a) => a.textContent ?? "");
    expect(alerts.some((a) => a.includes(t.fields["body.step"]))).toBe(true);
  });

  it.each([
    ["0", t.ui.range],
    ["1.5", t.ui.invalidInt],
    ["", t.ui.required],
  ])("шаг по умолчанию %j — текст у поля, запроса нет", (value, text) => {
    render(<Harness initial={makeShop()} />);
    change(t.ui.defaultStepLabel, value);
    fireEvent.click(save());
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("код города не из цифр — текст, запроса нет", () => {
    render(<Harness initial={makeShop()} />);
    typeCity("Алматы");
    fireEvent.click(save());
    expect(screen.getByText(t.ui.cityInvalid)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("ShopSettingsForm: переинициализация (Т48, шаг магазина)", () => {
  it("новый объект от родителя сбрасывает несохранённые правки", () => {
    render(
      <Harness
        initial={makeShop({ default_step: 1, city_id: "750000000" })}
        next={makeShop({ default_step: 7, city_id: "750000000" })}
      />,
    );
    change(t.ui.defaultStepLabel, "5");
    expect(save()).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "родитель" }));
    expect(screen.getByLabelText(t.ui.defaultStepLabel)).toHaveValue("7");
    expect(save()).toBeDisabled();
  });

  it("422 по городу: само поле города не дублируется в общем тексте", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, { code: "validation_error", fields: ["body.city_id", "body.step"] }),
    );
    render(<Harness initial={makeShop()} />);
    typeCity("");
    pickMode("dry_run");
    fireEvent.click(save());
    await screen.findByText(t.ui.cityRequired);
    const general = screen.getAllByRole("alert").filter((a) => a.textContent !== t.ui.cityRequired);
    expect(general.length).toBeGreaterThan(0);
    for (const a of general) expect(a.textContent).not.toContain(t.fields["body.city_id"]);
  });

  it("422 без города: общий текст с полями, подсказки у города нет", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, { code: "validation_error", fields: ["body.step"] }),
    );
    render(<Harness initial={makeShop()} />);
    pickMode("dry_run");
    fireEvent.click(save());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(t.fields["body.step"]);
    expect(screen.queryByText(t.ui.cityRequired)).toBeNull();
  });

  it("422 с ожиданием: время повтора доходит до текста ошибки", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(422, {
        code: "validation_error",
        fields: ["body.city_id", "body.step"],
        retry_after_seconds: 90,
      }),
    );
    render(<Harness initial={makeShop()} />);
    typeCity("");
    pickMode("dry_run");
    fireEvent.click(save());
    await screen.findByText(t.ui.cityRequired);
    const texts = screen.getAllByRole("alert").map((a) => a.textContent ?? "");
    expect(texts.some((x) => x.includes(t.common.retryPrefix))).toBe(true);
  });
});

describe("ShopSettingsForm: город по умолчанию (Н10, ADR 0014)", () => {
  it("город не задан — подставлен 710000000 с пометкой, «Сохранить» активна", () => {
    render(<Harness initial={makeShop()} />);
    expect(screen.getByLabelText(t.ui.cityLabel)).toHaveValue("710000000");
    expect(screen.getByText(t.ui.cityDefaulted)).toBeInTheDocument();
    expect(t.ui.cityDefaulted).toContain("Астана");
    expect(t.ui.cityHint).toContain("710000000 — Астана");
    expect(save()).toBeEnabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("«Сохранить» без правок шлёт только город; после ответа пометка исчезает", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "710000000" })));
    render(<Harness initial={makeShop()} />);
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/shops/${makeShop().id}/settings`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("PATCH");
    expect(sentBody(fetchMock)).toEqual({ city_id: "710000000" });
    await vi.waitFor(() => expect(save()).toBeDisabled());
    expect(screen.queryByText(t.ui.cityDefaulted)).toBeNull();
    expect(screen.getByLabelText(t.ui.cityLabel)).toHaveValue("710000000");
  });

  it("включённый продавцом бот уходит вместе с подставленным городом", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, makeShop({ city_id: "710000000", bot_mode: "dry_run" })),
    );
    render(<Harness initial={makeShop({ bot_mode: "off" })} />);
    pickMode("dry_run");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ bot_mode: "dry_run", city_id: "710000000" });
  });

  it("стёртое поле — пометки нет, «Сохранить» заблокирована, запросов нет", () => {
    render(<Harness initial={makeShop()} />);
    typeCity("  ");
    expect(screen.queryByText(t.ui.cityDefaulted)).toBeNull();
    expect(save()).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("свой код города — пометки нет, уходит без пробелов", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "123" })));
    render(<Harness initial={makeShop()} />);
    typeCity(" 123 ");
    expect(screen.queryByText(t.ui.cityDefaulted)).toBeNull();
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(sentBody(fetchMock)).toEqual({ city_id: "123" });
  });

  it("новый объект без города подставляет город заново", () => {
    render(
      <Harness
        initial={makeShop({ city_id: "710000000" })}
        next={makeShop({ city_id: null })}
      />,
    );
    expect(screen.queryByText(t.ui.cityDefaulted)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "родитель" }));
    expect(screen.getByLabelText(t.ui.cityLabel)).toHaveValue("710000000");
    expect(screen.getByText(t.ui.cityDefaulted)).toBeInTheDocument();
    expect(save()).toBeEnabled();
  });
});

describe("ShopSettingsForm: список городов (П1, ADR 0052)", () => {
  const select = () => screen.getByLabelText(t.ui.cityLabel);

  it("Т22: три города и «Другой код», выбран текущий; выбор города уходит в PATCH", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "710000000" })));
    render(<Harness initial={makeShop({ city_id: "750000000" })} cities={THREE} />);
    expect(optionLabels()).toEqual([
      "Астана — 710000000",
      "Алматы — 750000000",
      "Петропавловск — 591010000",
      t.ui.cityOther,
    ]);
    expect(select()).toHaveValue("750000000");
    fireEvent.change(select(), { target: { value: "710000000" } });
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(sentBody(fetchMock)).toEqual({ city_id: "710000000" });
  });

  it("Т23: «Другой код» показывает поле с текущим кодом; ввод уходит в PATCH", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, makeShop({ city_id: "591010001" })));
    render(<Harness initial={makeShop({ city_id: "750000000" })} cities={THREE} />);
    expect(screen.queryByLabelText(t.ui.cityCodeLabel)).toBeNull();
    fireEvent.change(select(), { target: { value: CITY_OTHER } });
    expect(screen.getByLabelText(t.ui.cityCodeLabel)).toHaveValue("750000000");
    change(t.ui.cityCodeLabel, "591010001");
    fireEvent.click(save());
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(sentBody(fetchMock)).toEqual({ city_id: "591010001" });
  });

  it("Т23: набираемый код не становится пунктом списка", () => {
    render(<Harness initial={makeShop({ city_id: "750000000" })} cities={THREE} />);
    fireEvent.change(select(), { target: { value: CITY_OTHER } });
    change(t.ui.cityCodeLabel, "5910");
    expect(optionLabels()).not.toContain("5910");
    expect(optionLabels()).toEqual([
      "Астана — 710000000",
      "Алматы — 750000000",
      "Петропавловск — 591010000",
      t.ui.cityOther,
    ]);
    expect(select()).toHaveValue(CITY_OTHER);
  });

  it("Т23: код не из цифр — текст ошибки, запроса нет", () => {
    render(<Harness initial={makeShop({ city_id: "750000000" })} cities={THREE} />);
    fireEvent.change(select(), { target: { value: CITY_OTHER } });
    change(t.ui.cityCodeLabel, "abc");
    fireEvent.click(save());
    expect(screen.getByText(t.ui.cityInvalid)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("Т24: код вне справочника — отдельный выбранный пункт, «Сохранить» заблокирована", () => {
    render(<Harness initial={makeShop({ city_id: "123" })} cities={THREE} />);
    expect(optionLabels()).toContain("123");
    expect(select()).toHaveValue("123");
    expect(save()).toBeDisabled();
  });

  it("Т25: справочник пуст — текущий код и «Другой код»", () => {
    render(<Harness initial={makeShop({ city_id: "750000000" })} cities={[]} />);
    expect(optionLabels()).toEqual(["750000000", t.ui.cityOther]);
  });

  it("Т25: города нет — выбран 710000000 и видна пометка", () => {
    render(<Harness initial={makeShop({ city_id: null })} cities={[]} />);
    expect(select()).toHaveValue("710000000");
    expect(screen.getByText(t.ui.cityDefaulted)).toBeInTheDocument();
  });

  it("новый объект магазина закрывает ручной ввод", () => {
    render(
      <Harness
        initial={makeShop({ city_id: "750000000" })}
        next={makeShop({ city_id: "710000000" })}
        cities={THREE}
      />,
    );
    fireEvent.change(select(), { target: { value: CITY_OTHER } });
    expect(screen.getByLabelText(t.ui.cityCodeLabel)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "родитель" }));
    expect(screen.queryByLabelText(t.ui.cityCodeLabel)).toBeNull();
    expect(select()).toHaveValue("710000000");
  });
});
