// Т11: переключатель режима бота работает со стрелок клавиатуры; «Работает» требует подтверждения (ADR 0061, Н1, Н2).
// Диалог confirm в Chromium — настоящий: тест принимает или отклоняет его через page.once("dialog").
import { expect, test, type Locator, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { makeShop } from "../src/test/fixtures";
import { FakeApi } from "./fake-api";

test("режим бота: стрелки, отмена и подтверждение «Работает»", async ({ page, baseURL }) => {
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({
    connection_state: "connected",
    merchant_uid: "30000001",
    city_id: "750000000",
    bot_mode: "off",
    server_dry_run: false,
  });
  fake.shops = [shop];
  await fake.install(page, new URL(baseURL!).origin);

  const patches: Record<string, unknown>[] = [];
  page.on("request", (request) => {
    if (request.method() === "PATCH" && request.url().endsWith("/settings")) {
      patches.push(request.postDataJSON() as Record<string, unknown>);
    }
  });

  await page.goto(`/shops/${shop.id}`);
  const group = page.getByRole("radiogroup", { name: t.ui.botModeLabel });
  const off = group.getByRole("radio", { name: t.botMode.off });
  const dry = group.getByRole("radio", { name: t.botMode.dry_run });
  const live = group.getByRole("radio", { name: t.botMode.live });
  await expect(off).toBeChecked();

  // Стрелка вправо: «Выключен» → «Проверка без записи», запрос уходит сразу, без подтверждения.
  await off.focus();
  await page.keyboard.press("ArrowRight");
  await expect(dry).toBeChecked();
  await expect(dry).toBeFocused();
  expect(patches).toEqual([{ bot_mode: "dry_run" }]);

  // Ещё стрелка: диалог; отказ оставляет прежний режим, фокус остаётся на нём, запроса нет.
  const dismissed = new Promise<string>((resolve) =>
    page.once("dialog", (dialog) => {
      resolve(dialog.message());
      void dialog.dismiss();
    }),
  );
  await page.keyboard.press("ArrowRight");
  expect(await dismissed).toBe(t.ui.liveConfirm);
  await expect(dry).toBeChecked();
  await expect(dry).toBeFocused();
  expect(patches).toEqual([{ bot_mode: "dry_run" }]);

  // Снова стрелка и «ОК»: «Работает» отмечен, ушёл ровно один запрос live.
  page.once("dialog", (dialog) => void dialog.accept());
  await page.keyboard.press("ArrowRight");
  await expect(live).toBeChecked();
  expect(patches).toEqual([{ bot_mode: "dry_run" }, { bot_mode: "live" }]);

  // Выход из «Работает» подтверждения не требует (диалога нет: он завис бы на тесте).
  await page.keyboard.press("ArrowLeft");
  await expect(dry).toBeChecked();
  await expect(page.getByText(t.ui.leftLiveNotice)).toBeVisible();
  expect(patches).toEqual([{ bot_mode: "dry_run" }, { bot_mode: "live" }, { bot_mode: "dry_run" }]);
});

for (const width of [320, 375, 1280]) {
test(`режим бота: все три сегмента целиком внутри рамки, ${width}`, async ({ page, baseURL }) => {
  await page.setViewportSize({ width, height: 700 });
  const fake = new FakeApi();
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({ connection_state: "connected", merchant_uid: "30000001", city_id: "750000000" });
  fake.shops = [shop];
  await fake.install(page, new URL(baseURL!).origin);
  await page.goto(`/shops/${shop.id}`);
  const group = page.getByRole("radiogroup", { name: t.ui.botModeLabel });
  await expect(group).toBeVisible();
  const box = (await group.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(width);
  // Рамка группы обрезает лишнее (overflow: hidden): каждый сегмент должен лежать внутри неё целиком,
  // иначе подпись «Работает» уходит за край и её не видно.
  for (const mode of ["off", "dry_run", "live"] as const) {
    const segment = group.locator(`.segment[data-mode="${mode}"]`);
    const s = (await segment.boundingBox())!;
    expect(s.x).toBeGreaterThanOrEqual(box.x - 1);
    expect(s.x + s.width).toBeLessThanOrEqual(box.x + box.width + 1);
    expect(s.y + s.height).toBeLessThanOrEqual(box.y + box.height + 1);
    if (width < 768) expect(s.height).toBeGreaterThanOrEqual(44);
    expect(await segment.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});
}

/** Магазин с отключённым ботом и придержанным ответом на сохранение. */
async function openShop(page: Page, baseURL: string, fake: FakeApi) {
  fake.user = { id: "00000000-0000-4000-8000-000000000001", email: "seller@example.kz", is_admin: true };
  const shop = makeShop({
    connection_state: "connected",
    merchant_uid: "30000001",
    city_id: "750000000",
    bot_mode: "off",
    server_dry_run: false,
  });
  fake.shops = [shop];
  await fake.install(page, new URL(baseURL).origin);
  await page.goto(`/shops/${shop.id}`);
  const group = page.getByRole("radiogroup", { name: t.ui.botModeLabel });
  await expect(group.getByRole("radio", { name: t.botMode.off })).toBeChecked();
  return group;
}

/** Придерживает ответ на сохранение; возвращает функцию, которая его отпускает. */
function holdSettings(fake: FakeApi): () => void {
  let release: () => void = () => {};
  fake.settingsGate = new Promise<void>((resolve) => {
    release = resolve;
  });
  return release;
}

const pendingSegment = (group: Locator) => group.locator('.segment[data-pending="true"]');

/** Свойства `::after` сегмента: стиль, толщина и цвет верхней границы, размеры, содержимое. */
const afterStyle = (segment: Locator) =>
  segment.evaluate((el) => {
    const s = getComputedStyle(el, "::after");
    return {
      style: s.borderTopStyle,
      width: s.borderTopWidth,
      color: s.borderTopColor,
      w: parseFloat(s.width),
      h: parseFloat(s.height),
      content: s.content,
    };
  });

for (const width of [1280, 375]) {
  test(`режим бота: выбор не сдвигает блоки ниже переключателя, ${width}`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width, height: 800 });
    const fake = new FakeApi();
    const release = holdSettings(fake);
    const group = await openShop(page, baseURL!, fake);
    const below = page.locator(".mode-switch + *");
    const status = page.locator(".mode-switch [role=status]");
    const topOf = async () => (await below.boundingBox())!.y;

    const before = await topOf();
    await status.evaluate((el) => ((window as unknown as { __status: Element }).__status = el));
    await group.getByText(t.botMode.dry_run).click();
    await expect(status).toHaveText(t.ui.saving);
    expect(Math.abs((await topOf()) - before)).toBeLessThanOrEqual(0.5);
    release();
    await expect(status).toHaveText(t.ui.saved);
    expect(Math.abs((await topOf()) - before)).toBeLessThanOrEqual(0.5);
    // Узел статуса не пересоздавался: метка, поставленная до выбора, пережила все три точки.
    expect(
      await status.evaluate((el) => (window as unknown as { __status: Element }).__status === el),
    ).toBe(true);
  });

  test(`режим бота: ошибка сохранения сдвигает блоки ниже не больше чем на строку, ${width}`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    const fake = new FakeApi();
    fake.settingsFail = true;
    const group = await openShop(page, baseURL!, fake);
    const below = page.locator(".mode-switch + *");
    const before = (await below.boundingBox())!.y;
    const lh = await page
      .locator(".mode-status")
      .evaluate((el) => parseFloat(getComputedStyle(el).lineHeight));
    await group.getByText(t.botMode.dry_run).click();
    await expect(page.locator(".mode-status [role=alert]")).toBeVisible();
    expect((await below.boundingBox())!.y - before).toBeLessThanOrEqual(lh + 0.5);
  });
}

test("режим бота: рамка ожидания — пунктир, рамка фокуса видна во время сохранения", async ({
  page,
  baseURL,
}) => {
  const fake = new FakeApi();
  const release = holdSettings(fake);
  const group = await openShop(page, baseURL!, fake);
  const focusColor = await page.evaluate(() => {
    const probe = document.createElement("span");
    probe.style.borderTop = "2px solid var(--focus)";
    document.body.append(probe);
    const color = getComputedStyle(probe).borderTopColor;
    probe.remove();
    return color;
  });
  const dry = group.getByRole("radio", { name: t.botMode.dry_run });

  // (а) Выбор мышью: пунктир есть, рамки фокуса нет, сегмент не тускнеет.
  await group.getByText(t.botMode.dry_run).click();
  const segment = pendingSegment(group);
  await expect(segment).toHaveCount(1);
  let after = await afterStyle(segment);
  expect([after.style, after.width, after.color]).toEqual(["dashed", "2px", focusColor]);
  expect(after.w).toBeGreaterThan(20);
  expect(after.h).toBeGreaterThan(20);
  expect(await segment.evaluate((el) => [getComputedStyle(el).outlineStyle, getComputedStyle(el).opacity])).toEqual(
    ["none", "1"],
  );
  release();
  await expect(dry).toBeChecked();
  await expect(pendingSegment(group)).toHaveCount(0);
  expect((await afterStyle(group.locator('.segment[data-mode="dry_run"]'))).content).toBe("none");

  // (б) Выбор стрелкой: к пунктиру добавляется сплошная рамка фокуса.
  fake.settingsGate = null;
  const release2 = holdSettings(fake);
  await dry.focus();
  await page.keyboard.press("ArrowLeft");
  const keyed = pendingSegment(group);
  await expect(keyed).toHaveCount(1);
  after = await afterStyle(keyed);
  expect([after.style, after.width, after.color]).toEqual(["dashed", "2px", focusColor]);
  expect(after.w).toBeGreaterThan(20);
  expect(after.h).toBeGreaterThan(20);
  expect(await keyed.evaluate((el) => getComputedStyle(el).outlineStyle)).toBe("solid");
  release2();
  await expect(pendingSegment(group)).toHaveCount(0);
});

test.describe("forced-colors", () => {
  test.use({ forcedColors: "active" });

  test("режим бота: рамка ожидания и фокус различимы в forced-colors", async ({ page, baseURL }) => {
    const fake = new FakeApi();
    const release = holdSettings(fake);
    const group = await openShop(page, baseURL!, fake);
    await group.getByRole("radio", { name: t.botMode.off }).focus();
    await page.keyboard.press("ArrowRight");
    const segment = pendingSegment(group);
    await expect(segment).toHaveCount(1);
    const after = await afterStyle(segment);
    expect(after.style).toBe("dashed");
    expect(after.w).toBeGreaterThan(20);
    expect(after.h).toBeGreaterThan(20);
    expect(await segment.evaluate((el) => getComputedStyle(el).outlineStyle)).toBe("solid");
    release();
  });
});
