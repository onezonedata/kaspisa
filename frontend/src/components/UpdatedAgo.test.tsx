import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { t } from "@/i18n";
import { UpdatedAgo } from "./UpdatedAgo";

const T0 = 1_800_000_000_000;
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(T0);
});
afterEach(() => vi.useRealTimers());

describe("UpdatedAgo (Т30)", () => {
  it("at = сейчас → «только что»; через 10 с → «обновлено 10 с назад»", () => {
    const { container } = render(<UpdatedAgo at={T0} />);
    const el = container.querySelector(".updated-ago")!;
    expect(el).toHaveTextContent(t.ui.updatedJustNow);
    act(() => void vi.advanceTimersByTime(10_000));
    expect(el).toHaveTextContent("обновлено 10 с назад");
  });

  it("at = null → пустой элемент .updated-ago", () => {
    const { container } = render(<UpdatedAgo at={null} />);
    const el = container.querySelector(".updated-ago");
    expect(el).not.toBeNull();
    expect(el).toHaveTextContent("");
  });

  it("без aria-live", () => {
    const { container } = render(<UpdatedAgo at={T0} />);
    expect(container.querySelector(".updated-ago")).not.toHaveAttribute("aria-live");
  });

  it("два экземпляра — один setInterval", () => {
    const spy = vi.spyOn(globalThis, "setInterval");
    render(
      <>
        <UpdatedAgo at={T0} />
        <UpdatedAgo at={T0} />
      </>,
    );
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("без подписчиков интервал останавливается", () => {
    const { unmount } = render(<UpdatedAgo at={T0} />);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
