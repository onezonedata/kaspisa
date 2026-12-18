// Т26, Т27, Т46: карточка товара — две колонки от 1200 px, журнал по 10 записей. Заглушка API.
// Размеры окна задаёт сам тест: файл идёт в проекте desktop, мобильный проект его не берёт.
import { expect, test, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { makePriceChange, makeProduct, makeShop } from "../src/test/fixtures";
import { FakeApi } from "./fake-api";

const SIZES = [
  { name: "компьютер", width: 1280, height: 800 },
  { name: "телефон", width: 375, height: 740 },
];

async function open(page: Page, baseURL: string, size: { width: number; height: number }, records: number) {
  await page.setViewportSize(size);
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  fake.products = [
    makeProduct({ id: 1, shop_id: shop.id, sku: "SKU-1", title: "Товар 1", tracked: true, min_price: 1000, max_price: 2000 }),
  ];
  fake.priceChanges = Array.from({ length: records }, (_, i) =>
    makePriceChange({ id: i + 1, product_id: 1, sku: "SKU-1", title: "Товар 1" }),
  );
  await fake.install(page, new URL(baseURL).origin);
  await page.goto(`/shops/${shop.id}/products/1`);
  await expect(page.locator("dl.key-figures")).toBeVisible();
}

for (const size of SIZES) {
  test(`колонки: ${size.name}`, async ({ page, baseURL }) => {
    await open(page, baseURL!, size, 3);
    const journal = page.locator(".product-journal");
    await expect(journal).toBeVisible();
    const journalBox = (await journal.boundingBox())!;
    if (size.width >= 1200) {
      const figures = (await page.locator("dl.key-figures").boundingBox())!;
      const main = (await page.locator(".product-main").boundingBox())!;
      expect(journalBox.x).toBeGreaterThan(figures.x + figures.width);
      expect(Math.abs(journalBox.y - main.y)).toBeLessThanOrEqual(1);
    } else {
      const form = (await page.locator(".product-main form").last().boundingBox())!;
      const main = (await page.locator(".product-main").boundingBox())!;
      expect(journalBox.y).toBeGreaterThanOrEqual(form.y + form.height);
      expect(Math.abs(journalBox.x - main.x)).toBeLessThanOrEqual(1);
    }
  });
}

test("журнал: 25 записей — 10 строк, «Показать ещё» — 20", async ({ page, baseURL }) => {
  await open(page, baseURL!, SIZES[0], 25);
  const rows = page.locator(".product-journal tbody tr");
  await expect(rows).toHaveCount(10);
  await page.getByRole("button", { name: t.ui.showMore }).click();
  await expect(rows).toHaveCount(20);
  await expect(page.getByRole("button", { name: t.ui.showMore })).toBeVisible();
});

for (const size of SIZES) {
  for (const [records, rows, button] of [
    [0, 0, false],
    [1, 1, false],
    [10, 10, false],
    [11, 10, true],
    [200, 10, true],
  ] as const) {
    test(`Т46 журнал, ${records} записей: ${size.name}`, async ({ page, baseURL }) => {
      await open(page, baseURL!, size, records);
      await expect(page.locator(".product-journal tbody tr")).toHaveCount(rows);
      await expect(page.getByRole("button", { name: t.ui.showMore })).toHaveCount(button ? 1 : 0);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow).toBeLessThanOrEqual(0);
    });
  }
}
