import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fill, t } from "@/i18n";
import { makePriceChange, makeShop } from "@/test/fixtures";
import { jsonResponse, stubFetch } from "@/test/http";
import { JournalPage } from "./JournalPage";

const SHOP = "11111111-1111-4111-8111-111111111111";
vi.mock("next/navigation", () => ({ useParams: () => ({ shopId: SHOP }) }));

beforeEach(() => {
  stubFetch().mockImplementation((url: unknown) =>
    Promise.resolve(
      String(url) === `/api/shops/${SHOP}`
        ? jsonResponse(200, makeShop({ id: SHOP, merchant_uid: "30000001" }))
        : jsonResponse(200, { items: [makePriceChange()] }),
    ),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("JournalPage", () => {
  it("заголовок и журнал магазина без product_id", async () => {
    render(<JournalPage />);
    expect(screen.getByRole("heading", { name: t.ui.journalTitle })).toBeInTheDocument();
    expect(await screen.findByText(t.reason.undercut_first)).toBeInTheDocument();
    const urls = vi.mocked(fetch).mock.calls.map((c) => String(c[0]));
    expect(urls).toContain(`/api/shops/${SHOP}/price-changes?limit=50&offset=0`);
  });

  it("крошки: «Магазин» → «Журнал цен»; ссылки «К странице магазина» нет (Т17, Т18)", async () => {
    render(<JournalPage />);
    const nav = screen.getByRole("navigation", { name: t.ui.crumbsLabel });
    expect(within(nav).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      t.ui.shopTitle,
      t.ui.navPriceJournal,
    ]);
    const uid = fill(t.ui.crumbShop, { uid: "30000001" });
    expect(await within(nav).findByRole("link", { name: uid })).toHaveAttribute("href", `/shops/${SHOP}`);
    expect(within(nav).getAllByRole("listitem")[1]).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("link", { name: t.ui.toShop })).toBeNull();
  });
});
