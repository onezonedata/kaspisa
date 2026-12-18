import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { t } from "@/i18n";
import { agoText, useAutoRefresh } from "./auto-refresh";

describe("agoText (Т29)", () => {
  it.each([
    [0, t.ui.updatedJustNow],
    [4, t.ui.updatedJustNow],
    [-3, t.ui.updatedJustNow],
    [5, "обновлено 5 с назад"],
    [59, "обновлено 59 с назад"],
    [60, "обновлено 1 мин назад"],
    [3599, "обновлено 59 мин назад"],
    [3600, "обновлено 1 ч назад"],
  ])("%i с → «%s»", (seconds, expected) => {
    expect(agoText(seconds)).toBe(expected);
  });
});

let visibility: "visible" | "hidden" = "visible";
function setVisibility(value: "visible" | "hidden") {
  visibility = value;
  document.dispatchEvent(new Event("visibilitychange"));
}
const T0 = 1_800_000_000_000;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(T0);
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
});
afterEach(() => {
  vi.useRealTimers();
  // @ts-expect-error: возвращаем встроенное свойство документа
  delete document.visibilityState;
});

interface Props {
  active: boolean;
  busy: boolean;
  loadedAt: number | null;
}
const start: Props = { active: true, busy: false, loadedAt: T0 };

function setup(initial: Props = start) {
  const refresh = vi.fn();
  const hook = renderHook((props: Props) => useAutoRefresh({ ...props, refresh }), {
    initialProps: initial,
  });
  return { refresh, ...hook };
}
const advance = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

describe("useAutoRefresh (Т31)", () => {
  it("вызывает refresh ровно через 30 с после loadedAt, не раньше", () => {
    const { refresh } = setup();
    advance(29_999);
    expect(refresh).not.toHaveBeenCalled();
    advance(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("active = false: за 120 с ни одного вызова", () => {
    const { refresh } = setup({ ...start, active: false });
    advance(120_000);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("loadedAt = null: таймера нет", () => {
    const { refresh } = setup({ ...start, loadedAt: null });
    advance(120_000);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("вкладка скрыта: за 120 с ни одного вызова", () => {
    visibility = "hidden";
    const { refresh } = setup();
    advance(120_000);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("скрыта на 40 с, затем показана — вызов сразу при показе", () => {
    const { refresh } = setup();
    advance(1000);
    act(() => setVisibility("hidden"));
    advance(40_000);
    expect(refresh).not.toHaveBeenCalled();
    act(() => setVisibility("visible"));
    advance(0);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("скрыта на 10 с после t0, затем показана — вызов в t0 + 30 с", () => {
    const { refresh } = setup();
    act(() => setVisibility("hidden"));
    advance(10_000);
    act(() => setVisibility("visible"));
    expect(refresh).not.toHaveBeenCalled();
    advance(19_999);
    expect(refresh).not.toHaveBeenCalled();
    advance(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("занято в момент срабатывания: вызова нет, следующая попытка через 30 с", () => {
    const { refresh, rerender } = setup({ ...start, busy: true });
    advance(30_000);
    expect(refresh).not.toHaveBeenCalled();
    rerender({ ...start, busy: false });
    advance(29_999);
    expect(refresh).not.toHaveBeenCalled();
    advance(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("новый loadedAt = t0 + 20 с: срабатывание в t0 + 50 с", () => {
    const { refresh, rerender } = setup();
    advance(20_000);
    rerender({ ...start, loadedAt: T0 + 20_000 });
    advance(29_999);
    expect(refresh).not.toHaveBeenCalled();
    advance(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("ошибка перечитывания (loadedAt не меняется): не чаще раза в 30 с", () => {
    const { refresh } = setup();
    advance(30_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    advance(29_999);
    expect(refresh).toHaveBeenCalledTimes(1);
    advance(1);
    expect(refresh).toHaveBeenCalledTimes(2);
  });
});

describe("useAutoRefresh: серия не длиннее 20 срабатываний (Т51)", () => {
  /** Имитирует успешное перечитывание: каждое срабатывание приносит новый loadedAt. */
  function setupLoop() {
    const refresh = vi.fn();
    const hook = renderHook(
      (props: Props) =>
        useAutoRefresh({
          ...props,
          refresh: () => {
            refresh();
            hookRerender({ ...props, loadedAt: Date.now() });
          },
        }),
      { initialProps: start },
    );
    const hookRerender = hook.rerender;
    return { refresh, ...hook };
  }

  it("при active всё время — ровно 20 вызовов за 15 мин", () => {
    const { refresh } = setupLoop();
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(20);
  });

  it("после restart() снова до 20", () => {
    const { refresh, result } = setupLoop();
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(20);
    act(() => result.current.restart());
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(40);
  });

  it("active стал false, затем true — счёт сначала", () => {
    const { refresh, rerender } = setupLoop();
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(20);
    rerender({ ...start, active: false, loadedAt: Date.now() });
    rerender({ ...start, active: true, loadedAt: Date.now() });
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(40);
  });

  it("loadedAt стал null (смена фильтра) — счёт сначала", () => {
    const { refresh, rerender } = setupLoop();
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(20);
    rerender({ ...start, loadedAt: null });
    rerender({ ...start, loadedAt: Date.now() });
    advance(15 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(40);
  });

  it("размонтирование и новый показ — счёт сначала", () => {
    const first = setupLoop();
    advance(15 * 60_000);
    expect(first.refresh).toHaveBeenCalledTimes(20);
    first.unmount();
    const second = setupLoop();
    advance(15 * 60_000);
    expect(second.refresh).toHaveBeenCalledTimes(20);
  });
});
