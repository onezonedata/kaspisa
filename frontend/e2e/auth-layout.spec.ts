// Т20: вход, регистрация и сброс пароля — карточка по центру окна, подвал внутри карточки (ADR 0061).
import { expect, test } from "@playwright/test";

import { t } from "../src/i18n";
import { FakeApi } from "./fake-api";

const SIZES = [
  { name: "компьютер", width: 1280, height: 800 },
  { name: "телефон", width: 375, height: 740 },
];

for (const size of SIZES) {
  test(`карточка по центру, подвал внутри: ${size.name}`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    const fake = new FakeApi();
    await fake.install(page, new URL(baseURL!).origin);

    for (const path of ["/login", "/register", "/reset-password"]) {
      await page.goto(path);
      const card = page.locator("main.auth");
      const box = (await card.boundingBox())!;
      expect(Math.abs(box.x + box.width / 2 - size.width / 2)).toBeLessThanOrEqual(2);
      if (box.height < size.height) {
        expect(Math.abs(box.y + box.height / 2 - size.height / 2)).toBeLessThanOrEqual(2);
      } else {
        expect(box.y).toBeGreaterThanOrEqual(0);
      }

      const link = card.getByRole("link", { name: t.ui.sourceCode });
      await expect(link).toBeVisible();
      // После ссылки стоит версия, поэтому по центру карточки — вся строка, а не ссылка.
      const footerBox = (await card.locator(".source-link").boundingBox())!;
      expect(
        Math.abs(footerBox.x + footerBox.width / 2 - (box.x + box.width / 2)),
      ).toBeLessThanOrEqual(2);
    }
  });
}
