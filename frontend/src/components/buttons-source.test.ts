// @vitest-environment node
// Т18. Каждая кнопка в разметке получает класс вида (ADR 0059): без него она потеряла бы вид,
// потому что общего правила на голый `button` для основной или обычной кнопки больше нет.
import { readdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));

/** Классы, которым разрешено стоять на кнопке без `btn`. */
const OWN_LOOK = ["btn", "side-btn", "topbar-btn", "eye-toggle", "tip-trigger"];

/** Отправка без основной кнопки: явное исключение с подписью по тексту в теге. */
const SUBMIT_EXCEPTIONS = [{ file: "ProductsTable.tsx", marker: "t.ui.searchAction" }];

interface Tag {
  file: string;
  text: string;
  /** Тег вместе с содержимым до закрывающего тега: по нему опознаётся исключение. */
  full: string;
  line: number;
}

/** Открывающие теги `<button` и `<BusyButton`: конец тега — `>` вне фигурных скобок. */
function openingTags(file: string, source: string): Tag[] {
  const tags: Tag[] = [];
  for (const m of source.matchAll(/<(button|BusyButton)(?=[\s>/])/g)) {
    let depth = 0;
    let end = m.index!;
    for (let i = m.index!; i < source.length; i++) {
      const ch = source[i];
      if (ch === "{") depth++;
      else if (ch === "}") depth--;
      else if (ch === ">" && depth === 0) {
        end = i;
        break;
      }
    }
    // Тег, в который пробрасываются чужие свойства, свой вид не задаёт (BusyButton).
    const text = source.slice(m.index!, end + 1);
    if (text.includes("{...rest}")) continue;
    const close = source.indexOf(`</${m[1]}>`, end);
    tags.push({
      file,
      text,
      full: source.slice(m.index!, close === -1 ? end + 1 : close),
      line: source.slice(0, m.index!).split("\n").length,
    });
  }
  return tags;
}

function classNames(tag: Tag): string[] {
  const m = tag.text.match(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{"([^"]*)"\})/);
  return (m?.[1] ?? m?.[2] ?? m?.[3] ?? "").split(/\s+/).filter(Boolean);
}

const files = readdirSync(here).filter((f) => f.endsWith(".tsx") && !f.endsWith(".test.tsx"));
const tags = files.flatMap((f) => openingTags(f, readFileSync(resolve(here, f), "utf8")));

describe("Т18. Классы кнопок в исходниках", () => {
  it("находит кнопки (проверка не пуста)", () => {
    expect(tags.length).toBeGreaterThan(30);
  });

  it("у каждой кнопки есть класс вида", () => {
    const bare = tags
      .filter((tag) => !classNames(tag).some((c) => OWN_LOOK.includes(c)))
      .map((tag) => `${tag.file}:${tag.line}`);
    expect(bare).toEqual([]);
  });

  it("каждая отправка формы — основная кнопка, кроме явных исключений", () => {
    const wrong = tags
      .filter((tag) => /type="submit"/.test(tag.text))
      .filter((tag) => !classNames(tag).includes("btn-primary"))
      .filter(
        (tag) =>
          !SUBMIT_EXCEPTIONS.some((e) => e.file === tag.file && tag.full.includes(e.marker)),
      )
      .map((tag) => `${tag.file}:${tag.line}`);
    expect(wrong).toEqual([]);
  });
});
