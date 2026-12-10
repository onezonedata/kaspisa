"""При выключенной настройке бонусов решения прежние (ADR 0048, Т16б).

Таблица ответов записана с движка до правки этапа 29: 66 входов (11 исходов, обе стратегии,
три опции «при достижении минимальной»). Каждый ответ — (новая цена, причина, цель,
цена конкурента, прижато к рекомендованной, место).
"""

from __future__ import annotations

import pytest

from kaspisa.pricing import (
    Decision,
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
    Unreachable,
    decide_price,
)

ME = "me"
B, M = Strategy.BELOW, Strategy.MATCH
NP, MP, RC = MinReached.NEXT_PLACE, MinReached.MIN_PRICE, MinReached.RECOMMENDED
R = Reason

Answer = tuple[int | None, Reason, int | None, int | None, bool, int | None]
Row = tuple[str, int, list[tuple[str, int]], Strategy, MinReached, bool, Answer]

_UF1290: Answer = (1290, R.UNDERCUT_FIRST, 1290, 1300, False, 1)
_MF1300: Answer = (1300, R.MATCHED_FIRST, 1300, 1300, False, 1)
_MF1000: Answer = (1000, R.MATCHED_FIRST, 1000, 1000, False, 1)
_NOC: Answer = (2000, R.NO_COMPETITORS_RAISED_TO_MAX, 2000, None, False, None)
_UNSEEN: Answer = (None, R.COMPETITORS_UNSEEN, None, None, False, None)
_MISSING: Answer = (None, R.OWN_OFFER_MISSING, None, None, False, None)
_OOB: Answer = (None, R.OUT_OF_BOUNDS, None, None, False, None)
_CAP_B: Answer = (2000, R.UNDERCUT_FIRST, 2000, 2500, True, 1)
_CAP_M: Answer = (2000, R.MATCHED_FIRST, 2000, 2500, True, 1)

_A = [("A", 1300), ("B", 1400), (ME, 1500)]
_B = [("A", 1000), ("B", 1300), (ME, 1500)]
_C = [("A", 900), ("B", 1000), (ME, 1500)]
_D = [("A", 1000), ("B", 1005), (ME, 1500)]
_E = [("A", 1300), (ME, 1299)]
_F = [("A", 1300), (ME, 1000)]

LEGACY: list[Row] = [
    ("конкуренты выше min", 1500, _A, B, NP, False, _UF1290),
    ("конкуренты выше min", 1500, _A, B, MP, False, _UF1290),
    ("конкуренты выше min", 1500, _A, B, RC, False, _UF1290),
    ("конкуренты выше min", 1500, _A, M, NP, False, _MF1300),
    ("конкуренты выше min", 1500, _A, M, MP, False, _MF1300),
    ("конкуренты выше min", 1500, _A, M, RC, False, _MF1300),
    (
        "конкурент достиг min",
        1500,
        _B,
        B,
        NP,
        False,
        (1290, R.UNDERCUT_FIRST, 1290, 1300, False, 2),
    ),
    (
        "конкурент достиг min",
        1500,
        _B,
        B,
        MP,
        False,
        (1000, R.DROPPED_TO_MIN, 1000, 1000, False, None),
    ),
    (
        "конкурент достиг min",
        1500,
        _B,
        B,
        RC,
        False,
        (2000, R.MIN_REACHED_RECOMMENDED, 2000, 1000, False, None),
    ),
    ("конкурент достиг min", 1500, _B, M, NP, False, _MF1000),
    ("конкурент достиг min", 1500, _B, M, MP, False, _MF1000),
    ("конкурент достиг min", 1500, _B, M, RC, False, _MF1000),
    (
        "все достигли min",
        1500,
        _C,
        B,
        NP,
        True,
        (2000, R.ALL_BELOW_MIN_RECOMMENDED, 2000, 900, False, None),
    ),
    ("все достигли min", 1500, _C, B, MP, True, (1000, R.DROPPED_TO_MIN, 1000, 900, False, None)),
    (
        "все достигли min",
        1500,
        _C,
        B,
        RC,
        True,
        (2000, R.MIN_REACHED_RECOMMENDED, 2000, 900, False, None),
    ),
    ("все достигли min", 1500, _C, M, NP, True, (1000, R.MATCHED_FIRST, 1000, 1000, False, 2)),
    ("все достигли min", 1500, _C, M, MP, True, (1000, R.DROPPED_TO_MIN, 1000, 900, False, None)),
    (
        "все достигли min",
        1500,
        _C,
        M,
        RC,
        True,
        (2000, R.MIN_REACHED_RECOMMENDED, 2000, 900, False, None),
    ),
    ("конкурентов нет", 1500, [(ME, 1500)], B, NP, False, _NOC),
    ("конкурентов нет", 1500, [(ME, 1500)], B, MP, False, _NOC),
    ("конкурентов нет", 1500, [(ME, 1500)], B, RC, False, _NOC),
    ("конкурентов нет", 1500, [(ME, 1500)], M, NP, False, _NOC),
    ("конкурентов нет", 1500, [(ME, 1500)], M, MP, False, _NOC),
    ("конкурентов нет", 1500, [(ME, 1500)], M, RC, False, _NOC),
    ("карточка длиннее", 1500, [(ME, 1500)], B, NP, True, _UNSEEN),
    ("карточка длиннее", 1500, [(ME, 1500)], B, MP, True, _UNSEEN),
    ("карточка длиннее", 1500, [(ME, 1500)], B, RC, True, _UNSEEN),
    ("карточка длиннее", 1500, [(ME, 1500)], M, NP, True, _UNSEEN),
    ("карточка длиннее", 1500, [(ME, 1500)], M, MP, True, _UNSEEN),
    ("карточка длиннее", 1500, [(ME, 1500)], M, RC, True, _UNSEEN),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], B, NP, False, _CAP_B),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], B, MP, False, _CAP_B),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], B, RC, False, _CAP_B),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], M, NP, False, _CAP_M),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], M, MP, False, _CAP_M),
    ("цель выше max", 1500, [("A", 2500), (ME, 1500)], M, RC, False, _CAP_M),
    ("цена ниже цели конкурента", 1299, _E, B, NP, False, _UF1290),
    ("цена ниже цели конкурента", 1299, _E, B, MP, False, _UF1290),
    ("цена ниже цели конкурента", 1299, _E, B, RC, False, _UF1290),
    ("цена ниже цели конкурента", 1299, _E, M, NP, False, _MF1300),
    ("цена ниже цели конкурента", 1299, _E, M, MP, False, _MF1300),
    ("цена ниже цели конкурента", 1299, _E, M, RC, False, _MF1300),
    ("своего нет", 1500, [("A", 1300)], B, NP, False, _MISSING),
    ("своего нет", 1500, [("A", 1300)], B, MP, False, _MISSING),
    ("своего нет", 1500, [("A", 1300)], B, RC, False, _MISSING),
    ("своего нет", 1500, [("A", 1300)], M, NP, False, _MISSING),
    ("своего нет", 1500, [("A", 1300)], M, MP, False, _MISSING),
    ("своего нет", 1500, [("A", 1300)], M, RC, False, _MISSING),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], B, NP, False, _OOB),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], B, MP, False, _OOB),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], B, RC, False, _OOB),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], M, NP, False, _OOB),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], M, MP, False, _OOB),
    ("цена вне границ", 900, [("A", 1300), (ME, 900)], M, RC, False, _OOB),
    ("ничья у минимальной", 1500, _D, B, NP, False, (1000, R.UNDERCUT_FIRST, 1000, 1005, False, 2)),
    (
        "ничья у минимальной",
        1500,
        _D,
        B,
        MP,
        False,
        (1000, R.DROPPED_TO_MIN, 1000, 1000, False, None),
    ),
    (
        "ничья у минимальной",
        1500,
        _D,
        B,
        RC,
        False,
        (2000, R.MIN_REACHED_RECOMMENDED, 2000, 1000, False, None),
    ),
    ("ничья у минимальной", 1500, _D, M, NP, False, _MF1000),
    ("ничья у минимальной", 1500, _D, M, MP, False, _MF1000),
    ("ничья у минимальной", 1500, _D, M, RC, False, _MF1000),
    ("цена равна min", 1000, _F, B, NP, False, _UF1290),
    ("цена равна min", 1000, _F, B, MP, False, _UF1290),
    ("цена равна min", 1000, _F, B, RC, False, _UF1290),
    ("цена равна min", 1000, _F, M, NP, False, _MF1300),
    ("цена равна min", 1000, _F, M, MP, False, _MF1300),
    ("цена равна min", 1000, _F, M, RC, False, _MF1300),
]


def _answer(d: Decision) -> Answer:
    return (
        d.new_price,
        d.reason,
        d.target_price,
        d.competitor.price if d.competitor else None,
        d.capped_at_max,
        d.place,
    )


def _settings(strategy: Strategy, option: MinReached, *, bonus: bool | None) -> PricingSettings:
    if bonus is None:  # настройка не передаётся вовсе: умолчание
        return PricingSettings(strategy, option, 1000, 2000, 10, ME)
    return PricingSettings(strategy, option, 1000, 2000, 10, ME, seller_bonus=bonus)


def test_table_size() -> None:
    assert len(LEGACY) == 66


@pytest.mark.parametrize("bonus", [None, False])
@pytest.mark.parametrize(
    ("name", "cur", "offers", "strategy", "option", "unseen", "expected"), LEGACY
)
def test_disabled_setting_gives_old_answers(
    name: str,
    cur: int,
    offers: list[tuple[str, int]],
    strategy: Strategy,
    option: MinReached,
    unseen: bool,
    expected: Answer,
    bonus: bool | None,
) -> None:
    s = _settings(strategy, option, bonus=bonus)
    d = decide_price(cur, [Offer(m, p) for m, p in offers], s, more_offers_unseen=unseen)
    assert _answer(d) == expected, name
    assert d.unreachable == ()


@pytest.mark.parametrize(
    ("name", "cur", "offers", "strategy", "option", "unseen", "expected"), LEGACY
)
def test_disabled_setting_ignores_new_inputs(
    name: str,
    cur: int,
    offers: list[tuple[str, int]],
    strategy: Strategy,
    option: MinReached,
    unseen: bool,
    expected: Answer,
) -> None:
    """Метки, «в борьбе» и «ждём карточку» при выключенной настройке не влияют на ответ."""
    s = _settings(strategy, option, bonus=False)
    d = decide_price(
        cur,
        [Offer(m, p) for m, p in offers],
        s,
        more_offers_unseen=unseen,
        unreachable=[Unreachable("A", 5000, 900), Unreachable("B", 1400, 1000)],
        bonus_engaged=True,
        card_settling=True,
    )
    assert _answer(d) == expected, name
    assert d.unreachable == ()
