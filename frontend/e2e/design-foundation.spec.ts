// Основа нового дизайна (ADR 0059): шрифт и размеры, кнопки. Заглушка API — как в других спецификациях.
import { expect, test, type Page } from "@playwright/test";

import { t } from "../src/i18n";
import { FakeApi } from "./fake-api";
import { makePriceChange } from "../src/test/fixtures";
import { seedCabinet } from "./seed";

async function startFake(page: Page, baseURL: string | undefined): Promise<FakeApi> {
  const fake = new FakeApi();
  await fake.install(page, new URL(baseURL!).origin);
  return fake;
}

const fontSize = (locator: ReturnType<Page["locator"]>) =>
  locator.evaluate((el) => getComputedStyle(el).fontSize);

/** Нарушения правил кнопок на текущей странице (Т19): список строк для понятного сообщения. */
async function buttonIssues(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const issues: string[] = [];
    const shown = (el: Element) => (el as HTMLElement).checkVisibility();
    for (const b of document.querySelectorAll("main button")) {
      if (!shown(b)) continue;
      if (b.matches(".eye-toggle, .tip-trigger")) continue;
      if (!b.classList.contains("btn")) {
        issues.push(`без класса btn: «${(b.textContent ?? "").trim()}»`);
      }
    }
    for (const group of document.querySelectorAll("main form, main .actions, main [role=group]")) {
      const primary = [...group.querySelectorAll(".btn-primary")].filter(shown);
      if (primary.length > 1) issues.push(`основных кнопок в группе: ${primary.length}`);
    }
    return issues;
  });
}

/** Видимые «Сохранить» страницы: основные, размеры для сравнения. */
async function saveButtons(page: Page) {
  const buttons = page.getByRole("button", { name: t.ui.save, exact: true });
  const result: { primary: boolean; height: number; width: number; formWidth: number }[] = [];
  for (const button of await buttons.all()) {
    if (!(await button.isVisible())) continue;
    const box = (await button.boundingBox())!;
    const form = (await button.evaluate((el) => el.closest("form")?.getBoundingClientRect().width)) ?? 0;
    result.push({
      primary: (await button.getAttribute("class"))?.split(" ").includes("btn-primary") ?? false,
      height: box.height,
      width: box.width,
      formWidth: form,
    });
  }
  return result;
}

/** Обходит экраны с кнопками и проверяет правила Т19; возвращает размеры «Сохранить» по экранам. */
async function walkScreens(page: Page, fake: FakeApi, shopId: string) {
  const saves: Record<string, Awaited<ReturnType<typeof saveButtons>>> = {};
  const visit = async (name: string, url: string, ready: () => Promise<void>) => {
    await page.goto(url);
    await ready();
    expect(await buttonIssues(page), name).toEqual([]);
    saves[name] = await saveButtons(page);
  };
  const main = page.locator("main");

  // На телефоне вместо таблицы карточки.
  await visit("товары", `/shops/${shopId}/products`, () =>
    expect(page.locator(".table-scroll tbody tr, .product-card").first()).toBeVisible(),
  );
  await visit("карточка", `/shops/${shopId}/products/4`, () =>
    expect(page.getByLabel(t.ui.minPriceLabel)).toBeVisible(),
  );
  await visit("магазин", `/shops/${shopId}`, () =>
    expect(page.getByRole("button", { name: t.ui.save, exact: true }).first()).toBeVisible(),
  );
  fake.shops[0].connection_state = "awaiting_code";
  fake.shops[0].resend_available_in_seconds = 180;
  await visit("магазин, шаг кода", `/shops/${shopId}`, () =>
    expect(main.getByRole("button").first()).toBeVisible(),
  );
  fake.shops[0].connection_state = "not_connected";
  fake.shops[0].resend_available_in_seconds = null;
  await visit("магазин, не подключён", `/shops/${shopId}`, () =>
    expect(main.getByRole("button").first()).toBeVisible(),
  );
  fake.shops[0].connection_state = "connected";
  await visit("журнал цен", `/shops/${shopId}/journal`, () =>
    expect(page.getByRole("row").nth(1)).toBeVisible(),
  );
  await visit("журнал действий", "/events", () =>
    expect(page.getByRole("heading", { level: 1 })).toBeVisible(),
  );
  fake.telegram = { token_set: true, chat_id: "100200300" };
  fake.notifySettings = { bot_halted: false, new_version: false };
  await visit("уведомления", "/notifications", () =>
    expect(page.getByRole("switch").first()).toBeVisible(),
  );
  fake.users = [{ ...fake.user!, created_at: "2026-11-01T10:00:00Z" }];
  await visit("пользователи", "/users", () =>
    expect(page.getByRole("row", { name: new RegExp(fake.user!.email) })).toBeVisible(),
  );
  // Окно повторного пароля открывает действие над пользователями.
  await page.locator('input[name="new-user-email"]').fill("new@example.com");
  await page.getByRole("button", { name: t.ui.userAdd }).click();
  await expect(page.locator("section.banner", { hasText: t.ui.passwordTitle })).toBeVisible();
  expect(await buttonIssues(page), "окно пароля").toEqual([]);

  fake.user = null;
  fake.account = null;
  await visit("вход", "/login", () => expect(page.getByRole("button", { name: t.ui.signIn })).toBeVisible());
  await visit("регистрация", "/register", () => expect(main.getByRole("button").first()).toBeVisible());
  await visit("сброс пароля", "/reset-password#token=abc", () =>
    expect(main.getByRole("button").first()).toBeVisible(),
  );
  return saves;
}

test.describe("Т19. Кнопки: класс, одна основная на группу, «Сохранить» одного вида", () => {
  test("компьютер", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    const saves = await walkScreens(page, fake, shopId);
    const all = Object.values(saves).flat();
    expect(all.length).toBeGreaterThanOrEqual(3);
    for (const save of all) expect(save.primary).toBe(true);
    const heights = all.map((s) => s.height);
    expect(Math.max(...heights) - Math.min(...heights)).toBeLessThanOrEqual(0.5);
    // На карточке товара «Сохранить» не растянута на всю форму.
    const [card] = saves["карточка"];
    expect(card.width).toBeLessThan(card.formWidth * 0.5);
  });

  test("телефон", async ({ browser, baseURL }) => {
    const context = await browser.newContext({
      baseURL,
      viewport: { width: 375, height: 740 },
      isMobile: true,
      hasTouch: true,
    });
    const page = await context.newPage();
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    const saves = await walkScreens(page, fake, shopId);
    for (const save of Object.values(saves).flat()) expect(save.primary).toBe(true);
    await context.close();
  });
});

test.describe("Т1. Шрифт и размеры", () => {
  test("компьютер: 14 px в тексте, 12 px в шапке, 13 px в подсказках, строка не ниже 40 px", async ({
    page,
    baseURL,
  }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);

    await page.goto(`/shops/${shopId}/products`);
    const row = page.locator(".table-scroll tbody tr").first();
    await expect(row).toBeVisible();
    expect(await fontSize(page.locator("body"))).toBe("14px");
    const head = page.locator(".table-scroll thead th").first();
    expect(await fontSize(head)).toBe("12px");
    expect(await head.evaluate((el) => getComputedStyle(el).textTransform)).toBe("uppercase");
    const box = await row.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(40);

    await page.goto(`/shops/${shopId}`);
    const hint = page.locator("small", { hasText: t.ui.syncHint });
    await expect(hint).toBeVisible();
    expect(await fontSize(hint)).toBe("13px");
  });

  test("телефон: основной текст 15 px", async ({ browser, baseURL }) => {
    const context = await browser.newContext({
      baseURL,
      viewport: { width: 375, height: 740 },
      isMobile: true,
      hasTouch: true,
    });
    const page = await context.newPage();
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".product-card").first()).toBeVisible();
    expect(await fontSize(page.locator("body"))).toBe("15px");
    await context.close();
  });
});

/** Пузырь целиком в окне, и в его центре — он сам (не перекрыт). */
async function expectBubbleOnTop(page: Page, bubble: ReturnType<Page["locator"]>) {
  await expect(bubble).toBeVisible();
  const ok = await bubble.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return {
      inside: r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth,
      onTop: hit !== null && el.contains(hit),
    };
  });
  expect(ok).toEqual({ inside: true, onTop: true });
}

const bubbleOf = (trigger: ReturnType<Page["locator"]>) =>
  trigger.locator("xpath=following-sibling::*[@role='tooltip']");

test.describe("Т17. Подсказка «Проверки»", () => {
  test("фокус, Escape, меню «Столбцы», строки вне видимой части, колонка в конце, без сдвига", async ({
    page,
    baseURL,
  }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 50);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();

    // Фокус с клавиатуры: полный текст виден целиком и не перекрыт; Escape закрывает.
    const first = page.locator(".tip-trigger").first();
    await first.focus();
    const bubble = bubbleOf(first);
    await expectBubbleOnTop(page, bubble);
    expect(((await bubble.textContent()) ?? "").length).toBeGreaterThan(5);
    await expect(first).toHaveAccessibleDescription((await bubble.textContent()) ?? "");
    await page.keyboard.press("Escape");
    await expect(bubble).toBeHidden();
    await expect(first).toBeFocused();

    // Открытие не сдвигает раскладку.
    const measure = () =>
      page.evaluate(() => {
        const cell = document.querySelector("td.check-cell")!.getBoundingClientRect();
        const table = document.querySelector(".table-scroll table")!.getBoundingClientRect();
        return [cell.top, cell.left, cell.width, cell.height, table.height];
      });
    const before = await measure();
    await first.blur();
    await first.focus();
    await expect(bubble).toBeVisible();
    expect(await measure()).toEqual(before);
    await page.keyboard.press("Escape");

    // Подсказка открыта мышью при открытом меню «Столбцы»: первый Escape — подсказка, второй — меню.
    await page.locator(".columns-menu > summary").click();
    const details = page.locator("details.columns-menu");
    await expect(details).toHaveAttribute("open", "");
    const target = page.locator(".tip-trigger").nth(6);
    await target.hover();
    await expect(bubbleOf(target)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(bubbleOf(target)).toBeHidden();
    await expect(details).toHaveAttribute("open", "");
    await page.keyboard.press("Escape");
    await expect(details).not.toHaveAttribute("open", "");

    // Строка ниже видимой части рамки: после фокуса подсказка в окне.
    const lastTip = page.locator(".tip-trigger").last();
    await lastTip.focus();
    await expectBubbleOnTop(page, bubbleOf(lastTip));
    await page.keyboard.press("Escape");

    // «Проверка» в конце, рамка прокручена вправо и вниз: подсказка в окне, не перекрыта.
    await page.evaluate(
      ([key, prefs]) => localStorage.setItem(key, prefs),
      [
        "kaspisa.columns",
        JSON.stringify({
          order: [
            "track", "min", "max", "step", "price", "position", "competitors", "firstPrice",
            "priceRead", "problems", "check",
          ],
          hidden: [],
        }),
      ],
    );
    await page.reload();
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    await page.evaluate(() => {
      const box = document.querySelector(".table-scroll")!;
      box.scrollLeft = box.scrollWidth;
      box.scrollTop = box.scrollHeight;
    });
    const end = page.locator(".tip-trigger").last();
    await end.focus();
    await expectBubbleOnTop(page, bubbleOf(end));
  });
});

// --- Закрепление шапки и столбцов (ADR 0059) ---

type Box = { top: number; left: number; right: number; bottom: number };
const rectOf = (locator: ReturnType<Page["locator"]>) =>
  locator.evaluate((el): Box => {
    const r = el.getBoundingClientRect();
    return { top: r.top, left: r.left, right: r.right, bottom: r.bottom };
  });

/** В центре элемента лежит он сам (или его метка): над ним нет закреплённой шапки или столбца. */
const hitsItself = (locator: ReturnType<Page["locator"]>) =>
  locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return hit !== null && (el.contains(hit) || (hit.tagName === "LABEL" && hit.contains(el)));
  });

test.describe("Т14. Таблица товаров: страница во весь экран, закреплены шапка, «Выбор» и «Товар»", () => {
  test("рамка — остаток окна, колесо крутит рамку, закрепление держится", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 50);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const frame = page.locator(".table-scroll");

    const fit = await page.evaluate(() => ({
      scrollY,
      inner: innerHeight,
      scrollHeight: document.documentElement.scrollHeight,
      frameBottom: document.querySelector(".table-scroll")!.getBoundingClientRect().bottom,
      nextBottom: [...document.querySelectorAll(".pager button")].at(-1)!.getBoundingClientRect().bottom,
    }));
    expect(fit.scrollY).toBe(0);
    expect(fit.frameBottom).toBeLessThanOrEqual(fit.inner);
    expect(fit.nextBottom).toBeLessThanOrEqual(fit.inner);
    expect(fit.scrollHeight).toBeLessThanOrEqual(fit.inner + 1);

    const box = (await frame.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, 600);
    await expect.poll(() => frame.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await page.evaluate(() => scrollY)).toBe(0);

    await frame.evaluate((el) => {
      el.scrollLeft = el.scrollWidth;
    });
    const frameRect = await rectOf(frame);
    const headProduct = page.locator("thead th.pin-product");
    const headProblems = page.locator("thead th", { hasText: t.ui.colRefusal });
    expect(Math.abs((await rectOf(headProduct)).top - (frameRect.top + 1))).toBeLessThanOrEqual(1);
    expect(Math.abs((await rectOf(headProblems)).top - (frameRect.top + 1))).toBeLessThanOrEqual(1);
    expect(Math.abs((await rectOf(headProduct)).left - (frameRect.left + 1 + 40))).toBeLessThanOrEqual(1);
    const headBottom = (await rectOf(headProduct)).bottom;

    // Первая строка, целиком видимая под шапкой.
    const rowIndex = await page.evaluate((limit) => {
      const rows = [...document.querySelectorAll(".table-scroll tbody tr")];
      return rows.findIndex((r) => r.getBoundingClientRect().top >= limit);
    }, headBottom);
    expect(rowIndex).toBeGreaterThanOrEqual(0);
    const row = page.locator(".table-scroll tbody tr").nth(rowIndex);
    const cellProduct = row.locator("td.pin-product");
    expect(Math.abs((await rectOf(cellProduct)).left - (frameRect.left + 1 + 40))).toBeLessThanOrEqual(1);
    for (const target of [headProduct, cellProduct, row.locator("td.pin-select input")]) {
      expect(await hitsItself(target)).toBe(true);
    }

    // Выбранная строка: закреплённая ячейка того же цвета, что соседняя, и это цвет выбора.
    await row.locator("td.pin-select input").check();
    const colors = await page.evaluate((index) => {
      const tr = document.querySelectorAll(".table-scroll tbody tr")[index];
      const probe = document.createElement("div");
      probe.style.background = "var(--row-selected)";
      document.body.append(probe);
      const selected = getComputedStyle(probe).backgroundColor;
      probe.remove();
      const bg = (el: Element | null) => getComputedStyle(el!).backgroundColor;
      return {
        selected,
        pinned: bg(tr.querySelector("td.pin-product")),
        select: bg(tr.querySelector("td.pin-select")),
        neighbour: bg(tr.querySelector("td.num")),
      };
    }, rowIndex);
    expect(colors.pinned).toBe(colors.neighbour);
    expect(colors.select).toBe(colors.neighbour);
    expect(colors.pinned).toBe(colors.selected);

    // Фокус назад от кнопки строки: ни один элемент не уходит под закреплённое.
    await row.locator("td .btn, td .tip-trigger").first().focus();
    for (let i = 0; i < 5; i++) {
      await page.keyboard.press("Shift+Tab");
      const active = page.locator(":focus");
      expect(await hitsItself(active)).toBe(true);
    }
  });
});

test.describe("Т15. Журналы: шапка закреплена, рамка — остаток окна", () => {
  const journal = (fake: FakeApi, productId: (i: number) => number) => {
    fake.priceChanges = Array.from({ length: 60 }, (_, i) =>
      makePriceChange({ id: i + 1, product_id: productId(i), sku: `DEMO-${i + 1}`, title: `Товар ${i + 1}` }),
    );
  };

  async function expectStickyHead(page: Page, headText: string) {
    const frame = page.locator(".table-scroll");
    await frame.evaluate((el) => {
      el.scrollTop = 400;
    });
    const head = page.locator("thead th", { hasText: headText }).first();
    const top = (await rectOf(frame)).top;
    expect(Math.abs((await rectOf(head)).top - (top + 1))).toBeLessThanOrEqual(1);
    expect(await hitsItself(head)).toBe(true);
  }

  test("журнал цен", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    journal(fake, (i) => (i % 12) + 1);
    await page.goto(`/shops/${shopId}/journal`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const fit = await page.evaluate(() => ({
      scrollY,
      inner: innerHeight,
      bottom: document.querySelector(".table-scroll")!.getBoundingClientRect().bottom,
    }));
    expect(fit.scrollY).toBe(0);
    expect(fit.bottom).toBeLessThanOrEqual(fit.inner);
    await expectStickyHead(page, t.ui.colWhen);
  });

  test("журнал действий", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    seedCabinet(fake);
    await page.route("**/api/events**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          Array.from({ length: 60 }, (_, i) => ({
            id: 60 - i,
            kind: "login",
            ip: "203.0.113.7",
            shop_id: null,
            sku: null,
            old_value: null,
            new_value: null,
            changes: null,
            user_email: "boss@example.kz",
            created_at: "2026-11-19T10:00:00Z",
          })),
        ),
      }),
    );
    await page.goto("/events");
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const fit = await page.evaluate(() => ({
      scrollY,
      inner: innerHeight,
      bottom: document.querySelector(".table-scroll")!.getBoundingClientRect().bottom,
    }));
    expect(fit.scrollY).toBe(0);
    expect(fit.bottom).toBeLessThanOrEqual(fit.inner);
    await expectStickyHead(page, t.ui.colEventTime);
  });

  test("журнал на карточке товара: рамка не выше 70 % окна", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    journal(fake, () => 4);
    await page.goto(`/shops/${shopId}/products/4`);
    const frame = page.locator(".table-scroll");
    await expect(frame.locator("tbody tr").first()).toBeVisible();
    const sizes = await frame.evaluate((el) => ({ height: el.clientHeight, inner: innerHeight }));
    expect(sizes.height).toBeLessThanOrEqual(0.7 * sizes.inner + 1);
    // Журнал стоит во второй колонке (этап 38): страница докручена до него.
    await frame.scrollIntoViewIfNeeded();
    await expectStickyHead(page, t.ui.colWhen);
  });
});

test.describe("Т16. Без закрепления на телефоне, планшете и в низком окне", () => {
  const windows = [
    { name: "телефон", viewport: { width: 375, height: 740 }, touch: true, cards: true },
    { name: "планшет с касанием", viewport: { width: 900, height: 1200 }, touch: true, cards: false },
    { name: "низкое окно с мышью", viewport: { width: 1280, height: 560 }, touch: false, cards: false },
  ];
  for (const w of windows) {
    test(w.name, async ({ browser, baseURL }) => {
      const context = await browser.newContext({
        baseURL,
        viewport: w.viewport,
        isMobile: w.touch,
        hasTouch: w.touch,
      });
      const page = await context.newPage();
      const fake = await startFake(page, baseURL);
      const shopId = seedCabinet(fake, 50);
      await page.goto(`/shops/${shopId}/products`);
      if (w.cards) {
        // На телефоне вместо таблицы карточки: закреплять нечего, содержимое не во флекс-столбце.
        await expect(page.locator(".product-card").first()).toBeVisible();
        await expect(page.locator(".table-scroll")).toHaveCount(0);
        // Колонка подвала есть всегда (ADR 0061), закрепления нет: страница не занимает остаток колонки.
        const grow = await page.evaluate(() => getComputedStyle(document.querySelector(".shell-content > main")!).flexGrow);
        expect(grow).toBe("0");
        await context.close();
        return;
      }
      await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
      const styles = await page.evaluate(() => {
        const css = (selector: string) => getComputedStyle(document.querySelector(selector)!);
        return {
          maxHeight: css(".table-scroll").maxHeight,
          select: css("td.pin-select").position,
          product: css("td.pin-product").position,
          headSelect: css("th.pin-select").position,
          grow: css(".shell-content > main").flexGrow,
        };
      });
      expect(styles).toEqual({
        maxHeight: "none",
        select: "static",
        product: "static",
        headSelect: "static",
        grow: "0",
      });
      await context.close();
    });
  }
});

/** Подпись нарисованной фигуры: всё, чем стиль отличает одну фигуру от другой. */
async function glyphs(page: Page) {
  return page.evaluate(() =>
    [...document.querySelectorAll(".status-badge")]
      .filter((badge) => (badge as HTMLElement).checkVisibility())
      .map((badge) => {
        const glyph = badge.querySelector(".status-glyph") as HTMLElement;
        const s = getComputedStyle(glyph);
        const r = glyph.getBoundingClientRect();
        return {
          status: badge.getAttribute("data-status")!,
          shape: glyph.getAttribute("data-shape")!,
          width: r.width,
          height: r.height,
          signature: JSON.stringify([
            s.borderRadius,
            s.clipPath,
            s.transform,
            s.borderTopStyle,
            s.backgroundColor === "rgba(0, 0, 0, 0)",
            s.width,
            s.height,
          ]),
        };
      }),
  );
}

/** Фигуры внутри группы (`write`, `check`, `mode`): одна фигура — один вид, разные фигуры — разный вид. */
function expectDistinctShapes(items: Awaited<ReturnType<typeof glyphs>>, group: string, expectedStatuses: number) {
  const inGroup = items.filter((i) => i.status.startsWith(`${group}-`));
  const statuses = new Set(inGroup.map((i) => i.status));
  expect(statuses.size, `${group}: состояния на экране`).toBeGreaterThanOrEqual(expectedStatuses);
  for (const item of inGroup) {
    expect(item.width, `${item.status}: ширина`).toBeGreaterThan(0);
    expect(item.height, `${item.status}: высота`).toBeGreaterThan(0);
  }
  const bySignature = new Map<string, Set<string>>();
  const byShape = new Map<string, Set<string>>();
  for (const item of inGroup) {
    bySignature.set(item.signature, (bySignature.get(item.signature) ?? new Set()).add(item.shape));
    byShape.set(item.shape, (byShape.get(item.shape) ?? new Set()).add(item.signature));
  }
  for (const [signature, shapes] of bySignature) {
    expect(shapes.size, `${group}: разные фигуры с одним видом ${signature}`).toBe(1);
  }
  for (const [shape, signatures] of byShape) {
    expect(signatures.size, `${group}: фигура ${shape} выглядит по-разному`).toBe(1);
  }
}

test.describe("Т20. Фигуры плашек нарисованы; худшие данные не ломают раскладку", () => {
  test("фигуры: товары, журнал, карточка с ожидающей записью, магазин", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    // Все шесть тонов «Проверки»: к демо-данным добавлен «не отправлено» (квота).
    fake.products = [
      ...fake.products,
      { ...fake.products[1], id: 101, sku: "TONE-NOTSENT", decision_write: "quota", position: 1 },
    ];
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const products = await glyphs(page);
    const tones = new Set(
      (await page.locator('.status-badge[data-status^="check-"]').evaluateAll((els) =>
        els.map((el) => el.getAttribute("data-status")),
      )) as string[],
    );
    expect([...tones].sort()).toEqual(
      ["check-first", "check-neutral", "check-nobounds", "check-notsent", "check-pending", "check-problem"].sort(),
    );
    expectDistinctShapes(products, "check", 6);

    fake.priceChanges = (["applied", "unconfirmed", "failed", "dry_run", "no_change"] as const).map(
      (result, i) => makePriceChange({ id: i + 1, product_id: i + 1, result }),
    );
    await page.goto(`/shops/${shopId}/journal`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const journal = await glyphs(page);
    expect(new Set(journal.map((i) => i.status))).toEqual(
      new Set(["write-applied", "write-unconfirmed", "write-failed", "write-skipped"]),
    );
    expectDistinctShapes(journal, "write", 4);

    fake.openPendingWrite(4);
    await page.goto(`/shops/${shopId}/products/4`);
    await expect(page.locator('.status-badge[data-status="write-pending"]')).toBeVisible();
    const card = await glyphs(page);
    // Ожидание вместе с ранее показанными состояниями записи: «кольцо» не совпадает с другими.
    expectDistinctShapes([...journal, ...card], "write", 5);

    const modes: typeof journal = [];
    for (const mode of ["off", "dry_run", "live"] as const) {
      fake.shops[0] = { ...fake.shops[0], bot_mode: mode };
      await page.goto(`/shops/${shopId}`);
      await expect(page.locator(`.status-badge[data-status="mode-${mode}"]`)).toBeVisible();
      modes.push(...(await glyphs(page)));
    }
    expectDistinctShapes(modes, "mode", 3);
  });

  test("худшие данные: длинное название, большие цены, длинное решение", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    const productCell = async () =>
      page.locator("td.pin-product").first().evaluate((el) => el.getBoundingClientRect().width);

    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const shortWidth = await productCell();

    // Названия без пробелов и с пробелами, цены на пределе разумного, самые длинные тексты решений.
    const longTitle = "Смартфон ".repeat(24).slice(0, 200);
    // Артикул или модель без пробелов в названии: 45 знаков, как у реальных карточек.
    const unbroken = "SMS928BZKHCAUDIGITALBLACK1234567890ABCDEFGH1";
    const base = fake.products[1];
    fake.products = [
      {
        ...base,
        id: 201,
        sku: "WORST-1",
        title: longTitle,
        min_price: 99_000_000,
        max_price: 99_999_999,
        current_price: 99_999_999,
        first_place_price: 99_999_999,
        decision_target_price: 99_999_999,
        decision_place: 5,
        decision_reason: "all_below_min_recommended",
        decision_write: "sent",
        position: 5,
      },
      {
        ...base,
        id: 202,
        sku: "WORST-2",
        title: unbroken,
        skip_reason: "own_price_unknown",
        decision_reason: null,
        decision_target_price: null,
        current_price: 99_999_999,
      },
      ...fake.products,
    ];
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    expect(Math.abs((await productCell()) - shortWidth)).toBeLessThanOrEqual(1);
    const noPageOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    );
    expect(noPageOverflow).toBe(true);

    for (const sku of ["WORST-1", "WORST-2"]) {
      const row = page.locator("tbody tr", { hasText: sku });
      const cell = row.locator("td.check-cell");
      // Высота самого содержимого «Проверки»: высота ячейки равна высоте строки, а её тянет длинное название.
      const content = await cell.evaluate((el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return { height: range.getBoundingClientRect().height, overflow: el.scrollWidth - el.clientWidth };
      });
      expect(content.height, `${sku}: высота содержимого «Проверки»`).toBeLessThanOrEqual(80);
      expect(content.overflow, `${sku}: «Проверка» не шире ячейки`).toBeLessThanOrEqual(0);
      const titleCell = row.locator("td.pin-product");
      expect(
        await titleCell.evaluate((el) => el.scrollWidth - el.clientWidth),
        `${sku}: название не шире столбца «Товар»`,
      ).toBeLessThanOrEqual(0);
      const trigger = cell.locator(".tip-trigger");
      await trigger.focus();
      await expectBubbleOnTop(page, bubbleOf(trigger));
    }
    // Карточка с худшими данными: страница не шире окна.
    await page.goto(`/shops/${shopId}/products/201`);
    await expect(page.getByLabel(t.ui.minPriceLabel)).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBe(true);
  });

  test("пустой журнал: подпись вместо таблицы", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake);
    fake.priceChanges = [];
    await page.goto(`/shops/${shopId}/journal`);
    await expect(page.getByText(t.ui.journalEmpty)).toBeVisible();
    await expect(page.locator("table")).toHaveCount(0);
    await page.goto(`/shops/${shopId}/products/4`);
    await expect(page.getByLabel(t.ui.minPriceLabel)).toBeVisible();
    await expect(page.getByText(t.ui.journalEmpty)).toBeVisible();
  });
});

test.describe("Т19а. Кнопки: цвета читаются в обеих темах", () => {
  for (const scheme of ["light", "dark"] as const) {
    test(`основная, обычная и опасная кнопки — контраст не ниже 4,5:1, ${scheme}`, async ({ browser, baseURL }) => {
      const context = await browser.newContext({ baseURL, colorScheme: scheme, viewport: { width: 1280, height: 800 } });
      const page = await context.newPage();
      const fake = await startFake(page, baseURL);
      const shopId = seedCabinet(fake);
      await page.goto(`/shops/${shopId}`);
      await expect(page.getByRole("button", { name: t.ui.save, exact: true }).first()).toBeVisible();
      const ratios = await page.evaluate(() => {
        const rgb = (value: string) => (value.match(/[\d.]+/g) ?? []).slice(0, 3).map(Number);
        const lum = ([r, g, b]: number[]) => {
          const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
          return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
        };
        const ratio = (a: string, b: string) => {
          const [hi, lo] = [lum(rgb(a)), lum(rgb(b))].sort((x, y) => y - x);
          return (hi + 0.05) / (lo + 0.05);
        };
        const out: Record<string, number> = {};
        for (const [name, selector] of [
          ["primary", ".btn.btn-primary"],
          ["plain", ".btn:not(.btn-primary):not(.btn-danger)"],
          ["danger", ".btn.btn-danger"],
        ]) {
          // Неактивная «Сохранить» (форма не менялась) тоже годится: цвет текста у неё тот же.
          const el = document.querySelector(selector);
          if (!el) continue;
          const s = getComputedStyle(el);
          out[name] = ratio(s.color, s.backgroundColor);
        }
        return out;
      });
      expect(Object.keys(ratios)).toContain("primary");
      expect(Object.keys(ratios)).toContain("plain");
      for (const [name, value] of Object.entries(ratios)) {
        expect(value, `${name}: контраст текста кнопки`).toBeGreaterThanOrEqual(4.5);
      }

      // Т7а. Неактивная «Сохранить»: не прозрачная, курсор «недоступно», цвет отличается от активной основной.
      const idle = await page.evaluate(() => {
        const el = document.querySelector<HTMLButtonElement>(".btn.btn-primary:disabled");
        if (!el) return null;
        const s = getComputedStyle(el);
        return { opacity: s.opacity, cursor: s.cursor, background: s.backgroundColor };
      });
      expect(idle).not.toBeNull();
      expect(idle!.opacity).toBe("1");
      expect(idle!.cursor).toBe("not-allowed");
      // Цвет заливки активной основной кнопки — токен --accent, переведённый браузером в rgb.
      const accent = await page.evaluate(() => {
        const probe = document.createElement("span");
        probe.style.backgroundColor = "var(--accent)";
        document.body.append(probe);
        const value = getComputedStyle(probe).backgroundColor;
        probe.remove();
        return value;
      });
      expect(accent).toMatch(/^rgb/);
      expect(idle!.background).not.toBe(accent);
      await context.close();
    });
  }
});

test.describe("Низкое окно с закреплением", () => {
  test("1366×620 с панелью массовых действий: в рамке видно несколько строк, «Далее» достижимо", async ({
    browser,
    baseURL,
  }) => {
    const context = await browser.newContext({ baseURL, viewport: { width: 1366, height: 620 } });
    const page = await context.newPage();
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 50);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    for (let i = 0; i < 3; i++) await page.locator("td.pin-select input").nth(i).check();
    await expect(page.locator(".bulk-bar")).toBeVisible();

    const frame = page.locator(".table-scroll");
    expect(await frame.evaluate((el) => el.clientHeight)).toBeGreaterThanOrEqual(300);
    const visibleRows = await page.evaluate(() => {
      const box = document.querySelector(".table-scroll")!.getBoundingClientRect();
      return [...document.querySelectorAll(".table-scroll tbody tr")].filter((r) => {
        const rect = r.getBoundingClientRect();
        return rect.top >= box.top && rect.bottom <= box.bottom;
      }).length;
    });
    expect(visibleRows).toBeGreaterThanOrEqual(3);

    // Места не хватает — прокручивается окно, и «Далее» можно достичь.
    const next = page.getByRole("button", { name: t.ui.pageNext });
    await next.scrollIntoViewIfNeeded();
    const bottom = await next.evaluate((el) => el.getBoundingClientRect().bottom);
    expect(bottom).toBeLessThanOrEqual(621);
    await context.close();
  });

  // Т16. Пузырь не закрывает ни одной кнопки, ссылки и поля своей и соседних строк (кроме своей кнопки),
  // не заходит под шапку и не выходит из окна: в четырёх окнах, при двух положениях рамки.
  for (const w of [
    { name: "1024×768", width: 1024, height: 768 },
    { name: "1280×800", width: 1280, height: 800 },
    { name: "1440×900", width: 1440, height: 900 },
    { name: "планшет 900×1200", width: 900, height: 1200 },
  ]) {
    test(`подсказка не закрывает кнопки своей и соседних строк, ${w.name}`, async ({ browser, baseURL }) => {
      // На 1024 с раскрытым меню видимая часть рамки ≈ 475 px, и браузер ставит невидимую кнопку по центру
      // рамки: по бокам меньше 200 px. Пузырь встаёт в своём столбце и может закрыть только подсказку
      // того же столбца соседней строки (остаток, вопрос пользователю). Остальные окна проверяются строго.
      const narrow = w.width === 1024;
      const context = await browser.newContext({ baseURL, viewport: { width: w.width, height: w.height } });
      const page = await context.newPage();
      const fake = await startFake(page, baseURL);
      const shopId = seedCabinet(fake, 50);
      // Вторая строка — худший случай: отказ с повтором (подсказка «Проблем») и самая длинная сумма в «Проверке».
      fake.products[1] = {
        ...fake.products[1],
        refusal_reason: "permanent:stock_counted",
        decision_target_price: 9999999,
      };
      await page.goto(`/shops/${shopId}/products?tracked=all`);
      await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();

      const issues = (rowIndex: number, tipIndex: number) =>
        page.evaluate(
          ([i, k, narrowFrame]) => {
            const rows = [...document.querySelectorAll(".table-scroll tbody tr")];
            const trigger = rows[i].querySelectorAll(".tip-trigger")[k];
            const column = (trigger.closest("td") as HTMLTableCellElement).cellIndex;
            const bubble = trigger.nextElementSibling as HTMLElement;
            const b = bubble.getBoundingClientRect();
            const out: string[] = [];
            for (const [j, row] of rows.entries()) {
              if (j < i - 1 || j > i + 1) continue;
              for (const el of row.querySelectorAll("a[href], button, input")) {
                if (el === trigger) continue;
                // Узкая рамка: в соседней строке допустимо закрыть только подсказку того же столбца.
                if (
                  narrowFrame &&
                  j !== i &&
                  el.classList.contains("tip-trigger") &&
                  (el.closest("td") as HTMLTableCellElement).cellIndex === column
                ) {
                  continue;
                }
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top) {
                  out.push(`строка ${i}: пузырь закрывает ${el.tagName} «${el.getAttribute("aria-label") ?? el.textContent}»`);
                }
              }
            }
            const head = document.querySelector(".table-scroll thead")!.getBoundingClientRect();
            if (b.top < head.bottom - 0.5) out.push(`строка ${i}: пузырь выше низа шапки (${b.top} < ${head.bottom})`);
            if (b.left < 0 || b.right > innerWidth || b.bottom > innerHeight) out.push(`строка ${i}: пузырь вне окна`);
            return out;
          },
          [rowIndex, tipIndex, narrow] as const,
        );
      const settle = () =>
        page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

      for (let i = 0; i < 6; i++) {
        const count = await page.locator(".table-scroll tbody tr").nth(i).locator(".tip-trigger").count();
        for (let k = 0; k < count; k++) {
          const trigger = page.locator(".table-scroll tbody tr").nth(i).locator(".tip-trigger").nth(k);
          for (const shifted of [false, true]) {
            // (а) фокус, браузер ставит невидимую кнопку по центру рамки; (б) рамка сдвинута вправо на столбец, фокус снова.
            await trigger.focus();
            if (shifted) {
              await page.locator(".table-scroll").evaluate((el, step) => {
                el.scrollLeft += step;
              }, await trigger.evaluate((el) => el.closest("td")!.getBoundingClientRect().width));
              await trigger.blur();
              await trigger.focus();
            }
            await expect(bubbleOf(trigger)).toBeVisible();
            await settle();
            expect(await issues(i, k), `строка ${i}, подсказка ${k}, сдвиг ${shifted}`).toEqual([]);
            await trigger.blur();
          }
        }
      }
      await context.close();
    });
  }

  test("подсказка закрывается, когда кнопка уходит под закреплённую шапку", async ({ page, baseURL }) => {
    const fake = await startFake(page, baseURL);
    const shopId = seedCabinet(fake, 50);
    await page.goto(`/shops/${shopId}/products`);
    await expect(page.locator(".table-scroll tbody tr").first()).toBeVisible();
    const trigger = page.locator(".table-scroll tbody tr").nth(3).locator(".tip-trigger");
    await trigger.focus();
    await expect(bubbleOf(trigger)).toBeVisible();
    await page.locator(".table-scroll").evaluate((el) => {
      el.scrollTop = el.scrollTop + 4 * 80 + 120;
    });
    await expect(bubbleOf(trigger)).toBeHidden();
  });
});

test("одна строка: рамка не больше таблицы, пустого места нет", async ({ page, baseURL }) => {
  const fake = await startFake(page, baseURL);
  const shopId = seedCabinet(fake, 1);
  await page.goto(`/shops/${shopId}/products`);
  await expect(page.locator(".table-scroll tbody tr")).toHaveCount(1);
  const sizes = await page.evaluate(() => ({
    frame: document.querySelector(".table-scroll")!.getBoundingClientRect().height,
    table: document.querySelector(".table-scroll table")!.getBoundingClientRect().height,
  }));
  expect(sizes.frame).toBeLessThanOrEqual(sizes.table + 4);
});
