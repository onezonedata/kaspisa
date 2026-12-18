// Т11: переключатель режима бота работает со стрелок клавиатуры; «Работает» требует подтверждения (ADR 0061, Н1, Н2).
// Диалог confirm в Chromium — настоящий: тест принимает или отклоняет его через page.once("dialog").
import { expect, test } from "@playwright/test";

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
