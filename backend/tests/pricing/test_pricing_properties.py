"""Свойства движка цен (hypothesis), ADR 0043.

Обязательные: Т27 (цена в [мин, рек]), Т28 (своего нет — не менять),
Т29 (текущая вне границ — не менять). Свойство «границ нет → не менять» вне движка:
`PricingSettings` не принимает `None` в границах (тесты репозитория и обработчика).
"""

from __future__ import annotations

import random
from dataclasses import replace

from hypothesis import example, given
from hypothesis import strategies as st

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
Scenario = tuple[int, list[Offer], PricingSettings, bool]


@st.composite
def scenarios(draw: st.DrawFn) -> Scenario:
    """Мин 1…10 000, рек ≥ мин, шаг 1…500, цены 1…25 000 с частыми совпадениями."""
    lo = draw(st.integers(1, 10_000))
    hi = draw(st.integers(lo, lo + 10_000))
    step = draw(st.integers(1, 500))
    special = [lo, hi, lo - step, lo + step, hi - step, hi + step, lo - 1, lo + 1]
    price = st.one_of(
        st.integers(1, 25_000),
        st.sampled_from(special).map(lambda p: min(25_000, max(1, p))),
    )
    prices: list[int] = []
    offers: list[Offer] = []
    for i in range(draw(st.integers(0, 12))):
        repeat = bool(prices) and draw(st.booleans())
        p: int = draw(st.sampled_from(prices)) if repeat else draw(price)
        prices.append(p)
        offers.append(Offer(f"c{i}", p))
    if draw(st.integers(0, 9)) < 8:
        offers.insert(draw(st.integers(0, len(offers))), Offer(ME, draw(price)))
    current = draw(price)
    settings = PricingSettings(
        strategy=draw(st.sampled_from(Strategy)),
        min_reached=draw(st.sampled_from(MinReached)),
        min_price=lo,
        max_price=hi,
        step=step,
        own_merchant_id=ME,
    )
    return current, offers, settings, draw(st.booleans())


def _s(strategy: Strategy, option: MinReached, lo: int, hi: int, step: int) -> PricingSettings:
    return PricingSettings(strategy, option, lo, hi, step, ME)


def _own_present(offers: list[Offer]) -> bool:
    return any(o.merchant_id == ME for o in offers)


def _competitors(offers: list[Offer]) -> list[Offer]:
    return [o for o in offers if o.merchant_id != ME]


def _key(d: Decision) -> tuple[int | None, Reason, int | None, bool, int | None]:
    return (d.new_price, d.reason, d.target_price, d.capped_at_max, d.place)


def _decide(sc: Scenario) -> Decision:
    current, offers, settings, unseen = sc
    return decide_price(current, offers, settings, more_offers_unseen=unseen)


# Примеры из таблицы сценариев.
EX_SKIP = (
    1500,
    [Offer("A", 1000), Offer("B", 1300), Offer(ME, 1500)],
    _s(Strategy.BELOW, MinReached.NEXT_PLACE, 1000, 2000, 10),
    False,
)
EX_ALL_LOW = (
    1500,
    [Offer("A", 900), Offer("B", 950), Offer(ME, 1500)],
    _s(Strategy.BELOW, MinReached.NEXT_PLACE, 1000, 2000, 10),
    True,
)
EX_MATCH_CAP = (
    1500,
    [Offer("A", 2500), Offer(ME, 1500)],
    _s(Strategy.MATCH, MinReached.NEXT_PLACE, 1000, 2000, 10),
    False,
)
EX_TIE = (
    1500,
    [Offer("A", 1000), Offer("B", 1005), Offer(ME, 1500)],
    _s(Strategy.BELOW, MinReached.NEXT_PLACE, 1000, 2000, 10),
    False,
)


@given(scenarios())
@example(EX_SKIP)
@example(EX_ALL_LOW)
@example(EX_MATCH_CAP)
@example(EX_TIE)
def test_t27_new_price_within_bounds(sc: Scenario) -> None:
    """Обязательное: новая цена в [мин, рек] и отличается от текущей."""
    current, _, s, _ = sc
    d = _decide(sc)
    if d.new_price is not None:
        assert s.min_price <= d.new_price <= s.max_price
        assert d.new_price != current
    if d.target_price is not None:
        assert s.min_price <= d.target_price <= s.max_price


@given(scenarios())
def test_t28_own_missing_never_changes(sc: Scenario) -> None:
    """Обязательное: своего нет — цена не меняется при любой текущей цене."""
    current, offers, s, unseen = sc
    offers = [o for o in offers if o.merchant_id != ME]
    d = decide_price(current, offers, s, more_offers_unseen=unseen)
    assert d.new_price is None
    assert d.reason is Reason.OWN_OFFER_MISSING


@given(scenarios())
def test_t29_current_out_of_bounds_never_changes(sc: Scenario) -> None:
    """Обязательное: свой есть, текущая вне [мин, рек] — цена не меняется."""
    current, offers, s, unseen = sc
    if not _own_present(offers):
        offers = [*offers, Offer(ME, current)]
    for bad in (s.min_price - 1, s.max_price + 1, current):
        if bad < 1 or s.min_price <= bad <= s.max_price:
            continue
        d = decide_price(bad, offers, s, more_offers_unseen=unseen)
        assert d.new_price is None
        assert d.reason is Reason.OUT_OF_BOUNDS


@given(scenarios())
def test_t30_no_change_iff_no_change_reason(sc: Scenario) -> None:
    d = _decide(sc)
    assert (d.new_price is None) == (d.reason in NO_CHANGE_REASONS)
    assert d.reason is not Reason.BOUNDS_MISSING


@given(scenarios(), st.randoms(use_true_random=False))
def test_t31_offer_order_does_not_matter(sc: Scenario, rnd: random.Random) -> None:
    current, offers, s, unseen = sc
    shuffled = list(offers)
    rnd.shuffle(shuffled)
    a = decide_price(current, offers, s, more_offers_unseen=unseen)
    b = decide_price(current, shuffled, s, more_offers_unseen=unseen)
    assert _key(a) == _key(b)
    if a.competitor is not None:
        assert b.competitor is not None
        assert a.competitor.price == b.competitor.price


@given(scenarios())
def test_t32_stable_after_applying(sc: Scenario) -> None:
    _, offers, s, unseen = sc
    d = _decide(sc)
    if d.new_price is None:
        return
    applied = [Offer(ME, d.new_price) if o.merchant_id == ME else o for o in offers]
    again = decide_price(d.new_price, applied, s, more_offers_unseen=unseen)
    assert again.new_price is None
    if d.reason is Reason.DROPPED_TO_MIN:
        assert again.reason is Reason.AT_MIN_PRICE
        assert again.place is None
    else:
        assert again.reason is Reason.ALREADY_AT_TARGET
        assert again.place == d.place


@given(scenarios())
def test_t33_undercut_first_is_k_th_competitor(sc: Scenario) -> None:
    _, offers, s, _ = sc
    d = _decide(sc)
    if d.reason not in (Reason.UNDERCUT_FIRST,) and not (
        d.reason is Reason.ALREADY_AT_TARGET and s.strategy is Strategy.BELOW and d.place
    ):
        return
    if d.competitor is None or d.place is None:
        return
    c = d.competitor.price
    cheaper = [o.price for o in _competitors(offers) if o.price < c]
    assert c > s.min_price
    assert all(p <= s.min_price for p in cheaper)
    assert d.target_price == min(max(c - s.step, s.min_price), s.max_price)
    assert d.target_price is not None
    assert d.target_price < c or d.capped_at_max
    assert d.place == 1 + sum(1 for o in _competitors(offers) if o.price <= s.min_price)


@given(scenarios())
def test_t34_matched_first_is_k_th_competitor(sc: Scenario) -> None:
    _, offers, s, _ = sc
    d = _decide(sc)
    if s.strategy is not Strategy.MATCH or d.competitor is None or d.place is None:
        return
    c = d.competitor.price
    cheaper = [o.price for o in _competitors(offers) if o.price < c]
    assert c >= s.min_price
    assert all(p < s.min_price for p in cheaper)
    assert d.target_price == min(c, s.max_price)
    assert d.place == 1 + sum(1 for o in _competitors(offers) if o.price < s.min_price)


@given(scenarios())
def test_t35_option_decides_reasons(sc: Scenario) -> None:
    _, _, s, _ = sc
    d = _decide(sc)
    if s.min_reached is MinReached.NEXT_PLACE:
        assert d.reason not in (
            Reason.DROPPED_TO_MIN,
            Reason.AT_MIN_PRICE,
            Reason.MIN_REACHED_RECOMMENDED,
        )
    else:
        assert d.reason is not Reason.ALL_BELOW_MIN_RECOMMENDED
        if d.place is not None:
            assert d.place == 1


@given(scenarios())
def test_t36_targets_and_places_by_reason(sc: Scenario) -> None:
    _, _, s, _ = sc
    d = _decide(sc)
    if d.reason in (
        Reason.NO_COMPETITORS_RAISED_TO_MAX,
        Reason.MIN_REACHED_RECOMMENDED,
        Reason.ALL_BELOW_MIN_RECOMMENDED,
    ):
        assert d.target_price == s.max_price
        assert d.place is None
    if d.reason in (Reason.DROPPED_TO_MIN, Reason.AT_MIN_PRICE):
        assert d.target_price == s.min_price
        assert d.place is None
    if d.reason in (Reason.OWN_OFFER_MISSING, Reason.OUT_OF_BOUNDS, Reason.COMPETITORS_UNSEEN):
        assert d.place is None
        assert d.target_price is None


@given(scenarios())
def test_t37_no_competitors_targets_recommended(sc: Scenario) -> None:
    current, _, s, _ = sc
    offers = [Offer(ME, current)]
    if not s.min_price <= current <= s.max_price:
        return
    d = decide_price(current, offers, s, more_offers_unseen=False)
    assert d.target_price == s.max_price


@given(scenarios())
def test_t38_unseen_flag_irrelevant_with_competitors(sc: Scenario) -> None:
    current, offers, s, _ = sc
    if not _competitors(offers):
        return
    a = decide_price(current, offers, s, more_offers_unseen=False)
    b = decide_price(current, offers, s, more_offers_unseen=True)
    assert a == b


@given(scenarios(), st.integers(1, 500))
def test_t39_match_does_not_depend_on_step(sc: Scenario, other_step: int) -> None:
    current, offers, s, unseen = sc
    s = replace(s, strategy=Strategy.MATCH)
    a = decide_price(current, offers, s, more_offers_unseen=unseen)
    b = decide_price(current, offers, replace(s, step=other_step), more_offers_unseen=unseen)
    assert a == b
