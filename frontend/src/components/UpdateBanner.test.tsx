import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { VersionOut } from "@/api/types";
import { t } from "@/i18n";
import { UpdateBanner } from "./UpdateBanner";

const available: VersionOut = {
  update_available: true,
  latest: "0.2.0",
  current: "0.1.0",
  release_url: "https://github.com/o/r/releases/tag/v0.2.0",
  install_method: "script",
};

const RELEASE = "https://github.com/onezonedata/kaspisa/releases/latest/download/compose.yml";

describe("UpdateBanner (Т11–Т14)", () => {
  it("Т11: показывает версии и безопасную ссылку на релиз", () => {
    render(<UpdateBanner data={available} />);
    const link = screen.getByRole("link", { name: t.ui.updateHow });
    expect(link).toHaveAttribute("href", available.release_url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");
    expect(screen.getByRole("status")).toHaveTextContent("0.2.0");
    expect(screen.getByRole("status")).toHaveTextContent("0.1.0");
  });

  it("Т42: compose — две строки команды обновления (curl.exe и curl), без update.sh", () => {
    const { container } = render(<UpdateBanner data={{ ...available, install_method: "compose" }} />);
    const stop = "docker compose stop api worker";
    expect(screen.getByText(`${stop}; curl.exe -fLO ${RELEASE}; docker compose up -d`)).toBeInTheDocument();
    expect(screen.getByText(`${stop}; curl -fLO ${RELEASE}; docker compose up -d`)).toBeInTheDocument();
    expect(container.textContent).not.toContain("update.sh");
  });

  it("Т42: script — как раньше, без compose.yml", () => {
    const { container } = render(<UpdateBanner data={available} />);
    expect(container.textContent).not.toContain("compose.yml");
    expect(container.textContent).not.toContain("curl");
  });

  it.each([
    ["обновления нет", { ...available, update_available: false }],
    ["latest пуст", { ...available, latest: null }],
    ["данных нет (ошибка запроса)", null],
    ["данные ещё грузятся", undefined],
  ])("Т12, Т13: %s — ничего не рисует, ошибки нет", (_name, data) => {
    const { container } = render(<UpdateBanner data={data} />);
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("Т14: чужой адрес не становится ссылкой, текст остаётся", () => {
    render(<UpdateBanner data={{ ...available, release_url: "javascript:alert(1)" }} />);
    expect(screen.getByRole("status")).toHaveTextContent("0.2.0");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});
