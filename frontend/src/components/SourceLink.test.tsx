import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { APP_VERSION, SOURCE_HREF, SOURCE_REPO_URL } from "@/lib/source";
import { SourceLink } from "./SourceLink";

describe("SourceLink (Т12)", () => {
  it("ссылка на метку выпуска, открывается безопасно", () => {
    render(<SourceLink />);
    const link = screen.getByRole("link", { name: "Исходный код" });
    expect(link).toHaveAttribute("href", `${SOURCE_REPO_URL}/tree/v${APP_VERSION}`);
    expect(link).toHaveAttribute("href", "https://github.com/onezonedata/kaspisa/tree/v0.11.3");
    expect(SOURCE_HREF).toBe(link.getAttribute("href"));
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");
  });

  it("рядом со ссылкой версия; элемента footer нет (Н24)", () => {
    const { container } = render(<SourceLink />);
    expect(container.textContent).toContain("0.11.3");
    expect(container.querySelector("footer")).toBeNull();
  });

  it("в боковом меню у ссылки значок, имя ссылки прежнее", () => {
    const { container } = render(<SourceLink inSidebar />);
    expect(screen.getByRole("link", { name: "Исходный код" }).querySelector("svg")).not.toBeNull();
    expect(container.querySelector(".side-source")).not.toBeNull();
  });
});
