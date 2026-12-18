// Экраны на новой основе: таблица товаров, подсказка, касание. Заглушка API — как в других спецификациях.
import { expect, test, type Page } from "@playwright/test";

import { fill, t } from "../src/i18n";
import { formatPrice } from "../src/lib/format";
import { FakeApi } from "./fake-api";
import { seedCabinet } from "./seed";

async function startFake(page: Page, baseURL: string | undefined): Promise<FakeApi> {
  const fake = new FakeApi();
  await fake.install(page, new URL(baseURL!).origin);
  return fake;
}

test.describe("Т3. Название товара не длиннее двух строк", () => {
  for (const [name, title] of [
    ["с пробелами", "Смартфон ".repeat(24).slice(0, 200)],
    ["без пробелов", "Ж".repeat(200)],
  ] as const) {
    test(`1280, название 200 знаков ${name}`, async ({ page, baseURL }) => {
      const fake = await startFake(page, baseURL);
      const shopId = seedCabinet(fake, 4);
      fake.products[0] = { ...fake.products[0], title };
      await page.goto(`/shops/${shopId}/products?tracked=all`);
      const link = page.locator(".product-cell .product-title > a:first-child").first();
      await expect(link).toBeVisible();
      await expect(link).toHaveAttribute("title", title);
      const { height, lineHeight } = await link.evaluate((el) => ({
        height: el.getBoundingClientRect().height,
        lineHeight: parseFloat(getComputedStyle(el).lineHeight),
      }));
      expect(Number.isFinite(lineHeight)).toBe(true);
      expect(height).toBeLessThanOrEqual(2 * lineHeight + 1);
    });
  }
});

test("Т6. «Проверка»: плашка и сумма в одной строке, время второй, строка выше строки без решения не больше чем на строку времени", async ({
  page,
  baseURL,
}) => {
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 12);
  // Худший случай: самый длинный короткий итог с суммой и самая длинная сумма.
  fake.products[1] = { ...fake.products[1], decision_target_price: 9999999 };
  await page.goto(`/shops/${shopId}/products?tracked=all`);
  await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
  const row = (sku: string) => page.locator(".table-scroll tbody tr", { hasText: sku });
  const cell = row("DEMO-002").locator("td.check-cell");
  await expect(cell.locator(".status-badge")).toHaveText(t.checkShort.noChange);
  await expect(cell.locator(".num")).toHaveText(formatPrice(9999999));
  const box = (locator: ReturnType<Page["locator"]>) =>
    locator.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { top: r.top, bottom: r.bottom };
    });
  const badge = await box(cell.locator(".status-badge"));
  const sum = await box(cell.locator(".num"));
  const time = await box(cell.locator("small"));
  expect(Math.abs(badge.top - sum.top)).toBeLessThanOrEqual(2);
  expect(time.top).toBeGreaterThanOrEqual(badge.bottom - 1);
  const small = await cell.locator("small").evaluate((el) => ({
    height: el.getBoundingClientRect().height,
    lineHeight: parseFloat(getComputedStyle(el).lineHeight),
  }));
  expect(Number.isFinite(small.lineHeight), "line-height у времени задан числом").toBe(true);
  // Время в одну строку.
  expect(small.height).toBeLessThanOrEqual(small.lineHeight + 1);
  const rowHeight = (sku: string) => row(sku).evaluate((el) => el.getBoundingClientRect().height);
  // Строка с решением выше строки без решения не больше чем на одну строку времени.
  expect(await rowHeight("DEMO-002")).toBeLessThanOrEqual((await rowHeight("DEMO-007")) + small.lineHeight + 1);
  // Время не переносится и не вылезает за ячейку.
  expect(
    await cell.evaluate((el) => el.scrollWidth - el.clientWidth),
    "время помещается в ячейку",
  ).toBeLessThanOrEqual(0);
});

test("Т28. по умолчанию «Отслеживаются»: только отслеживаемые", async ({ page, baseURL }) => {
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 12);
  await page.goto(`/shops/${shopId}/products`);
  await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
  await expect(page.getByLabel(t.ui.filterTracked)).toHaveValue("true");
  await expect(page.getByRole("switch", { checked: false })).toHaveCount(0);
});

test("Т28. без отслеживаемых — откат на «Все» вторым запросом", async ({ page, baseURL }) => {
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 4);
  fake.products = fake.products.map((p) => ({ ...p, tracked: false }));
  const lists: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "GET" && /\/api\/shops\/[^/]+\/products\?/.test(request.url())) lists.push(request.url());
  });
  await page.goto(`/shops/${shopId}/products`);
  await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
  await expect(page.getByLabel(t.ui.filterTracked)).toHaveValue("");
  expect(lists).toHaveLength(2);
});

test("Т45. «Все» помнится при возврате «назад» и обновлении", async ({ page, baseURL }) => {
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 12);
  await page.goto(`/shops/${shopId}/products`);
  await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
  await page.getByLabel(t.ui.filterTracked).selectOption("");
  const untracked = page.locator(".table-scroll tbody tr", { hasText: "DEMO-007" });
  await expect(untracked).toBeVisible();
  await untracked.getByRole("link", { name: "Мышь компьютерная" }).click();
  await expect(page).toHaveURL(/\/products\/7$/);
  await page.goBack();
  await expect(page.getByLabel(t.ui.filterTracked)).toHaveValue("");
  await expect(page.locator(".table-scroll tbody tr", { hasText: "DEMO-007" })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel(t.ui.filterTracked)).toHaveValue("");
  await expect(page.locator(".table-scroll tbody tr", { hasText: "DEMO-007" })).toBeVisible();
});

test("Т17. касание открывает подсказку, повторное закрывает, касание в другом месте закрывает", async ({
  browser,
  baseURL,
}) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 900, height: 1200 } });
  const page = await context.newPage();
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 12);
  await page.goto(`/shops/${shopId}/products?tracked=all`);
  await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
  const trigger = page.locator(".check-cell .tip-trigger").first();
  const bubble = trigger.locator("xpath=following-sibling::*[@role='tooltip']");
  await trigger.tap();
  await expect(bubble).toBeVisible();
  await trigger.tap();
  await expect(bubble).toBeHidden();
  await trigger.tap();
  await expect(bubble).toBeVisible();
  await page.getByRole("heading", { level: 1 }).tap();
  await expect(bubble).toBeHidden();
  await context.close();
});

test.describe("Т39. Карточки на телефоне и граница 767/768", () => {
  const noHorizontalScroll = (page: Page) =>
    page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

  async function open(page: Page, baseURL: string | undefined, width: number, height: number) {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 12);
    await page.setViewportSize({ width, height });
    await page.goto(`/shops/${shopId}/products`);
    return shopId;
  }

  test("375: вся карточка ведёт на товар, флажок выбирает", async ({ page, baseURL }) => {
    const shopId = await open(page, baseURL, 375, 740);
    const card = page.locator(".product-card").first();
    await expect(card).toBeVisible();
    const href = await card.getByRole("link").getAttribute("href");
    expect(href).toMatch(new RegExp(`^/shops/${shopId}/products/\\d+$`));

    await card.getByRole("checkbox").check();
    await expect(page.getByText(fill(t.ui.bulkSelected, { n: 1 }))).toBeVisible();

    // Область цены — не ссылка сама по себе, но карточка целиком ведёт на товар: нажатие приходит
    // на растянутую область ссылки, поэтому проверка «элемент под курсором» отключена.
    await card.locator("dl").click({ force: true });
    await expect(page).toHaveURL(new RegExp(`${href}$`));
  });

  test("375: рамка фокуса — вокруг всей карточки на ссылке названия, у флажка и глаза своя", async ({
    page,
    baseURL,
  }) => {
    await open(page, baseURL, 375, 740);
    const card = page.locator(".product-card").first();
    await expect(card).toBeVisible();
    const style = (selector: string | null) =>
      (selector === null ? card : card.locator(selector)).evaluate((el) => ({
        outlineStyle: getComputedStyle(el).outlineStyle,
      }));

    await card.getByRole("checkbox").focus();
    await page.keyboard.press("Tab");
    await expect(card.getByRole("link")).toBeFocused();
    expect((await style(null)).outlineStyle).not.toBe("none");
    expect((await style("a")).outlineStyle).toBe("none");

    await page.keyboard.press("Shift+Tab");
    await expect(card.getByRole("checkbox")).toBeFocused();
    expect((await style(null)).outlineStyle).toBe("none");

    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(card.getByRole("switch")).toBeFocused();
    expect((await style(null)).outlineStyle).toBe("none");
    expect((await style("button.eye-toggle")).outlineStyle).not.toBe("none");
  });

  test("375: нажатие на карточку меняет фон", async ({ page, baseURL }) => {
    await open(page, baseURL, 375, 740);
    const card = page.locator(".product-card").first();
    await expect(card).toBeVisible();
    const background = () => card.evaluate((el) => getComputedStyle(el).backgroundColor);
    const idle = await background();
    const box = (await card.locator("dl").boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    expect(await background()).not.toBe(idle);
    await page.mouse.up();
  });

  test("граница: 767 — карточки, 768 — таблица", async ({ page, baseURL }) => {
    await open(page, baseURL, 767, 900);
    await expect(page.locator(".product-card").first()).toBeVisible();
    await expect(page.getByRole("table")).toHaveCount(0);
    await page.setViewportSize({ width: 768, height: 900 });
    await expect(page.getByRole("table")).toBeVisible();
    await expect(page.locator(".product-card")).toHaveCount(0);
  });

  test("смена ширины на лету 767 → 1280: выбор сохраняется", async ({ page, baseURL }) => {
    await open(page, baseURL, 767, 900);
    const card = page.locator(".product-card").first();
    await card.getByRole("checkbox").check();
    await page.setViewportSize({ width: 1280, height: 900 });
    const row = page.locator(".table-scroll tbody tr").first();
    await expect(row).toBeVisible();
    await expect(row).toHaveAttribute("data-selected", "true");
    await expect(page.getByText(fill(t.ui.bulkSelected, { n: 1 }))).toBeVisible();
  });

  test("844×390 (телефон в альбомной ориентации): таблица, без прокрутки вбок", async ({ page, baseURL }) => {
    await open(page, baseURL, 844, 390);
    await expect(page.getByRole("table")).toBeVisible();
    expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  });
});

test.describe("Т40. Худшие данные в карточках на телефоне", () => {
  for (const width of [320, 375]) {
    test(`${width}: длинные названия, большие цены, отказ — без прокрутки вбок и без разрывов`, async ({
      browser,
      baseURL,
    }) => {
      const context = await browser.newContext({
        baseURL,
        viewport: { width, height: 740 },
        isMobile: true,
        hasTouch: true,
      });
      const page = await context.newPage();
      const fake = await startFake(page, baseURL);
      const shopId = seedCabinet(fake, 12);
      const titles = ["Смартфон ".repeat(24).slice(0, 200), "Ж".repeat(200)];
      fake.products = fake.products.map((p, i) => ({
        ...p,
        title: titles[i] ?? p.title,
        // 99 999 999 ₸ — верхняя граница цены в схеме; 9 999 999 ₸ в сумме решения.
        current_price: 99_999_999,
        decision_target_price: p.decision_target_price === null ? null : 9_999_999,
        // «20+»: позиция неизвестна, но конкурентов не меньше 20.
        position: i === 0 ? null : p.position,
        position_over: i === 0 ? 20 : p.position_over,
      }));
      await page.goto(`/shops/${shopId}/products`);
      const cards = page.locator(".product-card");
      await expect(cards.first()).toBeVisible();

      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      const lines = (selector: string) =>
        page.locator(selector).evaluateAll((els) =>
          els.map((el) => {
            const lh = parseFloat(getComputedStyle(el).lineHeight);
            return { lh, count: Math.round(el.getBoundingClientRect().height / lh) };
          }),
        );
      // Название — не больше двух строк, даже без пробелов.
      for (const line of await lines(".product-card-title a")) {
        expect(Number.isFinite(line.lh)).toBe(true);
        expect(line.count).toBeLessThanOrEqual(2);
      }
      // Подпись «Текущая цена» и сумма «9 999 999 ₸» — по одной строке.
      for (const selector of [".product-card-facts dt", ".product-card-facts dd", ".product-card-badges .num"]) {
        for (const line of await lines(selector)) expect(line.count, selector).toBe(1);
      }
      // Ничто в карточке не шире карточки; в том числе плашка отказа DEMO-006.
      await expect(cards.filter({ hasText: "DEMO-006" }).locator(".status-badge").last()).toBeVisible();
      const overflow = await cards.evaluateAll((els) =>
        els.filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent),
      );
      expect(overflow).toEqual([]);
      await context.close();
    });
  }

  test("320: «Выбрать все на странице» — флажок и подпись в одной строке", async ({ browser, baseURL }) => {
    const context = await browser.newContext({
      baseURL,
      viewport: { width: 320, height: 740 },
      isMobile: true,
      hasTouch: true,
    });
    const page = await context.newPage();
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 4);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".product-card").first()).toBeVisible();
    const row = page.locator(".product-cards-all");
    const box = await row.getByRole("checkbox").boundingBox();
    const text = await row.locator("span").boundingBox();
    expect(box).not.toBeNull();
    expect(text).not.toBeNull();
    // Подпись правее флажка и выше его нижней границы: не под ним.
    expect(text!.x).toBeGreaterThanOrEqual(box!.x + box!.width - 1);
    expect(text!.y).toBeLessThan(box!.y + box!.height);
    await context.close();
  });

  test("320: «Да» и поиск без совпадений — «Нет товаров», без отката на «Все»", async ({ browser, baseURL }) => {
    const context = await browser.newContext({
      baseURL,
      viewport: { width: 320, height: 740 },
      isMobile: true,
      hasTouch: true,
    });
    const page = await context.newPage();
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 12);
    const lists: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "GET" && /\/api\/shops\/[^/]+\/products\?/.test(request.url())) lists.push(request.url());
    });
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".product-card").first()).toBeVisible();
    await page.getByLabel(t.ui.searchLabel).fill("нет-такого-товара");
    await page.getByRole("button", { name: t.ui.searchAction }).click();
    await expect(page.getByText(t.ui.noProducts)).toBeVisible();
    await expect(page.getByLabel(t.ui.filterTracked)).toHaveValue("true");
    expect(lists.at(-1)).toContain("tracked=true");
    expect(lists.at(-1)).toContain("q=");
    expect(lists.filter((url) => !url.includes("tracked="))).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await context.close();
  });

  test("1280: цены 99 999 999 ₸ в таблице — одной строкой, без прокрутки страницы вбок", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 6);
    fake.products = fake.products.map((p) => ({ ...p, current_price: 99_999_999, min_price: p.min_price && 99_999_990 }));
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    const wrapped = await page.locator(".table-scroll td .num").evaluateAll((els) =>
      els.filter((el) => el.getBoundingClientRect().height > parseFloat(getComputedStyle(el).lineHeight) + 1).length,
    );
    expect(wrapped).toBe(0);
  });
});
