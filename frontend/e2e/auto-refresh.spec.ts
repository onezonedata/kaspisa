// Т39, Т40: автообновление при открытой записи цены (ADR 0061, Н9). Время страницы — page.clock.
import { expect, test, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { makePriceChange, makeProduct, makeShop } from "../src/test/fixtures";
import { FakeApi } from "./fake-api";

/** Страница не двигается при перечитывании: сумма layout-shift без ввода пользователя. */
const AUTO_REFRESH_SHIFT_MAX = 0.001;

const SIZES = [
  { name: "1280", width: 1280, height: 800 },
  { name: "375", width: 375, height: 740 },
];

type Shift = { value: number };
declare global {
  interface Window {
    __refreshShifts: Shift[];
  }
}

async function observeShifts(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __refreshShifts: { value: number }[] };
    w.__refreshShifts = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as unknown as { value: number; hadRecentInput: boolean }[]) {
        if (!entry.hadRecentInput) w.__refreshShifts.push({ value: entry.value });
      }
    }).observe({ type: "layout-shift", buffered: true });
  });
}

function seed(fake: FakeApi) {
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  return shop;
}

/** Считает чтения `GET …/products…`: путь без query различает товар и список. */
function countGets(page: Page, match: (url: URL) => boolean) {
  const log: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET") return;
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && match(url)) log.push(url.pathname + url.search);
  });
  return log;
}

for (const size of SIZES) {
  test(`Т39 карточка с открытой записью: перечитывается без сдвигов, ввод и прокрутка целы, ${size.name}`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    const fake = new FakeApi();
    const shop = seed(fake);
    fake.products = [
      makeProduct({ id: 4, shop_id: shop.id, sku: "SKU-4", title: "Товар 4", tracked: true, min_price: 1000, max_price: 2000 }),
    ];
    fake.priceChanges = Array.from({ length: 25 }, (_, i) =>
      makePriceChange({ id: i + 1, product_id: 4, sku: "SKU-4", title: "Товар 4" }),
    );
    fake.openPendingWrite(4);
    await fake.install(page, new URL(baseURL!).origin);
    await page.clock.install();
    await observeShifts(page);
    const gets = countGets(page, (url) => url.pathname.endsWith("/products/4"));

    await page.goto(`/shops/${shop.id}/products/4`);
    const min = page.getByLabel(t.ui.minPriceLabel);
    await expect(min).toBeVisible();
    expect(gets).toHaveLength(1);
    await min.fill("1500");
    await page.locator(".product-journal").scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, 40));
    const scrollBefore = await page.evaluate(() => window.scrollY);
    await page.evaluate(() => {
      (window as unknown as { __refreshShifts: Shift[] }).__refreshShifts.length = 0;
    });

    await page.clock.fastForward(31_000);
    await expect.poll(() => gets.length).toBe(2);
    // Дать ответу отрисоваться: «только что» после перечитывания.
    await expect(page.locator(".updated-ago").first()).toHaveText(t.ui.updatedJustNow);
    await expect(min).toHaveValue("1500");
    expect(await page.evaluate(() => window.scrollY)).toBe(scrollBefore);

    await page.clock.fastForward(10_000);
    await expect(page.locator(".updated-ago").first()).toHaveText("обновлено 10 с назад");

    const shifts = await page.evaluate(() => (window as unknown as { __refreshShifts: Shift[] }).__refreshShifts);
    const total = shifts.reduce((sum, s) => sum + s.value, 0);
    expect(total).toBeLessThanOrEqual(AUTO_REFRESH_SHIFT_MAX);
  });

  test(`Т39 без открытой записи карточка не перечитывается, ${size.name}`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    const fake = new FakeApi();
    const shop = seed(fake);
    fake.products = [makeProduct({ id: 4, shop_id: shop.id, sku: "SKU-4", title: "Товар 4", tracked: true })];
    await fake.install(page, new URL(baseURL!).origin);
    await page.clock.install();
    const gets = countGets(page, (url) => url.pathname.endsWith("/products/4"));
    await page.goto(`/shops/${shop.id}/products/4`);
    await expect(page.getByLabel(t.ui.minPriceLabel)).toBeVisible();
    await page.clock.fastForward(120_000);
    await page.waitForTimeout(300);
    expect(gets).toHaveLength(1);
  });

  test(`Т40 товары: строка «отправлена» — повторное чтение через 31 с с теми же параметрами, ${size.name}`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    const fake = new FakeApi();
    const shop = seed(fake);
    fake.products = [
      makeProduct({ id: 1, shop_id: shop.id, sku: "SKU-1", title: "Товар 1", tracked: true, decision_write: "sent" }),
    ];
    await fake.install(page, new URL(baseURL!).origin);
    await page.clock.install();
    await observeShifts(page);
    const gets = countGets(page, (url) => url.pathname.endsWith("/products"));
    await page.goto(`/shops/${shop.id}/products`);
    await expect(page.getByText("Товар 1").first()).toBeVisible();
    expect(gets).toHaveLength(1);
    await page.evaluate(() => {
      (window as unknown as { __refreshShifts: Shift[] }).__refreshShifts.length = 0;
    });
    await page.clock.fastForward(31_000);
    await expect.poll(() => gets.length).toBe(2);
    expect(gets[1]).toBe(gets[0]);
    await expect(page.getByText("Товар 1").first()).toBeVisible();
    const shifts = await page.evaluate(() => (window as unknown as { __refreshShifts: Shift[] }).__refreshShifts);
    expect(shifts.reduce((sum, s) => sum + s.value, 0)).toBeLessThanOrEqual(AUTO_REFRESH_SHIFT_MAX);
  });

  test(`Т40 товары без «отправлена»: за 120 с повторных чтений нет, ${size.name}`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    const fake = new FakeApi();
    const shop = seed(fake);
    fake.products = [
      makeProduct({ id: 1, shop_id: shop.id, sku: "SKU-1", title: "Товар 1", tracked: true, decision_write: "confirmed" }),
    ];
    await fake.install(page, new URL(baseURL!).origin);
    await page.clock.install();
    const gets = countGets(page, (url) => url.pathname.endsWith("/products"));
    await page.goto(`/shops/${shop.id}/products`);
    await expect(page.getByText("Товар 1").first()).toBeVisible();
    await page.clock.fastForward(120_000);
    await page.waitForTimeout(300);
    expect(gets).toHaveLength(1);
  });
}
