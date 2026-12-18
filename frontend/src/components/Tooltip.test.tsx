import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Tooltip } from "./Tooltip";

const TEXT = "Полный текст решения бота";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function setup() {
  render(
    <Tooltip text={TEXT}>
      <span>Итог</span>
    </Tooltip>,
  );
  const trigger = screen.getByRole("button", { name: "Итог" });
  const bubble = screen.getByRole("tooltip", { hidden: true });
  return { trigger, bubble, wrap: trigger.parentElement as HTMLElement };
}

const pointer = (type: string, target: Element, pointerType: string) =>
  fireEvent(
    target,
    new PointerEvent(type, { bubbles: type === "pointerover" || type === "pointerout", pointerType }),
  );
const enter = (el: Element, pointerType = "mouse") => pointer("pointerover", el, pointerType);
const leave = (el: Element, pointerType = "mouse") => pointer("pointerout", el, pointerType);

describe("Т9. Tooltip", () => {
  it("закрыта: пузырь hidden, описание кнопки — полный текст", () => {
    const { trigger, bubble } = setup();
    expect(bubble).toHaveAttribute("hidden");
    expect(trigger).toHaveAccessibleDescription(TEXT);
  });

  it("фокус открывает сразу, уход фокуса закрывает", () => {
    const { trigger, bubble } = setup();
    fireEvent.focus(trigger);
    expect(bubble).toBeVisible();
    fireEvent.blur(trigger);
    expect(bubble).not.toBeVisible();
  });

  it("Escape при фокусе закрывает, фокус остаётся, событие отменено", () => {
    const { trigger, bubble } = setup();
    act(() => trigger.focus());
    expect(bubble).toBeVisible();
    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    act(() => {
      trigger.dispatchEvent(event);
    });
    expect(bubble).not.toBeVisible();
    expect(trigger).toHaveFocus();
    expect(event.defaultPrevented).toBe(true);
  });

  it("мышь открывает наведением, касание — нет", () => {
    const { bubble, wrap } = setup();
    enter(wrap, "touch");
    expect(bubble).not.toBeVisible();
    enter(wrap, "mouse");
    expect(bubble).toBeVisible();
  });

  it("уход мыши закрывает через 100 мс", () => {
    const { bubble, wrap } = setup();
    enter(wrap);
    leave(wrap);
    act(() => void vi.advanceTimersByTime(99));
    expect(bubble).toBeVisible();
    act(() => void vi.advanceTimersByTime(2));
    expect(bubble).not.toBeVisible();
  });

  it("возврат мыши на пузырь до 100 мс отменяет закрытие", () => {
    const { bubble, wrap } = setup();
    enter(wrap);
    leave(wrap);
    act(() => void vi.advanceTimersByTime(50));
    enter(bubble);
    act(() => void vi.advanceTimersByTime(200));
    expect(bubble).toBeVisible();
  });

  it("Escape при открытии мышью закрывает подсказку и не пускает событие дальше", () => {
    const { bubble, wrap } = setup();
    const outer = vi.fn();
    document.addEventListener("keydown", outer);
    enter(wrap);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(bubble).not.toBeVisible();
    expect(outer).not.toHaveBeenCalled();
    document.removeEventListener("keydown", outer);
  });

  it("прокрутка пересчитывает позицию, пока кнопка видна, и закрывает, когда она вне рамки", () => {
    render(
      <div className="table-scroll">
        <Tooltip text={TEXT}>
          <span>Итог</span>
        </Tooltip>
      </div>,
    );
    const trigger = screen.getByRole("button", { name: "Итог" });
    const bubble = screen.getByRole("tooltip", { hidden: true });
    const frame = document.querySelector(".table-scroll")!;
    let triggerTop = 100;
    const rect = (top: number, bottom: number): DOMRect =>
      ({ top, bottom, left: 50, right: 150, width: 100, height: bottom - top, x: 50, y: top }) as DOMRect;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this === frame) return rect(50, 400);
      if (this === trigger) return rect(triggerTop, triggerTop + 20);
      return rect(0, 0);
    });

    fireEvent.focus(trigger);
    expect(bubble.style.top).toBe("94px");

    triggerTop = 200;
    fireEvent.scroll(window);
    act(() => void vi.advanceTimersByTime(20));
    expect(bubble).toBeVisible();
    expect(bubble.style.top).toBe("194px");

    triggerTop = 500;
    fireEvent.scroll(window);
    act(() => void vi.advanceTimersByTime(20));
    expect(bubble).not.toBeVisible();
  });
});

describe("Tooltip: размещение и закреплённая шапка", () => {
  const rect = (top: number, bottom: number, left = 50, right = 150): DOMRect =>
    ({ top, bottom, left, right, width: right - left, height: bottom - top, x: left, y: top }) as DOMRect;

  it("пузырь над кнопкой, если помещается; под ней, если сверху нет места", () => {
    const { trigger, bubble } = setup();
    let triggerTop = 300;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this === trigger) return rect(triggerTop, triggerTop + 20);
      if (this === bubble) return rect(0, 40, 0, 200);
      return rect(0, 0);
    });
    fireEvent.focus(trigger);
    expect(bubble.style.top).toBe("254px");
    fireEvent.blur(trigger);
    triggerTop = 20;
    fireEvent.focus(trigger);
    expect(bubble.style.top).toBe("46px");
  });

  it("кнопка под закреплённой шапкой — подсказка закрывается", () => {
    render(
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th style={{ position: "sticky" }}>Шапка</th>
            </tr>
          </thead>
        </table>
        <Tooltip text={TEXT}>
          <span>Итог</span>
        </Tooltip>
      </div>,
    );
    const trigger = screen.getByRole("button", { name: "Итог" });
    const bubble = screen.getByRole("tooltip", { hidden: true });
    const frame = document.querySelector(".table-scroll")!;
    const head = document.querySelector("th")!;
    let triggerTop = 200;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this === frame) return rect(50, 400);
      if (this === head) return rect(50, 90);
      if (this === trigger) return rect(triggerTop, triggerTop + 20);
      return rect(0, 0);
    });
    fireEvent.focus(trigger);
    expect(bubble).toBeVisible();
    triggerTop = 60;
    fireEvent.scroll(window);
    act(() => void vi.advanceTimersByTime(20));
    expect(bubble).not.toBeVisible();
  });
});

/** Событие указателя, которое доходит до корня React (всплывает). */
const touch = (type: string, target: Element, pointerType = "touch") =>
  fireEvent(target, new PointerEvent(type, { bubbles: true, cancelable: true, pointerType }));

describe("Tooltip: касание (Т12–Т15, Т44)", () => {
  it("Т12. iOS: касание без focus открывает, повторное закрывает", () => {
    const { trigger, bubble } = setup();
    touch("pointerdown", trigger);
    touch("pointerup", trigger);
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
    touch("pointerdown", trigger);
    touch("pointerup", trigger);
    fireEvent.click(trigger);
    expect(bubble).not.toBeVisible();
  });

  it("Т13. Android: focus до click открывает один раз, повторное касание закрывает, blur закрывает", () => {
    const { trigger, bubble } = setup();
    touch("pointerdown", trigger);
    fireEvent.focus(trigger);
    touch("pointerup", trigger);
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
    touch("pointerdown", trigger);
    touch("pointerup", trigger);
    fireEvent.click(trigger);
    expect(bubble).not.toBeVisible();
    touch("pointerdown", trigger);
    touch("pointerup", trigger);
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
    fireEvent.blur(trigger);
    expect(bubble).not.toBeVisible();
  });

  it("Т14. касание вне кнопки и по самому пузырю закрывает; после этого кнопка открывает снова", () => {
    const { trigger, bubble } = setup();
    const open = () => {
      touch("pointerdown", trigger);
      touch("pointerup", trigger);
      fireEvent.click(trigger);
    };
    open();
    expect(bubble).toBeVisible();
    touch("pointerdown", document.body);
    expect(bubble).not.toBeVisible();

    open();
    expect(bubble).toBeVisible();
    touch("pointerdown", bubble);
    expect(bubble).not.toBeVisible();

    open();
    expect(bubble).toBeVisible();
  });

  it("Т15. мышь и клавиатура подсказку не переключают", () => {
    const { trigger, bubble, wrap } = setup();
    enter(wrap);
    expect(bubble).toBeVisible();
    touch("pointerdown", trigger, "mouse");
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
    fireEvent.blur(trigger);
    expect(bubble).not.toBeVisible();

    fireEvent.focus(trigger);
    expect(bubble).toBeVisible();
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
  });

  it("перо (pen) переключает подсказку, как касание", () => {
    const { trigger, bubble } = setup();
    touch("pointerdown", trigger, "pen");
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
    touch("pointerdown", trigger, "pen");
    fireEvent.click(trigger);
    expect(bubble).not.toBeVisible();
  });

  it("после Escape наведение без ухода мыши не открывает подсказку снова; после ухода — открывает", () => {
    const { bubble, wrap } = setup();
    enter(wrap);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(bubble).not.toBeVisible();
    enter(wrap);
    expect(bubble).not.toBeVisible();
    leave(wrap);
    act(() => void vi.advanceTimersByTime(200));
    enter(wrap);
    expect(bubble).toBeVisible();
  });

  it("Т44. касание стало прокруткой: состояние не меняется, Enter не закрывает по старому состоянию", () => {
    const { trigger, bubble } = setup();
    touch("pointerdown", trigger);
    touch("pointercancel", trigger);
    expect(bubble).not.toBeVisible();
    fireEvent.focus(trigger);
    expect(bubble).toBeVisible();
    fireEvent.click(trigger);
    expect(bubble).toBeVisible();
  });
});

describe("Tooltip: место пузыря в таблице (Т42, Т43)", () => {
  type Box = [top: number, bottom: number, left: number, right: number];
  const rect = ([top, bottom, left, right]: Box): DOMRect =>
    ({ top, bottom, left, right, width: right - left, height: bottom - top, x: left, y: top }) as DOMRect;

  /**
   * Три строки: глаз и кнопка-подсказка, у каждой строки своя высота (строка n занимает
   * 60 px, строка 2 — 280–340). Геометрию задают подменой getBoundingClientRect.
   */
  function mount() {
    render(
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th style={{ position: "sticky" }}>Шапка</th>
            </tr>
          </thead>
          <tbody>
            {[1, 2, 3].map((n) => (
              <tr key={n} data-n={n}>
                <td>
                  <button type="button" aria-label={`Глаз ${n}`} />
                </td>
                <td data-row={n}>
                  <Tooltip text={`Текст ${n}`}>
                    <span>Итог {n}</span>
                  </Tooltip>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>,
    );
    const frame = document.querySelector(".table-scroll")!;
    const head = document.querySelector("th")!;
    const rows = [1, 2, 3].map((n) => document.querySelector(`tr[data-n='${n}']`)!);
    const eyes = [1, 2, 3].map((n) => screen.getByRole("button", { name: `Глаз ${n}` }));
    const triggers = [1, 2, 3].map((n) => screen.getByRole("button", { name: `Итог ${n}` }));
    const bubbles = [1, 2, 3].map((n) => screen.getByText(`Текст ${n}`));
    const eyeBox = new Map<Element, Box>(eyes.map((el, i) => [el, [240 + 60 * i, 264 + 60 * i, 320, 344]]));
    const triggerBox = new Map<Element, Box>(triggers.map((el, i) => [el, [240 + 60 * i, 260 + 60 * i, 700, 880]]));
    const rowBox = new Map<Element, Box>(rows.map((el, i) => [el, [220 + 60 * i, 280 + 60 * i, 0, 1200]]));
    const cellBox = new Map<Element, Box>();
    const log: { left: string; maxWidth: string }[] = [];
    const headBox = { bottom: 90 };
    // Размер пузыря зависит от maxWidth: естественный, при 200px (оценка высоты) и после сужения.
    const bubbleSize = {
      natural: [300, 60] as [number, number],
      atMin: [200, 90] as [number, number],
      narrowed: [0, 0] as [number, number],
    };
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this === frame) return rect([50, 790, 0, 1200]);
      if (this === head) return rect([0, headBox.bottom, 0, 1200]);
      const box = eyeBox.get(this) ?? triggerBox.get(this) ?? rowBox.get(this) ?? cellBox.get(this);
      if (box) return rect(box);
      const index = bubbles.indexOf(this as HTMLElement);
      if (index >= 0) {
        const style = (this as HTMLElement).style;
        log.push({ left: style.left, maxWidth: style.maxWidth });
        const [w, h] =
          style.maxWidth === ""
            ? bubbleSize.natural
            : style.maxWidth === "200px"
              ? bubbleSize.atMin
              : bubbleSize.narrowed;
        return rect([0, h, 0, w]);
      }
      return rect([0, 0, 0, 0]);
    });
    vi.stubGlobal("innerWidth", 1280);
    vi.stubGlobal("innerHeight", 800);
    return { triggers, bubbles, eyes, eyeBox, rows, rowBox, triggerBox, cellBox, log, bubbleSize, headBox };
  }

  afterEach(() => vi.unstubAllGlobals());

  it("Т42. пузырь встаёт сбоку в полосу без кнопок, верх — по верху кнопки в пределах окна и шапки", () => {
    const { triggers, bubbles, triggerBox, bubbleSize, headBox } = mount();
    fireEvent.focus(triggers[1]);
    expect(bubbles[1].style.left).toBe("394px");
    expect(bubbles[1].style.top).toBe("300px");
    expect(bubbles[1].style.maxWidth).toBe("");
    fireEvent.blur(triggers[1]);

    // Кнопка у шапки: верх не выше низа шапки.
    headBox.bottom = 140;
    triggerBox.set(triggers[1], [120, 145, 700, 880]);
    fireEvent.focus(triggers[1]);
    expect(bubbles[1].style.top).toBe("140px");
    fireEvent.blur(triggers[1]);

    // Кнопка у низа рамки: пузырь не ниже окна.
    headBox.bottom = 90;
    bubbleSize.natural = [300, 80];
    triggerBox.set(triggers[1], [760, 780, 700, 880]);
    fireEvent.focus(triggers[1]);
    expect(bubbles[1].style.top).toBe("712px");
  });

  it("Т42. пузырь шире полосы сужается, высота замеряется заново", () => {
    const { triggers, bubbles, eyes, eyeBox, triggerBox, bubbleSize } = mount();
    bubbleSize.narrowed = [244, 80];
    eyeBox.set(eyes[1], [740, 764, 320, 344]);
    triggerBox.set(triggers[1], [740, 760, 600, 780]);
    fireEvent.focus(triggers[1]);
    expect(bubbles[1].style.maxWidth).toBe("244px");
    expect(bubbles[1].style.left).toBe("350px");
    // 800 − 80 − 8: по высоте после сужения, а не по естественной (732).
    expect(bubbles[1].style.top).toBe("712px");
  });

  it("Т43. нет свободной полосы ни сбоку, ни над, ни под кнопкой: пузырь в своей ячейке, стиль сброшен перед замером", () => {
    const { triggers, bubbles, eyes, eyeBox, rows, rowBox, triggerBox, cellBox, log, bubbleSize } = mount();
    eyeBox.set(eyes[0], [230, 254, 0, 1200]);
    eyeBox.set(eyes[1], [300, 324, 0, 1200]);
    eyeBox.set(eyes[2], [360, 384, 0, 1200]);
    triggerBox.set(triggers[1], [300, 320, 910, 1000]);
    cellBox.set(triggers[1].closest("td")!, [280, 340, 900, 1190]);
    bubbleSize.narrowed = [290, 80];

    fireEvent.focus(triggers[1]);
    expect(bubbles[1].style.maxWidth).toBe("290px");
    expect(bubbles[1].style.left).toBe("900px");
    expect(bubbles[1].style.top).toBe("214px");
    fireEvent.blur(triggers[1]);

    // Второе открытие: перед первым замером прежние left и maxWidth сброшены.
    triggerBox.set(triggers[1], [100, 120, 910, 1000]);
    rowBox.set(rows[1], [90, 130, 0, 1200]);
    eyeBox.set(eyes[1], [100, 124, 0, 1200]);
    eyeBox.set(eyes[0], [150, 174, 0, 1200]);
    log.length = 0;
    fireEvent.focus(triggers[1]);
    expect(log[0]).toEqual({ left: "0px", maxWidth: "" });
    expect(bubbles[1].style.top).toBe("126px");
  });

  it("над строкой: пузырь, верх которого ровно на нижней границе шапки, ещё помещается; на пиксель выше — нет", () => {
    // Строка 2 начинается с 280, оценка высоты 90, зазор 6: верх пузыря над строкой — 184.
    let m = mount();
    m.eyeBox.set(m.eyes[1], [300, 324, 0, 1200]);
    m.headBox.bottom = 184;
    fireEvent.focus(m.triggers[1]);
    expect(m.bubbles[1].style.top).toBe("214px");
    fireEvent.blur(m.triggers[1]);
    cleanup();
    vi.restoreAllMocks();

    m = mount();
    m.eyeBox.set(m.eyes[1], [300, 324, 0, 1200]);
    m.headBox.bottom = 185;
    fireEvent.focus(m.triggers[1]);
    // Не помещается: под строкой, от её низа (340 + 6).
    expect(m.bubbles[1].style.top).toBe("346px");
  });

  it("Т49. полоса на высоте пузыря: кнопка другой строки не мешает; нет места сбоку — над строкой, над ней — под ней", () => {
    // (а) глаз другой строки во всю ширину поясу сбоку не мешает.
    let m = mount();
    m.eyeBox.set(m.eyes[0], [240, 264, 0, 1200]);
    fireEvent.focus(m.triggers[1]);
    expect(m.bubbles[1].style.left).toBe("394px");
    expect(m.bubbles[1].style.top).toBe("300px");
    expect(m.bubbles[1].style.maxWidth).toBe("");
    fireEvent.blur(m.triggers[1]);
    cleanup();
    vi.restoreAllMocks();

    // (б) сбоку закрыто глазом своей строки: над строкой, от верха строки, а не от кнопки.
    m = mount();
    m.eyeBox.set(m.eyes[1], [300, 324, 0, 1200]);
    fireEvent.focus(m.triggers[1]);
    expect(m.bubbles[1].style.left).toBe("394px");
    expect(m.bubbles[1].style.top).toBe("214px");
    expect(m.bubbles[1].style.maxWidth).toBe("");
    fireEvent.blur(m.triggers[1]);
    cleanup();
    vi.restoreAllMocks();

    // (в) сбоку закрыто, над строкой не помещается: под строкой, от её низа.
    m = mount();
    m.triggerBox.set(m.triggers[1], [120, 140, 700, 880]);
    m.rowBox.set(m.rows[1], [110, 150, 0, 1200]);
    m.eyeBox.set(m.eyes[1], [120, 144, 0, 1200]);
    m.eyeBox.set(m.eyes[0], [160, 184, 900, 1200]);
    m.triggerBox.set(m.triggers[0], [400, 420, 700, 880]);
    fireEvent.focus(m.triggers[1]);
    expect(m.bubbles[1].style.left).toBe("594px");
    expect(m.bubbles[1].style.top).toBe("156px");
    expect(m.bubbles[1].style.maxWidth).toBe("");
  });
});
