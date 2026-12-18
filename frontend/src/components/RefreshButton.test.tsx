import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { t } from "@/i18n";
import { RefreshButton } from "./RefreshButton";

describe("RefreshButton (Т38)", () => {
  it("вызывает onRefresh", () => {
    const onRefresh = vi.fn();
    render(<RefreshButton onRefresh={onRefresh} busy={false} loadedAt={null} />);
    fireEvent.click(screen.getByRole("button", { name: t.ui.refresh }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it("во время обновления: без disabled, aria-disabled, щелчок игнорируется, имя «Обновляем…»", () => {
    const onRefresh = vi.fn();
    render(<RefreshButton onRefresh={onRefresh} busy loadedAt={null} />);
    const button = screen.getByRole("button", { name: t.ui.refreshing });
    expect(button).not.toHaveAttribute("disabled");
    expect(button).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(button);
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it("вне загрузки: имя «Обновить», вторая подпись скрыта от чтения, рядом «обновлено…»", () => {
    const { container } = render(<RefreshButton onRefresh={vi.fn()} busy={false} loadedAt={Date.now()} />);
    const button = screen.getByRole("button", { name: t.ui.refresh });
    expect(button).not.toHaveAttribute("aria-disabled", "true");
    const hidden = container.querySelectorAll("button [aria-hidden='true']");
    expect(hidden).toHaveLength(1);
    expect(hidden[0]).toHaveTextContent(t.ui.refreshing);
    expect(container.querySelector(".updated-ago")).toHaveTextContent(t.ui.updatedJustNow);
  });
});
