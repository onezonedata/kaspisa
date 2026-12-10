"""Примеры по правилам расчёта цены (ADR 0043, таблица сценариев этапа 27).

Общие настройки: мин 1 000, рек 2 000, шаг 10, текущая цена 1 500, свой магазин `me`
есть среди предложений. Конкуренты A, B, C… — в порядке Kaspi.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

import kaspisa.pricing as pricing
from kaspisa.pricing import (
    NO_CHANGE_REASONS,
    Decision,
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
    decide_price,
)

ME = "me"
BELOW = Strategy.BELOW
MATCH = Strategy.MATCH
NEXT = MinReached.NEXT_PLACE
MIN = MinReached.MIN_PRICE
REC = MinReached.RECOMMENDED


def settings(**kw: object) -> PricingSettings:
    base: dict[str, object] = {
        "strategy": BELOW,
        "min_reached": NEXT,
        "min_price": 1000,
        "max_price": 2000,
        "step": 10,
        "own_merchant_id": ME,
    }
    base.update(kw)
    return PricingSettings(**base)  # type: ignore[arg-type]


def offers(*prices: int, own: bool = True) -> list[Offer]:
    """Конкуренты A, B, C… по порядку; свой магазин — последним."""
    result = [Offer(chr(ord("A") + i), p) for i, p in enumerate(prices)]
    if own:
        result.append(Offer(ME, 1500))
    return result


def outcome(
    d: Decision,
) -> tuple[int | None, Reason, int | None, str | None, bool, int | None]:
    comp = d.competitor.merchant_id if d.competitor else None
    return (d.new_price, d.reason, d.target_price, comp, d.capped_at_max, d.place)


def run(
    prices: tuple[int, ...],
    *,
    current: int = 1500,
    own: bool = True,
    unseen: bool = False,
    **kw: object,
) -> Decision:
    all_offers = offers(*prices, own=own)
    return decide_price(current, all_offers, settings(**kw), more_offers_unseen=unseen)


# --- Защиты ---


def test_t1_own_offer_missing() -> None:
    for strategy in Strategy:
        d = run((1400,), own=False, strategy=strategy)
        assert outcome(d) == (None, Reason.OWN_OFFER_MISSING, None, None, False, None)


@pytest.mark.parametrize("current", [900, 2100])
@pytest.mark.parametrize("strategy", list(Strategy))
def test_t2_out_of_bounds(current: int, strategy: Strategy) -> None:
    d = run((1400,), current=current, strategy=strategy)
    assert outcome(d) == (None, Reason.OUT_OF_BOUNDS, None, None, False, None)


def test_own_missing_checked_before_out_of_bounds() -> None:
    d = run((1400,), current=900, own=False)
    assert d.reason is Reason.OWN_OFFER_MISSING


# --- Конкурентов нет ---


@pytest.mark.parametrize("strategy", list(Strategy))
@pytest.mark.parametrize("option", list(MinReached))
def test_t3_no_competitors_sets_recommended(strategy: Strategy, option: MinReached) -> None:
    d = run((), strategy=strategy, min_reached=option)
    assert outcome(d) == (2000, Reason.NO_COMPETITORS_RAISED_TO_MAX, 2000, None, False, None)


def test_t4_no_competitors_but_more_unseen() -> None:
    d = run((), unseen=True)
    assert outcome(d) == (None, Reason.COMPETITORS_UNSEEN, None, None, False, None)


def test_t5_no_competitors_current_is_recommended() -> None:
    d = run((), current=2000)
    assert outcome(d) == (None, Reason.ALREADY_AT_TARGET, 2000, None, False, None)


# --- «Ниже конкурента» ---


def test_t6_below_undercuts_by_step() -> None:
    assert outcome(run((1400,))) == (1390, Reason.UNDERCUT_FIRST, 1390, "A", False, 1)


@pytest.mark.parametrize("option", list(MinReached))
def test_t7_below_competitor_just_above_min_gets_min(option: MinReached) -> None:
    # Конкурент 1 005 выше минимальной: опция не срабатывает, ставится минимальная.
    d = run((1005,), min_reached=option)
    assert outcome(d) == (1000, Reason.UNDERCUT_FIRST, 1000, "A", False, 1)


def test_t8_below_competitor_exactly_at_min_is_skipped() -> None:
    d = run((1000, 1300))
    assert outcome(d) == (1290, Reason.UNDERCUT_FIRST, 1290, "B", False, 2)


def test_t9_below_skips_several() -> None:
    d = run((900, 1000, 1300))
    assert outcome(d) == (1290, Reason.UNDERCUT_FIRST, 1290, "C", False, 3)


def test_t10_below_all_reached_min_recommended() -> None:
    d = run((900, 950))
    assert outcome(d) == (2000, Reason.ALL_BELOW_MIN_RECOMMENDED, 2000, "A", False, None)


def test_t11_below_min_price_option() -> None:
    d = run((900, 1300), min_reached=MIN)
    assert outcome(d) == (1000, Reason.DROPPED_TO_MIN, 1000, "A", False, None)


def test_t12_below_min_price_option_already_at_min() -> None:
    d = run((1000,), current=1000, min_reached=MIN)
    assert outcome(d) == (None, Reason.AT_MIN_PRICE, 1000, "A", False, None)


def test_t13_below_recommended_option() -> None:
    d = run((1000, 1300), min_reached=REC)
    assert outcome(d) == (2000, Reason.MIN_REACHED_RECOMMENDED, 2000, "A", False, None)


# --- «Равняться на конкурента» ---


def test_t14_match_equals_competitor() -> None:
    d = run((1400,), strategy=MATCH)
    assert outcome(d) == (1400, Reason.MATCHED_FIRST, 1400, "A", False, 1)


@pytest.mark.parametrize("option", list(MinReached))
def test_t15_match_competitor_exactly_at_min_is_matched(option: MinReached) -> None:
    d = run((1000,), strategy=MATCH, min_reached=option)
    assert outcome(d) == (1000, Reason.MATCHED_FIRST, 1000, "A", False, 1)


def test_t16_match_skips_competitor_below_min() -> None:
    d = run((900, 1300), strategy=MATCH)
    assert outcome(d) == (1300, Reason.MATCHED_FIRST, 1300, "B", False, 2)


def test_t17_match_all_below_min_by_option() -> None:
    assert outcome(run((900,), strategy=MATCH, min_reached=NEXT)) == (
        2000,
        Reason.ALL_BELOW_MIN_RECOMMENDED,
        2000,
        "A",
        False,
        None,
    )
    assert outcome(run((900,), strategy=MATCH, min_reached=MIN)) == (
        1000,
        Reason.DROPPED_TO_MIN,
        1000,
        "A",
        False,
        None,
    )
    assert outcome(run((900,), strategy=MATCH, min_reached=REC)) == (
        2000,
        Reason.MIN_REACHED_RECOMMENDED,
        2000,
        "A",
        False,
        None,
    )


# --- Рекомендованная цена как потолок ---


def test_t18_capped_at_recommended() -> None:
    assert outcome(run((2500,))) == (2000, Reason.UNDERCUT_FIRST, 2000, "A", True, 1)
    assert outcome(run((2500,), strategy=MATCH)) == (2000, Reason.MATCHED_FIRST, 2000, "A", True, 1)
    # raw = 2 000 равен рекомендованной: не «ограничено».
    assert outcome(run((2010,))) == (2000, Reason.UNDERCUT_FIRST, 2000, "A", False, 1)


# --- Прочее ---


def test_t19_equal_prices() -> None:
    assert outcome(run((900, 900, 1300))) == (1290, Reason.UNDERCUT_FIRST, 1290, "C", False, 3)
    assert outcome(run((1300, 1300), strategy=MATCH)) == (
        1300,
        Reason.MATCHED_FIRST,
        1300,
        "A",
        False,
        1,
    )


def test_t20_already_at_target() -> None:
    d = run((1510,))
    assert outcome(d) == (None, Reason.ALREADY_AT_TARGET, 1500, "A", False, 1)


@pytest.mark.parametrize("step", [1, 500])
def test_t21_match_ignores_step(step: int) -> None:
    d = run((1400,), strategy=MATCH, step=step)
    assert outcome(d) == (1400, Reason.MATCHED_FIRST, 1400, "A", False, 1)


def test_t22_raise_without_switches() -> None:
    d = run((900, 1800), current=1200)
    assert outcome(d) == (1790, Reason.UNDERCUT_FIRST, 1790, "B", False, 2)


def test_t23_all_read_competitors_below_min_even_if_more_unseen() -> None:
    d = run((900, 950), unseen=True)
    assert outcome(d) == (2000, Reason.ALL_BELOW_MIN_RECOMMENDED, 2000, "A", False, None)


def test_t24_steady_state_keeps_place() -> None:
    d = run((1000, 1300), current=1290)
    assert outcome(d) == (None, Reason.ALREADY_AT_TARGET, 1290, "B", False, 2)


def test_t25_tie_with_skipped_competitor_place_ignores_ties() -> None:
    d = run((1000, 1005))
    assert outcome(d) == (1000, Reason.UNDERCUT_FIRST, 1000, "B", False, 2)


def test_t26_invalid_input_raises() -> None:
    with pytest.raises(ValueError):
        decide_price(1500, offers(1400), settings(min_price=1000, max_price=999))
    with pytest.raises(ValueError):
        decide_price(1500, offers(1400), settings(step=0))
    with pytest.raises(ValueError):
        decide_price(0, offers(1400), settings())
    with pytest.raises(ValueError):
        decide_price(1500, [Offer("A", 0), Offer(ME, 1500)], settings())
    with pytest.raises(ValueError):
        decide_price(1500, offers(1400), settings(min_price=0))


# --- Типы ---


def test_no_change_reasons_closed_list() -> None:
    expected = {
        Reason.OWN_OFFER_MISSING,
        Reason.OUT_OF_BOUNDS,
        Reason.COMPETITORS_UNSEEN,
        Reason.AT_MIN_PRICE,
        Reason.ALREADY_AT_TARGET,
        Reason.BOUNDS_MISSING,
        Reason.BONUS_CARD_STALE,  # ADR 0048
        Reason.BONUS_PROBE_PAUSED,
    }
    assert expected == NO_CHANGE_REASONS


def test_removed_reasons_and_strategies_are_gone() -> None:
    names = {r.name for r in Reason}
    for gone in ("HELD_SECOND", "NO_COMPETITORS_RAISE_OFF", "RAISE_DISABLED", "DECREASE_DISABLED"):
        assert gone not in names
    assert {s.value for s in Strategy} == {"below", "match"}
    assert {m.value for m in MinReached} == {"next_place", "min_price", "recommended"}


def test_settings_have_no_switches() -> None:
    fields = {f.name for f in dataclasses.fields(PricingSettings)}
    assert fields == {
        "strategy",
        "min_reached",
        "min_price",
        "max_price",
        "step",
        "own_merchant_id",
        "seller_bonus",  # ADR 0048: единственный переключатель, по умолчанию выключен
    }
    assert (
        PricingSettings(Strategy.BELOW, MinReached.NEXT_PLACE, 1, 2, 1, "me").seller_bonus is False
    )


def test_decision_is_frozen_with_defaults() -> None:
    d = Decision(None, Reason.OWN_OFFER_MISSING)
    assert (d.target_price, d.competitor, d.capped_at_max, d.place) == (None, None, False, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.new_price = 1  # type: ignore[misc]


def test_package_exports() -> None:
    exported: Any = pricing
    for name in ("MinReached", "Strategy", "Decision", "decide_price"):
        assert hasattr(exported, name)
