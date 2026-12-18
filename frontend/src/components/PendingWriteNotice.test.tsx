import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { t } from "@/i18n";
import { formatPrice } from "@/lib/format";
import { makePendingWrite } from "@/test/fixtures";
import { PendingWriteNotice } from "./PendingWriteNotice";

describe("PendingWriteNotice (Т37)", () => {
  it("null — ничего", () => {
    const { container } = render(<PendingWriteNotice pending={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("квитанция: цена, статус, hold_until, без предупреждения", () => {
    const { container } = render(<PendingWriteNotice pending={makePendingWrite()} />);
    const text = container.textContent ?? "";
    expect(text).toContain(formatPrice(1199));
    expect(text).toContain(t.pendingStatus.receipt);
    expect(text).toContain(t.ui.pendingHoldUntil);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("М1: квитанция и пауза сказаны понятно — без «квитанции», срок как крайний", () => {
    const { container } = render(<PendingWriteNotice pending={makePendingWrite()} />);
    const text = container.textContent ?? "";
    expect(text).toContain("Kaspi принял цену, ждём, когда применит");
    expect(text).toContain("новую цену бот отправит, когда Kaspi применит эту, но не позже");
    expect(text).not.toContain("квитанц");
    expect(text).not.toContain("не отправит до");
  });

  it("М1: неизвестный исход — бот проверяет, применилась ли цена", () => {
    const { container } = render(
      <PendingWriteNotice pending={makePendingWrite({ status: "unknown" })} />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("Kaspi не ответил, проверяем, применилась ли цена");
    expect(text).not.toContain("результат неизвестен");
  });

  it("outside_bounds — предупреждение role=alert «вне новых границ»", () => {
    render(<PendingWriteNotice pending={makePendingWrite({ outside_bounds: true })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("вне новых границ");
    expect(screen.getByRole("alert")).toHaveTextContent(t.ui.pendingOutsideBounds);
  });

  it("Т74: предупреждение не обещает вернуть цену в границы, а говорит, что делать", () => {
    render(<PendingWriteNotice pending={makePendingWrite({ outside_bounds: true })} />);
    const alert = screen.getByRole("alert");
    expect(alert).not.toHaveTextContent("вернёт");
    expect(alert).toHaveTextContent("Бот такую цену не меняет");
    expect(alert).toHaveTextContent("кабинете Kaspi");
    expect(alert).toHaveTextContent("измените границы цены");
  });

  it("разные цены по городам — показаны обе", () => {
    const { container } = render(
      <PendingWriteNotice pending={makePendingWrite({ prices: { a: 1199, b: 1250 } })} />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain(formatPrice(1199));
    expect(text).toContain(formatPrice(1250));
    expect(text).toContain("a");
    expect(text).toContain("b");
  });
});

describe("PendingWriteNotice: плашка статуса (Т12)", () => {
  it.each([
    ["sending", "write-pending"],
    ["receipt", "write-pending"],
    ["unknown", "write-pending"],
    ["confirmed", "write-applied"],
    ["expired", "write-unconfirmed"],
  ] as const)("статус %s → %s", (status, badge) => {
    const { container } = render(<PendingWriteNotice pending={makePendingWrite({ status })} />);
    const el = container.querySelector(".status-badge")!;
    expect(el).toHaveAttribute("data-status", badge);
    expect(el).toHaveTextContent(t.pendingStatus[status]);
    expect(container.textContent).toContain(`${t.ui.pendingStatus}:`);
    expect(container.textContent).toContain(t.ui.pendingSentAt);
  });
});
