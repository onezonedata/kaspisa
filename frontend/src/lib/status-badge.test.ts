import { describe, expect, it } from "vitest";

import { BADGE_LOOK, pendingStatus, resultStatus, type BadgeStatus } from "./status-badge";

const CHECK_TONES = ["first", "pending", "nobounds", "notsent", "problem", "neutral"] as const;

const group = (prefix: string) =>
  (Object.keys(BADGE_LOOK) as BadgeStatus[]).filter((s) => s.startsWith(prefix));

describe("Т3. Таблица плашек", () => {
  it("ровно 15 состояний (5 + 6 + 4), у каждого есть тон и фигура", () => {
    const all = Object.entries(BADGE_LOOK);
    expect(all).toHaveLength(15);
    for (const [, look] of all) {
      expect(look.tone).toBeTruthy();
      expect(look.shape).toBeTruthy();
    }
  });

  it.each(["write-", "check-", "mode-"])("внутри группы %s фигуры различны", (prefix) => {
    const shapes = group(prefix).map((s) => BADGE_LOOK[s].shape);
    expect(new Set(shapes).size).toBe(shapes.length);
  });

  it("режим: выключен — чёрточка, проверка без записи — кольцо, работает — круг", () => {
    expect(BADGE_LOOK["mode-off"].shape).toBe("dash");
    expect(BADGE_LOOK["mode-dry_run"].shape).toBe("ring");
    expect(BADGE_LOOK["mode-live"].shape).toBe("disc");
    expect(Object.keys(BADGE_LOOK)).not.toContain("mode-halted");
  });

  it("для каждого тона проверки есть состояние check-*", () => {
    for (const tone of CHECK_TONES) expect(BADGE_LOOK).toHaveProperty(`check-${tone}`);
  });
});

describe("Т4. resultStatus", () => {
  it.each([
    ["applied", "applied"],
    ["unconfirmed", "unconfirmed"],
    ["failed", "failed"],
    ["dry_run", "skipped"],
    ["no_change", "skipped"],
    ["weird", "skipped"],
  ])("%s → %s", (code, status) => {
    expect(resultStatus(code)).toBe(status);
  });
});

describe("Т5. pendingStatus", () => {
  it.each([
    ["sending", "pending"],
    ["receipt", "pending"],
    ["unknown", "pending"],
    ["weird", "pending"],
    ["confirmed", "applied"],
    ["expired", "unconfirmed"],
  ])("%s → %s", (code, status) => {
    expect(pendingStatus(code)).toBe(status);
  });
});
