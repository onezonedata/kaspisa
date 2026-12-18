// Сквозные тесты предложений по интерфейсу П1–П6 (ADR 0052) на заглушке API.
import { expect, test, type Page } from "@playwright/test";

import { fill, t } from "../src/i18n";
import { CITY_OTHER } from "../src/lib/cities";
import { COLUMNS_KEY, DEFAULT_PREFS, moveColumn, toggleColumn } from "../src/lib/columns";
import { FakeApi } from "./fake-api";
import { seedCabinet } from "./seed";

async function cabinet(page: Page, baseURL: string | undefined) {
  const fake = new FakeApi();
  await fake.install(page, new URL(baseURL!).origin);
  const shopId = seedCabinet(fake);
  return { fake, shopId };
}

const stored = (page: Page) => page.evaluate((key) => localStorage.getItem(key), COLUMNS_KEY);
const headers = (page: Page) => page.locator("thead th");

test("Т40: город сверки — список и «Другой код» переживают перезагрузку", async ({ page, baseURL }) => {
  const { fake, shopId } = await cabinet(page, baseURL);
  await page.goto(`/shops/${shopId}`);
  const select = page.getByLabel(t.ui.cityLabel);
  const save = page.locator("form", { has: select }).getByRole("button", { name: t.ui.save, exact: true });

  await expect(select).toHaveValue("710000000");
  await select.selectOption({ label: "Алматы — 750000000" });
  await save.click();
  await expect(page.getByText(t.ui.saved)).toBeVisible();
  expect(fake.shops[0].city_id).toBe("750000000");
  await page.reload();
  await expect(page.getByLabel(t.ui.cityLabel)).toHaveValue("750000000");

  await page.getByLabel(t.ui.cityLabel).selectOption(CITY_OTHER);
  await page.getByLabel(t.ui.cityCodeLabel).fill("591010001");
  await save.click();
  await expect(page.getByText(t.ui.saved)).toBeVisible();
  expect(fake.shops[0].city_id).toBe("591010001");
  await page.reload();
  const reloaded = page.getByLabel(t.ui.cityLabel);
  await expect(reloaded).toHaveValue("591010001");
  await expect(reloaded.locator("option:checked")).toHaveText("591010001");
  expect(fake.unhandled).toBe(0);
});

test("Т41: список и карточка — ссылка на Kaspi, «Проблемы», столбец «Товар»", async ({ page, baseURL }) => {
  const { fake, shopId } = await cabinet(page, baseURL);
  await page.goto(`/shops/${shopId}/products`);
  const href = "https://kaspi.kz/shop/p/-DEMO-001/?c=710000000";

  const link = page.getByRole("link", { name: fill(t.ui.kaspiLinkRow, { sku: "DEMO-001" }) });
  await expect(link).toHaveAttribute("href", href);
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");

  await expect(page.getByRole("columnheader", { name: t.ui.colRefusal, exact: true })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "Отказ", exact: true })).toHaveCount(0);
  await expect(page.getByRole("columnheader", { name: "Артикул", exact: true })).toHaveCount(0);
  await expect(page.getByText(t.ui.filterHasRefusal)).toBeVisible();

  const row = page.locator("tr", { hasText: "DEMO-001" });
  const cell = row.locator("td.product-cell");
  await expect(cell).toContainText("Кабель USB-C, 1 м");
  await expect(cell.locator(".sku")).toHaveText("DEMO-001");

  await cell.getByRole("link", { name: "Кабель USB-C, 1 м" }).click();
  await expect(page).toHaveURL(/\/products\/1$/);
  const card = page.getByRole("link", { name: t.ui.kaspiLink });
  await expect(card).toHaveAttribute("href", href);
  expect(fake.unhandled).toBe(0);
});

test("Т43: глаз переключает отслеживание и сохраняется после перезагрузки", async ({ page, baseURL }) => {
  const { fake, shopId } = await cabinet(page, baseURL);
  await page.goto(`/shops/${shopId}/products?tracked=all`);
  const eye = () => page.getByRole("switch", { name: fill(t.ui.trackToggle, { sku: "DEMO-001" }) });

  await expect(eye()).toHaveAttribute("aria-checked", "true");
  await eye().click();
  await expect(eye()).toHaveAttribute("aria-checked", "false");
  expect(fake.products.find((p) => p.sku === "DEMO-001")?.tracked).toBe(false);
  await page.reload();
  await expect(eye()).toHaveAttribute("aria-checked", "false");
  expect(fake.csrfMissing).toBe(0);
});

test("Т45: меню «Столбцы» — порядок, скрытие, сброс", async ({ page, baseURL }) => {
  const { shopId } = await cabinet(page, baseURL);
  await page.goto(`/shops/${shopId}/products`);
  const menu = page.locator(".columns-menu");
  const open = async () => {
    await menu.locator("summary").click();
    await expect(menu).toHaveJSProperty("open", true);
  };

  await expect(headers(page).nth(2)).toHaveText(t.ui.colTrack);
  await open();
  await menu.getByRole("button", { name: fill(t.ui.columnUp, { name: t.ui.colMin }) }).click();
  await menu.getByRole("checkbox", { name: t.ui.colStep }).uncheck();
  await expect(headers(page).nth(2)).toHaveText(t.ui.colMin);
  await expect(headers(page).nth(3)).toHaveText(t.ui.colTrack);
  await expect(headers(page).filter({ hasText: t.ui.colStep })).toHaveCount(0);

  const expected = toggleColumn(moveColumn(DEFAULT_PREFS, "min", -1), "step");
  expect(JSON.parse((await stored(page))!)).toEqual(expected);
  await page.reload();
  await expect(headers(page).nth(2)).toHaveText(t.ui.colMin);
  await expect(headers(page).filter({ hasText: t.ui.colStep })).toHaveCount(0);
  expect(JSON.parse((await stored(page))!)).toEqual(expected);

  await open();
  await menu.getByRole("button", { name: t.ui.columnsReset }).click();
  await expect(headers(page).nth(2)).toHaveText(t.ui.colTrack);
  await expect(headers(page).filter({ hasText: t.ui.colStep })).toHaveCount(1);
  await page.reload();
  await expect(headers(page).nth(2)).toHaveText(t.ui.colTrack);
  expect(await stored(page)).toBeNull();
});

test("Т45: устаревшее хранилище — выбор и «Товар» первые, ошибок нет", async ({ page, baseURL }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(
    ([key]) => {
      localStorage.setItem(key, JSON.stringify({ order: ["sku", "price"], hidden: ["select", "sku"] }));
    },
    [COLUMNS_KEY],
  );
  const { shopId } = await cabinet(page, baseURL);
  await page.goto(`/shops/${shopId}/products`);
  await expect(headers(page).nth(0)).toHaveText(t.ui.colSelect);
  await expect(headers(page).nth(1)).toHaveText(t.ui.colProduct);
  await expect(headers(page).nth(2)).toHaveText(t.ui.colPrice);
  expect(errors).toEqual([]);
});
