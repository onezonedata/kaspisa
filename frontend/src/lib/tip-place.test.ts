import { describe, expect, it } from "vitest";

import { freeStrips, inBand, nearX, pickStrip, sideBand, stripX } from "./tip-place";

describe("tip-place: пояса по высоте (Дельта 2)", () => {
  it("Т46. inBand: элементы, пересекающие пояс по высоте", () => {
    const A = { left: 320, right: 344, top: 300, bottom: 324 };
    const B = { left: 900, right: 1000, top: 360, bottom: 384 };
    const C = { left: 500, right: 520, top: 324, bottom: 340 };
    const D = { left: 600, right: 600, top: 330, bottom: 340 };
    expect(inBand([A, B, C, D], { top: 324, bottom: 360 })).toEqual([{ left: 500, right: 520 }]);
    expect(inBand([A, B, C, D], { top: 323, bottom: 361 })).toEqual([
      { left: 320, right: 344 },
      { left: 900, right: 1000 },
      { left: 500, right: 520 },
    ]);
    expect(inBand([], { top: 0, bottom: 100 })).toEqual([]);
  });

  it("Т47. sideBand: верх по кнопке, не выше шапки и не ниже окна", () => {
    expect(sideBand(300, 60, 90, 792)).toEqual({ top: 300, bottom: 360 });
    expect(sideBand(120, 60, 140, 792)).toEqual({ top: 140, bottom: 200 });
    expect(sideBand(760, 80, 90, 792)).toEqual({ top: 712, bottom: 792 });
    expect(sideBand(100, 800, 90, 792)).toEqual({ top: 90, bottom: 890 });
  });

  it("Т48. pickStrip с полосой поверх кнопки и nearX", () => {
    expect(
      pickStrip(
        [
          { left: 8, right: 314 },
          { left: 350, right: 1192 },
        ],
        { left: 700, right: 880 },
        200,
      ),
    ).toEqual({ strip: { left: 350, right: 1192 }, side: "right" });
    expect(
      pickStrip(
        [
          { left: 100, right: 400 },
          { left: 1080, right: 1380 },
        ],
        { left: 600, right: 880 },
        200,
      ),
    ).toEqual({ strip: { left: 100, right: 400 }, side: "left" });
    expect(nearX({ left: 350, right: 1192 }, { left: 700, right: 880 }, 300)).toEqual({ left: 700, width: 300 });
    expect(nearX({ left: 350, right: 1192 }, { left: 1000, right: 1100 }, 300)).toEqual({ left: 892, width: 300 });
    expect(nearX({ left: 350, right: 594 }, { left: 700, right: 880 }, 300)).toEqual({ left: 350, width: 244 });
    expect(nearX({ left: 8, right: 894 }, { left: 700, right: 880 }, 300)).toEqual({ left: 594, width: 300 });
  });
});

describe("tip-place: выбор полосы для пузыря", () => {
  it("Т9. полоса слева от кнопки", () => {
    const strips = freeStrips(
      { left: 300, right: 1200 },
      [
        { left: 320, right: 344 },
        { left: 700, right: 880 },
        { left: 900, right: 1000 },
      ],
      6,
    );
    expect(strips).toEqual([
      { left: 300, right: 314 },
      { left: 350, right: 694 },
      { left: 886, right: 894 },
      { left: 1006, right: 1200 },
    ]);
    const pick = pickStrip(strips, { left: 700, right: 880 }, 200);
    expect(pick).toEqual({ strip: { left: 350, right: 694 }, side: "left" });
    expect(stripX(pick!, 300)).toEqual({ left: 394, width: 300 });
  });

  it("Т10. полоса справа от кнопки и её отсутствие", () => {
    const blocked = [
      { left: 310, right: 330 },
      { left: 520, right: 700 },
      { left: 720, right: 820 },
    ];
    const strips = freeStrips({ left: 300, right: 1200 }, blocked, 6);
    expect(strips).toEqual([
      { left: 300, right: 304 },
      { left: 336, right: 514 },
      { left: 706, right: 714 },
      { left: 826, right: 1200 },
    ]);
    const pick = pickStrip(strips, { left: 520, right: 700 }, 200);
    expect(pick).toEqual({ strip: { left: 826, right: 1200 }, side: "right" });
    expect(stripX(pick!, 300)).toEqual({ left: 826, width: 300 });

    const narrow = freeStrips({ left: 300, right: 1000 }, blocked, 6);
    expect(narrow.at(-1)).toEqual({ left: 826, right: 1000 });
    expect(pickStrip(narrow, { left: 520, right: 700 }, 200)).toBeNull();
  });

  it("Т11. сужение, равное расстояние, пустой набор и блок шире области", () => {
    const strips = freeStrips(
      { left: 300, right: 1200 },
      [
        { left: 310, right: 330 },
        { left: 560, right: 740 },
      ],
      6,
    );
    expect(strips).toEqual([
      { left: 300, right: 304 },
      { left: 336, right: 554 },
      { left: 746, right: 1200 },
    ]);
    // Расстояния до обеих полос равны 6: берётся левая.
    const pick = pickStrip(strips, { left: 560, right: 740 }, 200);
    expect(pick).toEqual({ strip: { left: 336, right: 554 }, side: "left" });
    expect(stripX(pick!, 300)).toEqual({ left: 336, width: 218 });

    expect(freeStrips({ left: 0, right: 100 }, [], 6)).toEqual([{ left: 0, right: 100 }]);
    expect(freeStrips({ left: 10, right: 100 }, [{ left: 0, right: 200 }], 6)).toEqual([]);
  });

  it("вплотную стоящие блоки не оставляют полосы нулевой ширины", () => {
    expect(
      freeStrips({ left: 0, right: 100 }, [{ left: 10, right: 20 }, { left: 20, right: 30 }], 0),
    ).toEqual([
      { left: 0, right: 10 },
      { left: 30, right: 100 },
    ]);
  });

  it("pickStrip: полоса ровно в минимальную ширину подходит, на пиксель уже — нет", () => {
    const trigger = { left: 300, right: 320 };
    expect(pickStrip([{ left: 0, right: 200 }], trigger, 200)).toEqual({
      strip: { left: 0, right: 200 },
      side: "left",
    });
    expect(pickStrip([{ left: 0, right: 199 }], trigger, 200)).toBeNull();
  });

  it("pickStrip: полоса, кончающаяся у левого края кнопки, — слева; начинающаяся у правого — справа", () => {
    const trigger = { left: 100, right: 120 };
    expect(pickStrip([{ left: 0, right: 100 }], trigger, 50)?.side).toBe("left");
    expect(pickStrip([{ left: 120, right: 220 }], trigger, 50)?.side).toBe("right");
    // Полоса над или под кнопкой перекрывает её по X: расстояние 0, сторона — правая.
    expect(pickStrip([{ left: 90, right: 200 }], trigger, 50)?.side).toBe("right");
  });

  it("перекрывающиеся блоки не дают лишних полос, порядок слева направо", () => {
    const strips = freeStrips(
      { left: 0, right: 100 },
      [
        { left: 60, right: 70 },
        { left: 20, right: 40 },
        { left: 30, right: 50 },
      ],
      0,
    );
    expect(strips).toEqual([
      { left: 0, right: 20 },
      { left: 50, right: 60 },
      { left: 70, right: 100 },
    ]);
  });
});
