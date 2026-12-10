"""Правило бонусов продавца в движке цен (ADR 0048): случаи 1-5 таблицы этапа 29.

Общая страница: K (цена 1220, у него бонус), свой магазин, GOLD 1219 — порядок Kaspi.
Минимальная 1100, рекомендованная 2000, шаг 1, если не сказано иное.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from kaspisa.pricing import (
    NO_CHANGE_REASONS,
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
BELOW, MATCH = Strategy.BELOW, Strategy.MATCH
NEXT_PLACE, MIN_PRICE, RECOMMENDED = (
    MinReached.NEXT_PLACE,
    MinReached.MIN_PRICE,
    MinReached.RECOMMENDED,
)
K1220_MARK = Unreachable("K", 1220, 1100)


def settings(
    strategy: Strategy = BELOW,
    option: MinReached = NEXT_PLACE,
    *,
    lo: int = 1100,
    hi: int = 2000,
    step: int = 1,
    bonus: bool = True,
) -> PricingSettings:
    return PricingSettings(strategy, option, lo, hi, step, ME, seller_bonus=bonus)


def page(*rows: tuple[str, int]) -> list[Offer]:
    return [Offer(m, p) for m, p in rows]


def k_above(own: int) -> list[Offer]:
    """K выше нас в порядке Kaspi, GOLD ниже."""
    return page(("K", 1220), (ME, own), ("GOLD", 1219))


def decide(cur: int, offers: list[Offer], s: PricingSettings, **kw: object) -> Decision:
    return decide_price(cur, offers, s, **kw)  # type: ignore[arg-type]


# --- случай 1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("strategy", "cur", "expected"),
    [(BELOW, 1218, 1217), (MATCH, 1219, 1218)],
)
def test_case1_steps_down_for_both_strategies(strategy: Strategy, cur: int, expected: int) -> None:
    d = decide(cur, k_above(cur), settings(strategy))
    assert d.new_price == expected
    assert d.reason is Reason.BONUS_STEP_DOWN
    assert d.target_price == expected
    assert d.competitor == Offer("K", 1220)
    assert d.place is None
    assert d.unreachable == ()


@pytest.mark.parametrize("option", list(MinReached))
def test_case1_same_for_every_option(option: MinReached) -> None:
    d = decide(1218, k_above(1218), settings(BELOW, option))
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)


def test_case1_uses_shop_step() -> None:
    d = decide(1218, k_above(1218), settings(step=5))
    assert d.new_price == 1213


def test_case1_clamped_to_min_price() -> None:
    d = decide(1103, k_above(1103), settings(step=5))
    assert (d.new_price, d.reason) == (1100, Reason.BONUS_STEP_DOWN)


def test_case1_ordinary_target_below_step_is_ordinary_decision() -> None:
    """Обычная цель ниже шага: ставится она, с обычной причиной."""
    offers = page(("K", 1400), (ME, 1300), ("GOLD", 1219))
    d = decide(1300, offers, settings())
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)
    assert d.place == 1


def test_case1_seller_with_equal_price_is_not_a_blocker() -> None:
    offers = page(("K", 1219), (ME, 1219), ("GOLD", 1300))
    d = decide(1219, offers, settings(MATCH))
    assert (d.new_price, d.reason) == (None, Reason.ALREADY_AT_TARGET)


def test_case1_seller_above_with_lower_price_is_not_a_blocker() -> None:
    offers = page(("K", 1200), (ME, 1218), ("GOLD", 1219))
    d = decide(1218, offers, settings())
    assert d.reason is not Reason.BONUS_STEP_DOWN
    assert d.new_price == 1199  # обычный расчёт: K дешевле всех, цена K минус шаг


def test_case1_first_blocker_in_kaspi_order_is_competitor() -> None:
    offers = page(("K2", 1300), ("K", 1220), (ME, 1218), ("GOLD", 1219))
    d = decide(1218, offers, settings())
    assert d.competitor == Offer("K2", 1300)


# --- случай 2 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", [BELOW, MATCH])
def test_case2_holds_min_price(strategy: Strategy) -> None:
    d = decide(1100, k_above(1100), settings(strategy, MIN_PRICE))
    assert d.new_price is None
    assert d.reason is Reason.AT_MIN_PRICE
    assert d.target_price == 1100
    assert d.competitor == Offer("K", 1220)
    assert d.place is None


# --- случай 3 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", [BELOW, MATCH])
def test_case3_sets_recommended(strategy: Strategy) -> None:
    d = decide(1100, k_above(1100), settings(strategy, RECOMMENDED))
    assert d.new_price == 2000
    assert d.reason is Reason.BONUS_RECOMMENDED
    assert d.target_price == 2000
    assert d.competitor == Offer("K", 1220)


def test_case3_min_equals_max_does_not_change() -> None:
    d = decide(1100, k_above(1100), settings(BELOW, RECOMMENDED, lo=1100, hi=1100))
    assert (d.new_price, d.reason) == (None, Reason.ALREADY_AT_TARGET)


def test_case3_after_recommended_price_falls_straight_to_ordinary_target() -> None:
    """Н5: с рекомендованной цена сразу падает до обычной цели, а не по шагу."""
    d = decide(2000, k_above(2000), settings(BELOW, RECOMMENDED))
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


# --- случай 4 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("strategy", "expected"), [(BELOW, 1218), (MATCH, 1219)])
def test_case4_marks_blocker_and_prices_by_next_seller(strategy: Strategy, expected: int) -> None:
    d = decide(1100, k_above(1100), settings(strategy, NEXT_PLACE))
    assert d.new_price == expected
    assert d.reason is Reason.BONUS_NEXT_PLACE
    assert d.competitor == Offer("GOLD", 1219)
    assert d.place is None
    assert d.unreachable == (K1220_MARK,)


def test_case4_all_other_competitors_unreachable_goes_to_recommended() -> None:
    offers = page(("K", 1220), (ME, 1100), ("LOW", 1050))
    d = decide(1100, offers, settings(BELOW, NEXT_PLACE))
    assert (d.new_price, d.reason) == (2000, Reason.BONUS_NEXT_PLACE)
    assert d.unreachable == (K1220_MARK,)


def test_case4_marks_every_blocker() -> None:
    offers = page(("K", 1220), ("K2", 1250), (ME, 1100), ("GOLD", 1219))
    d = decide(1100, offers, settings(BELOW, NEXT_PLACE))
    assert d.unreachable == (K1220_MARK, Unreachable("K2", 1250, 1100))
    assert d.competitor == Offer("GOLD", 1219)


def test_case4_marked_seller_keeps_price_without_loop() -> None:
    """С меткой цена 1218 остаётся: обычная цель по GOLD, снижения из-за K нет."""
    d = decide(1218, k_above(1218), settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert (d.new_price, d.reason) == (None, Reason.ALREADY_AT_TARGET)
    assert d.place is None
    assert d.unreachable == (K1220_MARK,)


def test_case4_without_mark_would_loop() -> None:
    """Без метки то же состояние снижает цену: это и есть круг, который метка запрещает."""
    d = decide(1218, k_above(1218), settings(BELOW, NEXT_PLACE))
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)


def test_case4_mark_changes_price_with_reason_next_place() -> None:
    """GOLD поднял цену: одним шагом к новой обычной цели."""
    offers = page(("K", 1220), (ME, 1218), ("GOLD", 1300))
    d = decide(1218, offers, settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert (d.new_price, d.reason) == (1299, Reason.BONUS_NEXT_PLACE)
    assert d.unreachable == (K1220_MARK,)


@pytest.mark.parametrize("k_price", [1219, 1200, 1220])
def test_mark_valid_while_price_not_above_marked(k_price: int) -> None:
    offers = page(("K", k_price), (ME, 1218), ("GOLD", 1219))
    d = decide(1218, offers, settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert d.new_price is None
    assert d.unreachable == (K1220_MARK,)


def test_mark_dropped_when_seller_raised_price() -> None:
    offers = page(("K", 1225), (ME, 1218), ("GOLD", 1219))
    d = decide(1218, offers, settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)
    assert d.unreachable == ()


def test_mark_dropped_when_seller_below_us() -> None:
    offers = page((ME, 1218), ("K", 1220), ("GOLD", 1219))
    d = decide(1218, offers, settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert d.unreachable == ()
    assert d.new_price is None  # K ниже нас, блокеров нет: обычный расчёт по GOLD


def test_mark_dropped_when_seller_left_the_page() -> None:
    offers = page((ME, 1218), ("GOLD", 1219))
    d = decide(1218, offers, settings(BELOW, NEXT_PLACE), unreachable=[K1220_MARK])
    assert d.unreachable == ()


def test_mark_dropped_when_min_price_lowered() -> None:
    d = decide(1218, k_above(1218), settings(BELOW, NEXT_PLACE, lo=1050), unreachable=[K1220_MARK])
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)
    assert d.unreachable == ()


def test_mark_kept_when_min_price_raised() -> None:
    d = decide(1218, k_above(1218), settings(BELOW, NEXT_PLACE, lo=1150), unreachable=[K1220_MARK])
    assert d.new_price is None
    assert d.unreachable == (K1220_MARK,)


@pytest.mark.parametrize("option", [MIN_PRICE, RECOMMENDED])
def test_mark_dropped_when_option_changed(option: MinReached) -> None:
    d = decide(1218, k_above(1218), settings(BELOW, option), unreachable=[K1220_MARK])
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)
    assert d.unreachable == ()


def test_duplicate_marks_of_one_seller_collapse() -> None:
    marks = [K1220_MARK, Unreachable("K", 1220, 1100)]
    d = decide(1218, k_above(1218), settings(BELOW, NEXT_PLACE), unreachable=marks)
    assert d.unreachable == (K1220_MARK,)


def test_marks_dropped_when_setting_disabled() -> None:
    d = decide(
        1218, k_above(1218), settings(BELOW, NEXT_PLACE, bonus=False), unreachable=[K1220_MARK]
    )
    assert d.unreachable == ()


# --- случай 5 ---------------------------------------------------------------------------------


def test_case5_probe_up_one_step() -> None:
    offers = page((ME, 1110), ("GOLD", 1219), ("K", 1220))
    d = decide(1110, offers, settings(BELOW), bonus_engaged=True)
    assert d.new_price == 1111
    assert d.reason is Reason.BONUS_PROBE_UP
    assert d.target_price == 1111
    assert d.competitor == Offer("GOLD", 1219)
    assert d.place is None


def test_case5_probe_up_match() -> None:
    offers = page((ME, 1110), ("GOLD", 1219), ("K", 1220))
    d = decide(1110, offers, settings(MATCH), bonus_engaged=True)
    assert (d.new_price, d.reason) == (1111, Reason.BONUS_PROBE_UP)


def test_case5_uses_shop_step() -> None:
    offers = page((ME, 1110), ("GOLD", 1219), ("K", 1220))
    d = decide(1110, offers, settings(step=7), bonus_engaged=True)
    assert d.new_price == 1117


def test_case5_last_step_is_ordinary_decision() -> None:
    offers = page((ME, 1217), ("GOLD", 1219), ("K", 1220))
    d = decide(1217, offers, settings(), bonus_engaged=True)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


def test_case5_at_target_holds() -> None:
    offers = page((ME, 1218), ("GOLD", 1219), ("K", 1220))
    d = decide(1218, offers, settings(), bonus_engaged=True)
    assert (d.new_price, d.reason) == (None, Reason.ALREADY_AT_TARGET)


def test_case5_above_target_goes_down_to_it() -> None:
    offers = page((ME, 1300), ("GOLD", 1219), ("K", 1220))
    d = decide(1300, offers, settings(), bonus_engaged=True)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


def test_case5_no_competitors_probe_stays_below_recommended() -> None:
    d = decide(1500, page((ME, 1500)), settings(), bonus_engaged=True)
    assert (d.new_price, d.reason) == (1501, Reason.BONUS_PROBE_UP)
    d = decide(2000, page((ME, 2000)), settings(), bonus_engaged=True)
    assert d.new_price is None


def test_case5_probe_never_above_recommended() -> None:
    offers = page((ME, 1999), ("A", 5000))
    d = decide(1999, offers, settings(step=10), bonus_engaged=True)
    assert d.new_price == 2000


def test_not_engaged_product_goes_straight_to_target() -> None:
    offers = page((ME, 1110), ("GOLD", 1219), ("K", 1220))
    d = decide(1110, offers, settings(), bonus_engaged=False)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


def test_engaged_but_blocker_above_steps_down_not_up() -> None:
    d = decide(1111, k_above(1111), settings(), bonus_engaged=True)
    assert (d.new_price, d.reason) == (1110, Reason.BONUS_STEP_DOWN)


# --- ожидание карточки ------------------------------------------------------------------------


def test_card_mismatch_settling_waits_when_target_not_lower() -> None:
    offers = page(("K", 1220), (ME, 1218), ("GOLD", 1219))
    d = decide(1217, offers, settings(), card_settling=True, bonus_engaged=True)
    assert d.new_price is None
    assert d.reason is Reason.BONUS_CARD_STALE
    assert d.reason in NO_CHANGE_REASONS
    assert d.target_price is None
    assert d.competitor is None


@pytest.mark.parametrize(
    ("cur", "new_price", "reason"),
    [
        (1217, None, Reason.BONUS_CARD_STALE),  # цель выше текущей
        (1218, None, Reason.BONUS_CARD_STALE),  # цель равна текущей: граница `N < cur`
        (1219, 1218, Reason.UNDERCUT_FIRST),  # цель ниже текущей на единицу
    ],
)
def test_card_mismatch_settling_boundary_of_target(
    cur: int, new_price: int | None, reason: Reason
) -> None:
    offers = page(("K", 1220), (ME, 1300), ("GOLD", 1219))  # цена в карточке 1300 != cur
    d = decide(cur, offers, settings(), card_settling=True, bonus_engaged=True)
    assert (d.new_price, d.reason) == (new_price, reason)


def test_card_mismatch_settling_keeps_input_marks() -> None:
    offers = page((ME, 1218), ("K", 1220), ("GOLD", 1219))
    d = decide(
        1217,
        offers,
        settings(BELOW, NEXT_PLACE),
        card_settling=True,
        bonus_engaged=True,
        unreachable=[K1220_MARK],
    )
    assert d.reason is Reason.BONUS_CARD_STALE
    assert d.unreachable == (K1220_MARK,)


def test_card_mismatch_settling_lower_target_is_ordinary() -> None:
    offers = page(("K", 1400), (ME, 1250), ("GOLD", 1219))
    d = decide(1300, offers, settings(), card_settling=True, bonus_engaged=True)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


def test_card_mismatch_at_min_does_not_set_mark() -> None:
    offers = page(("K", 1220), (ME, 1105), ("GOLD", 1219))
    d = decide(1100, offers, settings(BELOW, NEXT_PLACE), card_settling=True, bonus_engaged=True)
    assert d.reason is Reason.BONUS_CARD_STALE
    assert d.unreachable == ()


# Дельта 1: вне бонусной борьбы расхождение цен не ждёт карточку, даже в окне после записи.


def test_card_mismatch_settling_not_engaged_is_ordinary() -> None:
    offers = page(("K", 1220), (ME, 1218), ("GOLD", 1219))
    d = decide(1217, offers, settings(), card_settling=True, bonus_engaged=False)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)
    assert d.unreachable == ()


def test_card_mismatch_settling_not_engaged_keeps_marks_and_ordinary_price() -> None:
    offers = page((ME, 1218), ("K", 1220), ("GOLD", 1300))
    d = decide(
        1217,
        offers,
        settings(BELOW, NEXT_PLACE),
        card_settling=True,
        bonus_engaged=False,
        unreachable=[K1220_MARK],
    )
    assert (d.new_price, d.reason) == (1299, Reason.BONUS_NEXT_PLACE)
    assert d.unreachable == (K1220_MARK,)


def test_card_mismatch_at_min_not_engaged_is_ordinary_without_marks() -> None:
    offers = page(("K", 1220), (ME, 1105), ("GOLD", 1219))
    d = decide(1100, offers, settings(BELOW, NEXT_PLACE), card_settling=True, bonus_engaged=False)
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)
    assert d.unreachable == ()


@pytest.mark.parametrize("engaged", [False, True])
@pytest.mark.parametrize("settling", [False, True])
def test_card_mismatch_never_steps_or_probes(engaged: bool, settling: bool) -> None:
    """При расхождении цен нет блокеров, шага вниз, пробы и рекомендованной бонусов."""
    for cur, card in ((1100, 1105), (1217, 1218), (1110, 1111)):
        offers = page(("K", 1220), (ME, card), ("GOLD", 1219))
        d = decide(
            cur, offers, settings(BELOW, RECOMMENDED), card_settling=settling, bonus_engaged=engaged
        )
        assert d.reason not in (
            Reason.BONUS_STEP_DOWN,
            Reason.BONUS_PROBE_UP,
            Reason.BONUS_RECOMMENDED,
        )


def test_card_mismatch_outside_window_is_ordinary() -> None:
    offers = page(("GOLD", 1400), (ME, 1160))
    d = decide(1150, offers, settings(), card_settling=False)
    assert (d.new_price, d.reason) == (1399, Reason.UNDERCUT_FIRST)


# --- ранние исходы и сбойные входы ------------------------------------------------------------


def test_own_offer_missing_keeps_marks() -> None:
    marks = [K1220_MARK, K1220_MARK]
    d = decide(1218, page(("K", 1220), ("GOLD", 1219)), settings(), unreachable=marks)
    assert d.reason is Reason.OWN_OFFER_MISSING
    assert d.unreachable == tuple(marks)


def test_empty_page_is_own_offer_missing() -> None:
    d = decide(1218, [], settings(), unreachable=[K1220_MARK])
    assert d.reason is Reason.OWN_OFFER_MISSING
    assert d.unreachable == (K1220_MARK,)


@pytest.mark.parametrize("cur", [1099, 2001])
def test_out_of_bounds_keeps_marks(cur: int) -> None:
    d = decide(cur, k_above(cur), settings(), unreachable=[K1220_MARK])
    assert d.reason is Reason.OUT_OF_BOUNDS
    assert d.unreachable == (K1220_MARK,)


def test_no_competitors_and_more_unseen() -> None:
    d = decide(1500, page((ME, 1500)), settings(), more_offers_unseen=True)
    assert (d.new_price, d.reason) == (None, Reason.COMPETITORS_UNSEEN)


def test_first_own_row_is_used() -> None:
    """Две строки своего магазина: берётся первая; вторая «выше нас» не делает K блокером."""
    offers = page((ME, 1218), ("K", 1220), (ME, 1300))
    d = decide(1218, offers, settings())
    assert d.reason is not Reason.BONUS_STEP_DOWN


def test_second_own_row_does_not_hide_blocker() -> None:
    offers = page(("K", 1220), (ME, 1218), (ME, 1100))
    d = decide(1218, offers, settings())
    assert (d.new_price, d.reason) == (1217, Reason.BONUS_STEP_DOWN)


def test_zero_price_raises() -> None:
    with pytest.raises(ValueError):
        decide(1218, page(("K", 0), (ME, 1218)), settings())


def test_invalid_settings_raise() -> None:
    with pytest.raises(ValueError):
        decide(1218, k_above(1218), replace(settings(), step=0))


def test_input_marks_not_mutated() -> None:
    marks = [K1220_MARK]
    decide(1218, k_above(1218), settings(), unreachable=marks)
    assert marks == [K1220_MARK]
