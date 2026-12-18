// Т44, Т45: break-ui этапа 38 — худшие реалистичные данные на карточке товара и в крошках.
// Данные приходят через заглушку API; размеры окна задаёт сам тест.
import { expect, test, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { makePriceChange, makeProduct, makeShop } from "../src/test/fixtures";
import { FakeApi } from "./fake-api";

const WIDTHS = [320, 375, 1280];

/** Название длиной 200 знаков: слова с пробелами, как у настоящих карточек Kaspi. */
const LONG_TITLE = (
  "Беспроводные игровые наушники с активным шумоподавлением и микрофоном, складные, с мягкими амбушюрами, " +
  "зарядный кейс, Bluetooth 5.3, чёрный матовый, комплект из двух штук, гарантия 12 месяцев, официальный"
).slice(0, 200);
/** Артикул без пробелов: перенос по словам невозможен. */
const LONG_SKU = "ARTIKUL-".repeat(25);

async function open(
  page: Page,
  baseURL: string,
  width: number,
  product: Parameters<typeof makeProduct>[0],
  dark = false,
) {
  await page.setViewportSize({ width, height: width >= 1200 ? 800 : 740 });
  if (dark) await page.emulateMedia({ colorScheme: "dark" });
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  fake.products = [makeProduct({ id: 1, shop_id: shop.id, tracked: true, min_price: 1000, max_price: 2000, ...product })];
  await fake.install(page, new URL(baseURL).origin);
  await page.goto(`/shops/${shop.id}/products/1`);
  await expect(page.locator("dl.key-figures")).toBeVisible();
}

const sideOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

for (const width of WIDTHS) {
  test(`Т44 название 200 знаков в крошках и заголовке: ${width}`, async ({ page, baseURL }) => {
    await open(page, baseURL!, width, { title: LONG_TITLE });
    expect(LONG_TITLE).toHaveLength(200);
    const crumbs = page.locator("nav.crumbs");
    const expected = await page.evaluate(() => {
      const probe = document.createElement("div");
      probe.style.blockSize = "var(--crumbs-h)";
      document.body.append(probe);
      const h = probe.getBoundingClientRect().height;
      probe.remove();
      return h;
    });
    expect((await crumbs.boundingBox())!.height).toBe(expected);
    const last = crumbs.locator("li[aria-current='page'] span");
    await expect(last).toHaveAttribute("title", LONG_TITLE);
    expect(await last.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeGreaterThan(0);
    expect(await sideOverflow(page)).toBeLessThanOrEqual(0);
    // Заголовок страницы переносится, а не уходит за край.
    const h1 = (await page.getByRole("heading", { level: 1 }).boundingBox())!;
    expect(h1.x + h1.width).toBeLessThanOrEqual(width);
  });
}

test("Т44 название без пробелов (артикул 200 знаков) не растягивает страницу на 320", async ({ page, baseURL }) => {
  await open(page, baseURL!, 320, { title: LONG_SKU, sku: LONG_SKU, master_sku: LONG_SKU });
  expect(await sideOverflow(page)).toBeLessThanOrEqual(0);
});

test("Т45 цены 100 000 000 ₸ в ключевых числах на 320: без прокрутки вбок, числа целы", async ({ page, baseURL }) => {
  await open(page, baseURL!, 320, {
    current_price: 100_000_000,
    first_place_price: 100_000_000,
    position: 1,
    min_price: 100_000_000,
    max_price: 100_000_000,
    competitors_count: 20,
    last_checked_at: "2026-11-15T10:00:00Z",
  });
  expect(await sideOverflow(page)).toBeLessThanOrEqual(0);
  const dds = page.locator("dl.key-figures dd");
  await expect(dds).toHaveCount(3);
  for (let i = 0; i < 3; i++) {
    expect(await dds.nth(i).evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  }
  await expect(page.locator('dd[data-field="current_price"]')).toContainText("100");
});

test("журнал карточки: цены 100 000 000 ₸ и длинный конкурент на 320 не ломают страницу", async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  fake.products = [makeProduct({ id: 1, shop_id: shop.id, tracked: true, min_price: 1, max_price: 100_000_000 })];
  fake.priceChanges = Array.from({ length: 11 }, (_, i) =>
    makePriceChange({
      id: i + 1,
      product_id: 1,
      old_price: 100_000_000,
      new_price: 99_999_999,
      competitor_price: 99_999_998,
      competitor_name: "ТОО «Торговый дом Казахстанские инновационные технологии и сервис»",
    }),
  );
  await fake.install(page, new URL(baseURL!).origin);
  await page.goto(`/shops/${shop.id}/products/1`);
  await expect(page.locator(".product-journal tbody tr")).toHaveCount(10);
  expect(await sideOverflow(page)).toBeLessThanOrEqual(0);
});

test("тёмная тема: фокус сегмента режима бота виден", async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await page.emulateMedia({ colorScheme: "dark" });
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  await fake.install(page, new URL(baseURL!).origin);
  await page.goto(`/shops/${shop.id}`);
  const group = page.getByRole("radiogroup", { name: t.ui.botModeLabel });
  await page.keyboard.press("Tab");
  await group.getByRole("radio").first().focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  const focused = group.locator(".segment:has(input:focus-visible)");
  await expect(focused).toHaveCount(1);
  expect(await focused.evaluate((el) => getComputedStyle(el).outlineStyle)).toBe("solid");
  expect(await focused.evaluate((el) => parseFloat(getComputedStyle(el).outlineWidth))).toBeGreaterThanOrEqual(2);
});
