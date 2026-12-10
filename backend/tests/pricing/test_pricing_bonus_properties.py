"""Свойства правила бонусов продавца (hypothesis), ADR 0048: Т15-Т18 проекта."""

from __future__ import annotations

from dataclasses import dataclass, replace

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
    Unreachable,
    decide_price,
)

ME = "me"


@dataclass(frozen=True)
class Sc:
    current: int
    offers: list[Offer]
    settings: PricingSettings  # seller_bonus включена
    unseen: bool
    marks: list[Unreachable]
    engaged: bool
    settling: bool


@st.composite
def scenarios(draw: st.DrawFn, *, with_marks: bool = True) -> Sc:
    """Страница в произвольном порядке, свой магазин где угодно (иногда дважды или нигде)."""
    lo = draw(st.integers(1, 3_000))
    hi = draw(st.integers(lo, lo + 3_000))
    step = draw(st.integers(1, 300))
    special = [lo, hi, lo - step, lo + step, hi - step, hi + step, lo - 1, lo + 1]
    price = st.one_of(
        st.integers(1, 7_000),
        st.sampled_from(special).map(lambda p: min(7_000, max(1, p))),
    )
    offers = [Offer(f"c{i}", draw(price)) for i in range(draw(st.integers(0, 8)))]
    own_rows = draw(st.sampled_from([0, 1, 1, 1, 1, 2]))
    for _ in range(own_rows):
        offers.insert(draw(st.integers(0, len(offers))), Offer(ME, draw(price)))
    current = draw(price)
    if own_rows and draw(st.booleans()):  # чаще цена в карточке совпадает с кабинетом
        first = next(i for i, o in enumerate(offers) if o.merchant_id == ME)
        offers[first] = Offer(ME, current)
    marks: list[Unreachable] = []
    if with_marks:
        for _ in range(draw(st.integers(0, 4))):
            who = draw(st.sampled_from([f"c{i}" for i in range(8)] + ["ghost"]))
            marks.append(Unreachable(who, draw(price), draw(st.integers(1, 7_000))))
    settings = PricingSettings(
        strategy=draw(st.sampled_from(Strategy)),
        min_reached=draw(st.sampled_from(MinReached)),
        min_price=lo,
        max_price=hi,
        step=step,
        own_merchant_id=ME,
        seller_bonus=True,
    )
    return Sc(
        current,
        offers,
        settings,
        draw(st.booleans()),
        marks,
        draw(st.booleans()),
        draw(st.booleans()),
    )


def _enabled(sc: Sc) -> Decision:
    return decide_price(
        sc.current,
        sc.offers,
        sc.settings,
        more_offers_unseen=sc.unseen,
        unreachable=sc.marks,
        bonus_engaged=sc.engaged,
        card_settling=sc.settling,
    )


def _disabled(sc: Sc) -> Decision:
    return decide_price(
        sc.current,
        sc.offers,
        replace(sc.settings, seller_bonus=False),
        more_offers_unseen=sc.unseen,
    )


def _own_first(offers: list[Offer]) -> int | None:
    return next((i for i, o in enumerate(offers) if o.merchant_id == ME), None)


# Примеры из таблицы: случаи 1-5 на общей странице K 1220, свой, GOLD 1219.
_BASE = PricingSettings(Strategy.BELOW, MinReached.NEXT_PLACE, 1100, 2000, 1, ME, seller_bonus=True)
_K = [Offer("K", 1220), Offer(ME, 1100), Offer("GOLD", 1219)]
EX_CASE1 = Sc(
    1218, [Offer("K", 1220), Offer(ME, 1218), Offer("GOLD", 1219)], _BASE, False, [], False, False
)
EX_CASE2 = Sc(1100, _K, replace(_BASE, min_reached=MinReached.MIN_PRICE), False, [], False, False)
EX_CASE3 = Sc(1100, _K, replace(_BASE, min_reached=MinReached.RECOMMENDED), False, [], False, False)
EX_CASE4 = Sc(1100, _K, _BASE, False, [], False, False)
EX_CASE5 = Sc(
    1110, [Offer(ME, 1110), Offer("GOLD", 1219), Offer("K", 1220)], _BASE, False, [], True, False
)


EX_CLAMP = Sc(
    1103,
    [Offer("K", 1220), Offer(ME, 1103), Offer("GOLD", 1219)],
    replace(_BASE, step=5),
    False,
    [],
    False,
    False,
)


@given(scenarios())
@example(EX_CLAMP)
@example(EX_CASE1)
@example(EX_CASE2)
@example(EX_CASE3)
@example(EX_CASE4)
@example(EX_CASE5)
def test_t15_price_always_within_bounds(sc: Sc) -> None:
    """Обязательное: при включённой настройке цена в [минимальная, рекомендованная]."""
    s = sc.settings
    d = _enabled(sc)
    if d.new_price is not None:
        assert s.min_price <= d.new_price <= s.max_price
        assert d.new_price != sc.current
        assert d.reason not in NO_CHANGE_REASONS
    else:
        assert d.reason in NO_CHANGE_REASONS
    if d.target_price is not None:
        assert s.min_price <= d.target_price <= s.max_price
    assert d.reason is not Reason.BONUS_PROBE_PAUSED
    assert d.reason is not Reason.BOUNDS_MISSING


@given(scenarios())
def test_t15_out_of_bounds_current_is_never_touched(sc: Sc) -> None:
    s = sc.settings
    offers = sc.offers if _own_first(sc.offers) is not None else [*sc.offers, Offer(ME, 1)]
    for bad in (s.min_price - 1, s.max_price + 1):
        if bad < 1:
            continue
        d = decide_price(
            bad,
            offers,
            s,
            more_offers_unseen=sc.unseen,
            unreachable=sc.marks,
            bonus_engaged=sc.engaged,
            card_settling=sc.settling,
        )
        assert d.new_price is None
        assert d.reason is Reason.OUT_OF_BOUNDS
        assert d.unreachable == tuple(sc.marks)


@given(scenarios())
def test_t15_never_lowers_price_slower_than_disabled(sc: Sc) -> None:
    """Без меток на входе: где выключенная настройка снижает цену, включённая снижает не меньше."""
    sc = replace(sc, marks=[])
    off, on = _disabled(sc), _enabled(sc)
    if off.new_price is not None and off.new_price < sc.current:
        assert on.new_price is not None
        assert on.new_price <= off.new_price


@given(scenarios())
def test_t16_disabled_ignores_new_inputs(sc: Sc) -> None:
    """При выключенной настройке метки, «в борьбе» и «ждём карточку» ничего не меняют."""
    off_settings = replace(sc.settings, seller_bonus=False)
    plain = decide_price(sc.current, sc.offers, off_settings, more_offers_unseen=sc.unseen)
    with_inputs = decide_price(
        sc.current,
        sc.offers,
        off_settings,
        more_offers_unseen=sc.unseen,
        unreachable=sc.marks,
        bonus_engaged=sc.engaged,
        card_settling=sc.settling,
    )
    assert plain == with_inputs
    assert with_inputs.unreachable == ()


@given(scenarios(with_marks=False))
def test_t17_product_without_reorder_behaves_as_disabled(sc: Sc) -> None:
    """Нет меток, не в борьбе, цена в карточке равна кабинетной, выше нет продавца дороже."""
    i = _own_first(sc.offers)
    if i is None:
        return
    offers = list(sc.offers)
    offers[i] = Offer(ME, sc.current)
    if any(o.price > sc.current for o in offers[:i]):
        return
    sc = replace(sc, offers=offers, marks=[], engaged=False)
    assert _enabled(sc) == _disabled(sc)


@given(scenarios(with_marks=False))
def test_t14_card_mismatch_outside_window_is_ordinary(sc: Sc) -> None:
    """Цена в карточке не равна кабинетной вне окна ожидания: обычное решение."""
    i = _own_first(sc.offers)
    if i is None:
        return
    offers = list(sc.offers)
    offers[i] = Offer(ME, sc.current + 1)
    sc = replace(sc, offers=offers, marks=[])
    if sc.engaged and sc.settling:
        return
    # Дельта 1: ожидание карточки только у товара в борьбе; иначе обычное решение.
    assert _enabled(sc) == _disabled(sc)


@given(scenarios())
def test_t17_card_mismatch_never_gives_bonus_steps(sc: Sc) -> None:
    """При расхождении цен при любых входах нет шага вниз, пробы и рекомендованной бонусов."""
    i = _own_first(sc.offers)
    if i is None:
        return
    offers = list(sc.offers)
    offers[i] = Offer(ME, sc.current + 1)
    d = _enabled(replace(sc, offers=offers))
    assert d.reason not in (
        Reason.BONUS_STEP_DOWN,
        Reason.BONUS_PROBE_UP,
        Reason.BONUS_RECOMMENDED,
    )
    if d.reason is Reason.BONUS_CARD_STALE:
        assert sc.engaged and sc.settling


@given(scenarios())
def test_t18_engaged_steps_are_bounded(sc: Sc) -> None:
    """Подъём больше шага только на рекомендованную или при метке; снижение не быстрее шага."""
    i = _own_first(sc.offers)
    if i is None:
        return
    offers = list(sc.offers)
    offers[i] = Offer(ME, sc.current)
    sc = replace(sc, offers=offers, engaged=True)
    s = sc.settings
    d = _enabled(sc)
    if d.new_price is None:
        return
    if d.new_price > sc.current + s.step:
        assert d.reason is Reason.BONUS_RECOMMENDED or (
            d.reason is Reason.BONUS_NEXT_PLACE and d.unreachable
        )
    if d.reason is Reason.BONUS_RECOMMENDED:
        assert sc.current == s.min_price
        assert d.new_price == s.max_price
    # Без меток снижение не глубже, чем min(цена - шаг, обычная цель).
    clean = replace(sc, marks=[])
    d0, ordinary = _enabled(clean), _disabled(clean)
    if d0.new_price is not None and d0.new_price < clean.current and ordinary.target_price:
        assert d0.new_price >= min(clean.current - s.step, ordinary.target_price)


@given(scenarios(), st.integers(1, 40))
def test_t15_trace_with_any_marks_stays_in_bounds(sc: Sc, ticks: int) -> None:
    """Цена решения подаётся на следующий вход (карточка догоняет сразу): границы целы всегда."""
    s = sc.settings
    i = _own_first(sc.offers)
    if i is None:
        return
    offers = list(sc.offers)
    cur = sc.current
    marks: tuple[Unreachable, ...] = tuple(sc.marks)
    last: tuple[Reason, int] | None = None
    for _ in range(ticks):
        offers[i] = Offer(ME, cur)
        engaged = (
            last is not None
            and last[1] == cur
            and last[0]
            in (
                Reason.BONUS_STEP_DOWN,
                Reason.BONUS_PROBE_UP,
            )
        )
        d = decide_price(
            cur,
            offers,
            s,
            more_offers_unseen=sc.unseen,
            unreachable=marks,
            bonus_engaged=engaged,
            card_settling=False,
        )
        marks = d.unreachable
        if d.new_price is not None:
            assert s.min_price <= d.new_price <= s.max_price
            cur = d.new_price
            last = (d.reason, cur)
        if sc.current < s.min_price or sc.current > s.max_price:
            assert d.new_price is None
