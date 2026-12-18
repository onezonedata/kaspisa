import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { t } from "@/i18n";
import { Breadcrumbs } from "./Breadcrumbs";

describe("Breadcrumbs (Т16)", () => {
  const items = [
    { label: "Магазин 123", href: "/shops/S" },
    { label: "Товары", href: "/shops/S/products" },
    { label: "Очень длинное название товара" },
  ];

  it("nav с именем «Путь к странице» и списком внутри", () => {
    render(<Breadcrumbs items={items} />);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    expect(within(nav).getByRole("list")).toBeInTheDocument();
    expect(within(nav).getAllByRole("listitem")).toHaveLength(3);
  });

  it("все элементы, кроме последнего, — ссылки; последний — текущая страница без ссылки", () => {
    render(<Breadcrumbs items={items} />);
    const links = screen.getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/shops/S", "/shops/S/products"]);
    const last = screen.getAllByRole("listitem")[2];
    expect(last).toHaveAttribute("aria-current", "page");
    expect(within(last).queryByRole("link")).toBeNull();
    expect(screen.getAllByRole("listitem")[0]).not.toHaveAttribute("aria-current");
  });

  it("у каждого элемента title равен полному тексту", () => {
    render(<Breadcrumbs items={items} />);
    for (const item of items) {
      expect(screen.getByTitle(item.label)).toHaveTextContent(item.label);
    }
  });
});
