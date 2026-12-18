// Сдвиги раскладки после закрепления шапки и смены шрифта (ADR 0059): сумма layout-shift без ввода
// пользователя на экранах с таблицей, на компьютере и телефоне, при медленной сети и пустом кэше.
import { expect, test, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { FakeApi } from "./fake-api";
import { makePriceChange, makeShop } from "../src/test/fixtures";
import { seedCabinet } from "./seed";

type Shift = { value: number; sources: string[] };
declare global {
  interface Window {
    __shifts: Shift[];
  }
}

/** Наблюдатель ставится до загрузки страницы; значения читаются после того, как экран устоялся. */
async function observe(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __shifts: { value: number; sources: string[] }[] };
    w.__shifts = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as unknown as {
        value: number;
        hadRecentInput: boolean;
        sources?: { node: Node | null; previousRect: DOMRectReadOnly; currentRect: DOMRectReadOnly }[];
      }[]) {
        if (entry.hadRecentInput) continue;
        w.__shifts.push({
          value: entry.value,
          // Источник — тег, первый класс и сдвиг по вертикали «было → стало» (для поиска причины).
          sources: (entry.sources ?? []).map((s) => {
            const el = s.node instanceof Element ? s.node : s.node?.parentElement;
            const name = el ? `${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]}` : "?";
            return `${name}@${Math.round(s.previousRect.y)}>${Math.round(s.currentRect.y)}`;
          }),
        });
      }
    }).observe({ type: "layout-shift", buffered: true });
  });
}

async function slowNetwork(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  // Медленная 4G: 400 мс задержки, ~1,6 Мбит/с вниз.
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 400,
    downloadThroughput: (1.6 * 1024 * 1024) / 8,
    uploadThroughput: (750 * 1024) / 8,
  });
}

const windows = [
  { name: "1280", viewport: { width: 1280, height: 800 }, phone: false },
  { name: "375", viewport: { width: 375, height: 740 }, phone: true },
] as const;

const screens = [
  { name: "товары", path: (shop: string) => `/shops/${shop}/products`, ready: ".table-scroll tbody tr", phoneReady: ".product-card" },
  { name: "журнал цен", path: (shop: string) => `/shops/${shop}/journal`, ready: ".table-scroll tbody tr" },
  { name: "карточка товара", path: (shop: string) => `/shops/${shop}/products/4`, ready: ".table-scroll tbody tr" },
] as const;

/** Загрузка с начала навигации, без сброса после готовности экрана (Н14, Т42). */
const LOAD_SHIFT_MAX = 0.05;
/** Смена фильтра на месте: страница не двигается. */
const FILTER_SHIFT_MAX = 0.01;

const loadScreens = [
  { name: "магазин", path: (shop: string) => `/shops/${shop}`, ready: ".page-narrow .card" },
  { name: "товары", path: (shop: string) => `/shops/${shop}/products`, ready: ".table-scroll tbody tr", phoneReady: ".product-card" },
  { name: "товар", path: (shop: string) => `/shops/${shop}/products/4`, ready: ".table-scroll tbody tr" },
  { name: "журнал цен", path: (shop: string) => `/shops/${shop}/journal`, ready: ".table-scroll tbody tr" },
  { name: "Магазины", path: () => "/shops", ready: "ul.shop-list li", twoShops: true },
  { name: "вход", path: () => "/login", ready: "form", signedOut: true },
] as const;

/** Сумма сдвигов, накопленная с последнего сброса; сброс — перед действием. */
async function takeShifts(page: Page): Promise<{ total: number; shifts: Shift[] }> {
  const shifts = await page.evaluate(() => (window as unknown as { __shifts: Shift[] }).__shifts.splice(0));
  return { total: shifts.reduce((sum, s) => sum + s.value, 0), shifts };
}

for (const size of windows) {
  test(`товары, ${size.name}: загрузка и смена фильтра (Н12)`, async ({ browser, baseURL }) => {
    const context = await browser.newContext({
      baseURL,
      viewport: size.viewport,
      isMobile: size.phone,
      hasTouch: size.phone,
    });
    const page = await context.newPage();
    const fake = new FakeApi();
    await fake.install(page, new URL(baseURL!).origin);
    const shopId = seedCabinet(fake, 50);
    await observe(page);
    await slowNetwork(page);
    const ready = size.phone ? ".product-card" : ".table-scroll tbody tr";
    await page.goto(`/shops/${shopId}/products`, { waitUntil: "load" });
    await expect(page.locator(ready).first()).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(800);
    const load = await takeShifts(page);
    // Смена фильтра: «Да» (отслеживаемые) → «Все», страница меняет высоту списка.
    await page.getByLabel(t.ui.filterTracked).selectOption("");
    await expect(page.locator(ready).first()).toBeVisible();
    await page.waitForTimeout(800);
    const change = await takeShifts(page);
    // Смена фильтра не двигает ничего: список перечитывается на месте (на телефоне подвал остаётся
    // под первым экраном). Сама загрузка страницы при медленной сети — остаточный сдвиг оболочки
    // (шапка страницы получает счётчик и кнопку каталога): порог ловит возврат прежнего 0,8 на телефоне.
    expect(change.total, JSON.stringify(change.shifts)).toBeLessThanOrEqual(FILTER_SHIFT_MAX);
    expect(load.total, JSON.stringify(load.shifts)).toBeLessThanOrEqual(LOAD_SHIFT_MAX);
    await context.close();
  });

  for (const screen of loadScreens) {
    test(`${screen.name}, ${size.name}: загрузка от начала навигации (Н14)`, async ({ browser, baseURL }) => {
      const context = await browser.newContext({
        baseURL,
        viewport: size.viewport,
        isMobile: size.phone,
        hasTouch: size.phone,
      });
      const page = await context.newPage();
      const fake = new FakeApi();
      await fake.install(page, new URL(baseURL!).origin);
      const shopId = seedCabinet(fake, 50);
      fake.priceChanges = Array.from({ length: 30 }, (_, i) =>
        makePriceChange({ id: i + 1, product_id: i === 0 ? 4 : (i % 12) + 1 }),
      );
      if ("twoShops" in screen) fake.shops = [fake.shops[0], makeShop({ id: "00000000-0000-4000-8000-000000000101", merchant_uid: "30000002" })];
      if ("signedOut" in screen) fake.user = null;
      await observe(page);
      await slowNetwork(page);
      await page.goto(screen.path(shopId), { waitUntil: "load" });
      const ready = size.phone && "phoneReady" in screen ? screen.phoneReady : screen.ready;
      await expect(page.locator(ready).first()).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(1200);
      const { total, shifts } = await takeShifts(page);
      expect(total, JSON.stringify(shifts)).toBeLessThanOrEqual(LOAD_SHIFT_MAX);
      await context.close();
    });
  }

  for (const screen of screens) {
    test(`${screen.name}, ${size.name}: нет заметных сдвигов`, async ({ browser, baseURL }) => {
      const context = await browser.newContext({
        baseURL,
        viewport: size.viewport,
        isMobile: size.phone,
        hasTouch: size.phone,
      });
      const page = await context.newPage();
      const fake = new FakeApi();
      await fake.install(page, new URL(baseURL!).origin);
      const shopId = seedCabinet(fake, 50);
      fake.priceChanges = Array.from({ length: 30 }, (_, i) =>
        makePriceChange({ id: i + 1, product_id: i === 0 ? 4 : (i % 12) + 1 }),
      );
      await observe(page);
      await slowNetwork(page);
      await page.goto(screen.path(shopId), { waitUntil: "load" });
      // На телефоне список товаров — карточки.
      const ready = size.phone && "phoneReady" in screen ? screen.phoneReady : screen.ready;
      await expect(page.locator(ready).first()).toBeVisible();
      // Сдвиги самой загрузки данных (страница вырастает, подвал уезжает вниз) — общая оболочка,
      // замечание для этапа 37. Здесь считается то, что случается после: смена шрифта, закрепление, плашки.
      await page.waitForTimeout(400);
      await page.evaluate(() => {
        (window as unknown as { __shifts: Shift[] }).__shifts.length = 0;
      });
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(800);
      const shifts = await page.evaluate(() => (window as unknown as { __shifts: Shift[] }).__shifts);
      const total = shifts.reduce((sum, s) => sum + s.value, 0);
      expect(total, JSON.stringify(shifts)).toBeLessThanOrEqual(0.01);
      await context.close();
    });
  }
}
