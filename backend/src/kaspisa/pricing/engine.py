"""Движок цен: чистая функция выбора новой цены. Только стандартная библиотека."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from kaspisa.pricing.types import (
    Decision,
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
    Unreachable,
)


def _validate(current_price: int, offers: Sequence[Offer], s: PricingSettings) -> None:
    """Неверный вход — ValueError."""
    if s.min_price < 1:
        raise ValueError("min_price должна быть не меньше 1")
    if s.max_price < s.min_price:
        raise ValueError("max_price не может быть меньше min_price")
    if s.step < 1:
        raise ValueError("step должен быть не меньше 1")
    if current_price < 1:
        raise ValueError("current_price должна быть не меньше 1")
    if any(o.price < 1 for o in offers):
        raise ValueError("цена предложения должна быть не меньше 1")


def _min_reached(price: int, s: PricingSettings) -> bool:
    """Цена конкурента достигла минимальной: BELOW — не выше минимальной, MATCH — ниже."""
    if s.strategy is Strategy.BELOW:
        return price <= s.min_price
    return price < s.min_price


def _ordinary(
    current_price: int,
    offers: Sequence[Offer],
    s: PricingSettings,
    more_offers_unseen: bool,
    skip: frozenset[str],
) -> Decision:
    """Обычный расчёт правил 1-6 (ADR 0043) после проверок «своего нет» и «цена вне границ».

    skip — продавцы, которых правило бонусов считает недостижимыми: они учитываются как
    достигшие минимальной цены. Непусто только при опции «Бороться за следующее место».
    """
    # Устойчивая сортировка: при равных ценах остаётся порядок Kaspi.
    competitors = sorted(
        (o for o in offers if o.merchant_id != s.own_merchant_id),
        key=lambda o: o.price,
    )

    competitor: Offer | None = None
    place: int | None = None

    if not competitors:
        if more_offers_unseen:
            return Decision(None, Reason.COMPETITORS_UNSEEN)
        raw = s.max_price
        reason = Reason.NO_COMPETITORS_RAISED_TO_MAX
    else:
        cheapest = competitors[0]
        k = 0
        while True:
            c = competitors[k]
            if c.merchant_id not in skip and not _min_reached(c.price, s):
                competitor, place = c, k + 1
                if s.strategy is Strategy.BELOW:
                    raw, reason = max(c.price - s.step, s.min_price), Reason.UNDERCUT_FIRST
                else:
                    raw, reason = c.price, Reason.MATCHED_FIRST
                break
            competitor = cheapest
            if s.min_reached is MinReached.MIN_PRICE:
                raw, reason = s.min_price, Reason.DROPPED_TO_MIN
                break
            if s.min_reached is MinReached.RECOMMENDED:
                raw, reason = s.max_price, Reason.MIN_REACHED_RECOMMENDED
                break
            k += 1
            if k == len(competitors):
                raw, reason = s.max_price, Reason.ALL_BELOW_MIN_RECOMMENDED
                break

    capped = raw > s.max_price
    target = min(raw, s.max_price)

    if target == current_price:
        if reason is Reason.DROPPED_TO_MIN:
            return Decision(None, Reason.AT_MIN_PRICE, target, competitor, capped)
        return Decision(None, Reason.ALREADY_AT_TARGET, target, competitor, capped, place)
    return Decision(target, reason, target, competitor, capped, place)


def _valid_marks(
    marks: Sequence[Unreachable],
    offers: Sequence[Offer],
    above: Sequence[Offer],
    s: PricingSettings,
    *,
    mismatch: bool,
) -> tuple[Unreachable, ...]:
    """Метки, которые остаются годными (ADR 0048): одна на продавца, в порядке входа.

    Метка годна, пока опция — «Бороться за следующее место», минимальная цена не ниже, чем
    в момент метки, продавец на странице с ценой не выше цены метки и (если цена в карточке
    совпадает с кабинетной) стоит выше нашего магазина.
    """
    if s.min_reached is not MinReached.NEXT_PLACE:
        return ()
    kept: list[Unreachable] = []
    seen: set[str] = set()
    for m in marks:
        if m.merchant_id in seen or m.merchant_id == s.own_merchant_id:
            continue
        if m.min_price > s.min_price:
            continue
        rows = above if not mismatch else offers
        if any(o.merchant_id == m.merchant_id and o.price <= m.price for o in rows):
            kept.append(m)
            seen.add(m.merchant_id)
    return tuple(kept)


def decide_price(
    current_price: int,
    offers: Sequence[Offer],
    settings: PricingSettings,
    *,
    more_offers_unseen: bool = False,
    unreachable: Sequence[Unreachable] = (),
    bonus_engaged: bool = False,
    card_settling: bool = False,
) -> Decision:
    """Возвращает новую цену или «не менять» с причиной из NO_CHANGE_REASONS.

    Порядок: свой магазин в списке (иначе OWN_OFFER_MISSING, ADR 0004); текущая цена
    в границах (иначе OUT_OF_BOUNDS: бот цену вне границ не трогает); конкуренты по цене;
    цель стратегии и опции «при достижении минимальной»; прижатие цели к max_price; равенство.

    more_offers_unseen: в карточке есть продавцы за прочитанными страницами (ADR 0016).
    Если тогда среди прочитанных нет ни одного конкурента, правило 1 не применяется:
    исход COMPETITORS_UNSEEN.

    Порядок Kaspi — порядок `offers`. Следующие три входа используются только при
    `settings.seller_bonus` (правило бонусов продавца, ADR 0048); при выключенной настройке
    расчёт прежний, `Decision.unreachable` пуст.

    unreachable: метки недостижимых продавцов с прошлого цикла; решение возвращает метки,
    которые надо сохранить. bonus_engaged: цена товара была изменена правилом бонусов (шаг
    вниз или проба вверх) и равна текущей. card_settling: запись цены товара отправлялась
    недавно, карточка Kaspi могла ещё не показать новую цену.
    """
    s = settings
    _validate(current_price, offers, s)

    own_index = next((i for i, o in enumerate(offers) if o.merchant_id == s.own_merchant_id), None)
    if own_index is None:
        return Decision(None, Reason.OWN_OFFER_MISSING, unreachable=_keep(s, unreachable))
    if current_price < s.min_price or current_price > s.max_price:
        return Decision(None, Reason.OUT_OF_BOUNDS, unreachable=_keep(s, unreachable))
    if not s.seller_bonus:
        return _ordinary(current_price, offers, s, more_offers_unseen, frozenset())
    return _bonus(
        current_price,
        offers,
        s,
        more_offers_unseen,
        unreachable,
        own_index,
        bonus_engaged,
        card_settling,
    )


def _keep(s: PricingSettings, marks: Sequence[Unreachable]) -> tuple[Unreachable, ...]:
    """Метки в ранних исходах возвращаются без изменений (только при включённой настройке)."""
    return tuple(marks) if s.seller_bonus else ()


def _bonus(
    cur: int,
    offers: Sequence[Offer],
    s: PricingSettings,
    more_offers_unseen: bool,
    marks_in: Sequence[Unreachable],
    own_index: int,
    engaged: bool,
    settling: bool,
) -> Decision:
    """Правило бонусов продавца: шаги 3-11 проекта этапа 29 (ADR 0048)."""
    above = offers[:own_index]
    mismatch = offers[own_index].price != cur
    marks = _valid_marks(marks_in, offers, above, s, mismatch=mismatch)
    skip = frozenset(m.merchant_id for m in marks)

    def wrap(d: Decision, extra: tuple[Unreachable, ...] = ()) -> Decision:
        """Обычное решение с метками; при метках место пусто, причина цены — BONUS_NEXT_PLACE."""
        all_marks = (*marks, *extra)
        if not all_marks:
            return d
        reason = Reason.BONUS_NEXT_PLACE if d.new_price is not None else d.reason
        return replace(d, reason=reason, place=None, unreachable=all_marks)

    ordinary = _ordinary(cur, offers, s, more_offers_unseen, skip)
    if ordinary.reason is Reason.COMPETITORS_UNSEEN:
        return replace(ordinary, unreachable=marks)
    n = ordinary.target_price
    if n is None:  # недостижимо: у остальных исходов _ordinary цель задана
        return ordinary

    if mismatch:
        # Ждём карточку только у товара в бонусной борьбе (ADR 0048, дельта 1); блокеры,
        # метки, шаг вниз и проба при расхождении цен не используются.
        if not (engaged and settling) or n < cur:
            return wrap(ordinary)
        return Decision(None, Reason.BONUS_CARD_STALE, unreachable=marks)

    higher = [o for o in above if o.price > cur]
    blockers = [o for o in higher if o.merchant_id not in skip]

    if blockers:
        if cur > s.min_price:  # случай 1
            p = max(s.min_price, min(cur - s.step, n))
            if p == n:
                return wrap(ordinary)
            return Decision(p, Reason.BONUS_STEP_DOWN, p, blockers[0], unreachable=marks)
        # cur == min: случаи 2-4
        if s.min_reached is MinReached.MIN_PRICE:
            return Decision(None, Reason.AT_MIN_PRICE, s.min_price, blockers[0], unreachable=marks)
        if s.min_reached is MinReached.RECOMMENDED:
            if s.max_price == cur:
                return Decision(
                    None, Reason.ALREADY_AT_TARGET, s.max_price, blockers[0], unreachable=marks
                )
            return Decision(
                s.max_price,
                Reason.BONUS_RECOMMENDED,
                s.max_price,
                blockers[0],
                unreachable=marks,
            )
        new_marks = tuple(
            Unreachable(b.merchant_id, b.price, s.min_price) for b in _first_rows(blockers)
        )
        skip2 = skip | {m.merchant_id for m in new_marks}
        return wrap(_ordinary(cur, offers, s, more_offers_unseen, skip2), new_marks)

    if higher:  # все продавцы выше с ценой выше — с меткой
        return wrap(ordinary)

    if not engaged:
        return wrap(ordinary)
    p = min(cur + s.step, n)  # случай 5
    if p == n:
        return wrap(ordinary)
    return Decision(p, Reason.BONUS_PROBE_UP, p, ordinary.competitor, unreachable=marks)


def _first_rows(blockers: Sequence[Offer]) -> list[Offer]:
    """По одной строке на продавца: метка не дублируется, если он на странице дважды."""
    seen: set[str] = set()
    out: list[Offer] = []
    for b in blockers:
        if b.merchant_id not in seen:
            seen.add(b.merchant_id)
            out.append(b)
    return out
