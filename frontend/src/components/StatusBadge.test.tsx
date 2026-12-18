import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BADGE_LOOK, type BadgeStatus } from "@/lib/status-badge";
import { StatusBadge } from "./StatusBadge";

describe("Т6. StatusBadge", () => {
  it.each(Object.keys(BADGE_LOOK) as BadgeStatus[])("%s: фигура, текст, атрибуты", (status) => {
    const { container } = render(<StatusBadge status={status}>Текст</StatusBadge>);
    const badge = screen.getByText("Текст");
    expect(badge).toHaveClass("status-badge");
    expect(badge).toHaveAttribute("data-status", status);
    expect(badge).toHaveAttribute("data-badge-tone", BADGE_LOOK[status].tone);
    const glyph = container.querySelector(".status-glyph")!;
    expect(glyph).toHaveAttribute("data-shape", BADGE_LOOK[status].shape);
    expect(glyph).toHaveAttribute("aria-hidden", "true");
    if (status.startsWith("check-")) {
      expect(badge).toHaveAttribute("data-tone", status.slice("check-".length));
    } else {
      expect(badge).not.toHaveAttribute("data-tone");
    }
  });
});
