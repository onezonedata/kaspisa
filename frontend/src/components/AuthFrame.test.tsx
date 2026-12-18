import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { t } from "@/i18n";
import { AuthFrame } from "./AuthFrame";

describe("AuthFrame (Т20)", () => {
  it("карточка main.auth: название, содержимое и подвал «Исходный код» внутри неё", () => {
    const { container } = render(
      <AuthFrame>
        <h1>Вход</h1>
      </AuthFrame>,
    );
    const card = container.querySelector("main.auth") as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.parentElement).toHaveClass("auth-page");
    expect(within(card).getByText(t.ui.appName)).toBeInTheDocument();
    expect(within(card).getByRole("heading", { name: "Вход" })).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: t.ui.sourceCode })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: t.ui.sourceCode })).toHaveLength(1);
  });
});
