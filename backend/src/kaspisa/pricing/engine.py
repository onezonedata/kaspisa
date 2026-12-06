"""Движок цен: чистая функция выбора новой цены. Только стандартная библиотека."""

from __future__ import annotations

from collections.abc import Sequence

from kaspisa.pricing.types import (
    Decision,
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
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


def decide_price(
    current_price: int,
    offers: Sequence[Offer],
    settings: PricingSettings,
    *,
    more_offers_unseen: bool = False,
) -> Decision:
    """Возвращает новую цену или «не менять» с причиной из NO_CHANGE_REASONS.

    Порядок: свой магазин в списке (иначе OWN_OFFER_MISSING, ADR 0004); текущая цена
    в границах (иначе OUT_OF_BOUNDS: бот цену вне границ не трогает); конкуренты по цене;
    цель стратегии и опции «при достижении минимальной»; прижатие цели к max_price; равенство.

    more_offers_unseen: в карточке есть продавцы за прочитанными страницами (ADR 0016).
    Если тогда среди прочитанных нет ни одного конкурента, правило 1 не применяется:
    исход COMPETITORS_UNSEEN.
    """
    s = settings
    _validate(current_price, offers, s)

    if not any(o.merchant_id == s.own_merchant_id for o in offers):
        return Decision(None, Reason.OWN_OFFER_MISSING)
    if current_price < s.min_price or current_price > s.max_price:
        return Decision(None, Reason.OUT_OF_BOUNDS)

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
            if not _min_reached(c.price, s):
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
