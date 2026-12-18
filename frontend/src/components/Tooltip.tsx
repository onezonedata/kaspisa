"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import {
  freeStrips,
  inBand,
  nearX,
  pickStrip,
  sideBand,
  stripX,
  type Band,
  type Box,
  type StripPick,
} from "@/lib/tip-place";

const GAP = 6;
const MARGIN = 8;
// Уже этой полосы пузырь сбоку от кнопки не ставится: текст превратился бы в узкий столбик.
const MIN_SIDE = 200;
const LEAVE_DELAY_MS = 100;

/**
 * Подсказка без библиотек (ADR 0059): полный текст по наведению мыши и по фокусу с клавиатуры.
 * Кнопка-обёртка нужна, чтобы подсказка была доступна клавишей Tab; пузырь всегда в разметке,
 * когда закрыт — `hidden`, а `aria-describedby` описывает кнопку и в этом случае.
 * Пузырь стоит с `position: fixed`: у предков не должно быть `transform`, `filter`, `contain`
 * и `will-change`, иначе блок отсчёта сменится и позиция уедет.
 */
export function Tooltip({ text, children }: { text: string; children: ReactNode }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [via, setVia] = useState<"mouse" | "key">("key");
  const triggerRef = useRef<HTMLButtonElement>(null);
  const bubbleRef = useRef<HTMLSpanElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const focused = useRef(false);
  // После Escape подсказка не открывается снова, пока указатель не ушёл или фокус не потерян.
  const dismissed = useRef(false);
  // Касание: каким указателем нажата кнопка и была ли подсказка открыта до нажатия. Нужны, потому что
  // iOS не даёт кнопке фокус (подсказка открывается только по click), а Android даёт его до click.
  const lastPointer = useRef<string | null>(null);
  const wasOpen = useRef(false);

  const cancelClose = () => window.clearTimeout(timer.current);

  /** Ставит пузырь у кнопки; возвращает false, если кнопка целиком вышла из видимой части рамки. */
  function place(): boolean {
    const trigger = triggerRef.current;
    const bubble = bubbleRef.current;
    if (trigger === null || bubble === null) return true;
    const r = trigger.getBoundingClientRect();
    const frame = trigger.closest(".table-scroll");
    // Поля копируются явно: у DOMRect они — свойства прототипа, а не собственные.
    const fr = frame?.getBoundingClientRect();
    const box = fr
      ? { top: fr.top, bottom: fr.bottom, left: fr.left, right: fr.right }
      : { top: 0, bottom: window.innerHeight, left: 0, right: window.innerWidth };
    if (frame) {
      // Закреплённые шапка и столбцы закрывают край рамки: видимая часть начинается за ними.
      const head = frame.querySelector("thead th");
      if (head && getComputedStyle(head).position === "sticky") {
        box.top = Math.max(box.top, head.getBoundingClientRect().bottom);
      }
      const pin = frame.querySelector("thead th.pin-product");
      if (pin && getComputedStyle(pin).position === "sticky") {
        box.left = Math.max(box.left, pin.getBoundingClientRect().right);
      }
    }
    if (r.bottom < box.top || r.top > box.bottom || r.right < box.left || r.left > box.right) {
      return false;
    }
    // Сброс перед замером: прежние left и maxWidth исказили бы естественный размер пузыря.
    bubble.style.left = "0px";
    bubble.style.top = "0px";
    bubble.style.maxWidth = "";
    let { width, height } = bubble.getBoundingClientRect();
    const topLimit = Math.max(box.top, MARGIN);
    // Сужает пузырь до `limit` и замеряет его заново: высота после переноса строк другая.
    const narrow = (limit: number) => {
      bubble.style.maxWidth = `${limit}px`;
      ({ width, height } = bubble.getBoundingClientRect());
    };
    const above = () => {
      const top = r.top - GAP - height;
      return top < topLimit ? r.bottom + GAP : top;
    };

    const tbody = trigger.closest("tbody");
    if (tbody === null) {
      // Подсказка вне таблицы: над кнопкой, если помещается, иначе под ней.
      bubble.style.top = `${above()}px`;
      bubble.style.left = `${Math.min(Math.max(r.left, MARGIN), window.innerWidth - width - MARGIN)}px`;
      return true;
    }

    // Подсказка в строке таблицы: в ближайшей полосе без ссылок, кнопок и полей на высоте пузыря:
    // сбоку, над строкой кнопки, под ней.
    const area = { left: Math.max(box.left, MARGIN), right: Math.min(box.right, window.innerWidth - MARGIN) };
    const boxes: Box[] = [];
    for (const el of tbody.querySelectorAll("a[href], button, input")) {
      const b = el.getBoundingClientRect();
      boxes.push({ left: b.left, right: b.right, top: b.top, bottom: b.bottom });
    }
    // Оценка высоты сверху: в любой выбранной полосе пузырь не уже MIN_SIDE, значит не выше этой.
    let hMax = height;
    if (width > MIN_SIDE) {
      bubble.style.maxWidth = `${MIN_SIDE}px`;
      hMax = bubble.getBoundingClientRect().height;
      bubble.style.maxWidth = "";
    }
    const bottomLimit = window.innerHeight - MARGIN;
    const pickIn = (band: Band) =>
      pickStrip(freeStrips(area, inBand(boxes, band), GAP), { left: r.left, right: r.right }, MIN_SIDE);

    // (а) Сбоку: верх по верху кнопки, но не выше низа шапки и не ниже окна.
    const side = pickIn(sideBand(r.top, hMax, topLimit, bottomLimit));
    if (side !== null) {
      let x = stripX(side, width);
      if (x.width < width) {
        narrow(x.width);
        x = stripX(side, width);
      }
      bubble.style.left = `${x.left}px`;
      bubble.style.top = `${Math.max(topLimit, Math.min(r.top, bottomLimit - height))}px`;
      return true;
    }

    // Над и под отсчёт идёт от строки, а не от кнопки: своя строка в пояс не входит.
    const rowEl = trigger.closest("tr");
    if (rowEl !== null) {
      const row = rowEl.getBoundingClientRect();
      const put = (pick: StripPick, top: (h: number) => number) => {
        let x = nearX(pick.strip, r, width);
        if (x.width < width) {
          narrow(x.width);
          x = nearX(pick.strip, r, width);
        }
        bubble.style.left = `${x.left}px`;
        bubble.style.top = `${top(height)}px`;
      };
      // (б) Над строкой, если пузырь помещается ниже topLimit.
      if (row.top - GAP - hMax >= topLimit) {
        const over = pickIn({ top: row.top - GAP - hMax, bottom: row.top - GAP });
        if (over !== null) {
          put(over,(h) => row.top - GAP - h);
          return true;
        }
      }
      // (в) Под строкой.
      const below = pickIn({ top: row.bottom + GAP, bottom: row.bottom + GAP + hMax });
      if (below !== null) {
        put(below, () => row.bottom + GAP);
        return true;
      }
    }

    // Полосы нет: над или под кнопкой, в границах своей ячейки, чтобы закрыть только свой столбец.
    const cell = trigger.closest("td")?.getBoundingClientRect();
    const left = Math.max(cell ? cell.left : r.left, area.left);
    const room = Math.min(cell ? cell.right : r.right, area.right) - left;
    if (room > 0 && room < width) narrow(room);
    bubble.style.left = `${left}px`;
    bubble.style.top = `${above()}px`;
    return true;
  }

  useLayoutEffect(() => {
    if (open) place();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let frame = 0;
    const reposition = () => {
      if (frame !== 0) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        if (!place()) setOpen(false);
      });
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      dismissed.current = true;
      setOpen(false);
    };
    // Касание вне кнопки (в том числе по самому пузырю) закрывает подсказку.
    const onDown = (event: PointerEvent) => {
      if (event.pointerType === "mouse") return;
      if (triggerRef.current?.contains(event.target as Node)) return;
      setOpen(false);
    };
    window.addEventListener("scroll", reposition, true);
    window.addEventListener("resize", reposition);
    window.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onDown, true);
    return () => {
      document.removeEventListener("pointerdown", onDown, true);
      window.cancelAnimationFrame(frame);
      window.removeEventListener("scroll", reposition, true);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return (
    <span
      className="tip"
      onPointerEnter={(event) => {
        if (event.pointerType !== "mouse") return;
        cancelClose();
        if (dismissed.current) return;
        if (!open) setVia("mouse");
        setOpen(true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "mouse") return;
        dismissed.current = false;
        cancelClose();
        if (focused.current) return;
        timer.current = window.setTimeout(() => setOpen(false), LEAVE_DELAY_MS);
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        className="tip-trigger"
        aria-describedby={id}
        onFocus={() => {
          focused.current = true;
          cancelClose();
          setVia("key");
          setOpen(true);
        }}
        onBlur={() => {
          focused.current = false;
          dismissed.current = false;
          lastPointer.current = null;
          setOpen(false);
        }}
        onPointerDown={(event) => {
          lastPointer.current = event.pointerType;
          wasOpen.current = bubbleRef.current !== null && !bubbleRef.current.hidden;
        }}
        onPointerCancel={() => {
          lastPointer.current = null;
        }}
        onClick={() => {
          const pointer = lastPointer.current;
          lastPointer.current = null;
          // Мышь и клавиатура открываются наведением и фокусом; click переключает только после касания.
          if (pointer !== "touch" && pointer !== "pen") return;
          dismissed.current = false;
          setVia("key");
          setOpen(!wasOpen.current);
        }}
      >
        {children}
      </button>
      <span ref={bubbleRef} role="tooltip" id={id} className="tip-bubble" hidden={!open} data-via={via}>
        {text}
      </span>
    </span>
  );
}
