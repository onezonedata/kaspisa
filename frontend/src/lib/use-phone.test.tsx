import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PHONE_QUERY, useIsPhone } from "./use-phone";

function Probe() {
  return <p>{useIsPhone() ? "телефон" : "компьютер"}</p>;
}

afterEach(() => vi.unstubAllGlobals());

describe("Т30. useIsPhone", () => {
  it("без matchMedia — false", () => {
    render(<Probe />);
    expect(screen.getByText("компьютер")).toBeInTheDocument();
  });

  it("matches: true — true; change переключает; запрос — PHONE_QUERY", () => {
    const listeners = new Set<() => void>();
    let matches = true;
    const asked: string[] = [];
    vi.stubGlobal("matchMedia", (query: string) => {
      asked.push(query);
      return {
        get matches() {
          return matches;
        },
        media: query,
        addEventListener: (_: string, l: () => void) => listeners.add(l),
        removeEventListener: (_: string, l: () => void) => listeners.delete(l),
      };
    });
    render(<Probe />);
    expect(screen.getByText("телефон")).toBeInTheDocument();
    expect(new Set(asked)).toEqual(new Set([PHONE_QUERY]));
    expect(PHONE_QUERY).toBe("(max-width: 767px)");

    matches = false;
    act(() => listeners.forEach((l) => l()));
    expect(screen.getByText("компьютер")).toBeInTheDocument();
  });
});
