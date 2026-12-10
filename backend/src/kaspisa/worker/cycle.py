"""Цикл товара: строка списка, продавцы, решение движка, наблюдения, запись цены."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from typing import NamedTuple

from kaspisa.db import Product, SkipReason, TenantScope, pricing_settings_for
from kaspisa.kaspi import PRICE_WRITE_HOLD_SECONDS, RateLimitedError, WriteRefusal
from kaspisa.pricing import Decision, Offer, Reason, Unreachable, decide_price
from kaspisa.worker.access import throttle
from kaspisa.worker.constants import (
    CARD_WAIT_SECONDS,
    OFF_SALE_RECHECK_SECONDS,
    PRICE_WRITE_LIMIT,
    PRICE_WRITE_WINDOW_SECONDS,
)
from kaspisa.worker.context import SliceContext
from kaspisa.worker.observation import (
    Observation,
    cheapest_competitor,
    more_offers_unseen,
    observe,
    own_price,
    parse_unreachable,
    to_pricing_offers,
)
from kaspisa.worker.off_sale import read_off_sale, untrack_off_sale
from kaspisa.worker.snapshot_codec import listing_fingerprint
from kaspisa.worker.writer import (
    WriteOutcome,
    WriteResult,
    journal_no_change,
    write_code,
    write_price,
)

logger = logging.getLogger(__name__)

OFFERS_LIMITER_KEY = "kaspi.kz"
HOLDING = ("sending", "receipt", "unknown")


async def _hold_active(ctx: SliceContext, product: Product) -> bool:
    """Запрет новой записи (дешёвая проверка по базе до обращения к Kaspi)."""
    worker = ctx.worker
    async with worker.database.tenant(ctx.tenant_id) as scope:
        write = await scope.price_writes.get(product.id)
    if write is None or write.status not in HOLDING:
        return False
    return worker.clock() < write.sent_at + timedelta(seconds=PRICE_WRITE_HOLD_SECONDS)


class BonusInputs(NamedTuple):
    """Входы правила бонусов, которые движок сам получить не может (ADR 0048)."""

    unreachable: tuple[Unreachable, ...] = ()
    engaged: bool = False  # товар в бонусной борьбе
    settling: bool = False  # недавно отправлена запись цены: карточка могла не обновиться


async def _bonus_inputs(ctx: SliceContext, product: Product, price: int) -> BonusInputs:
    """Метки из товара (с устойчивым разбором), борьба и ожидание карточки - из журнала цен."""
    worker = ctx.worker
    since = worker.clock() - timedelta(seconds=CARD_WAIT_SECONDS)
    async with worker.database.tenant(ctx.tenant_id) as scope:
        last = await scope.price_changes.last_sent(product.id)
        settling = await scope.price_changes.has_sent_since(product.id, since)
    engaged = (
        last is not None
        and last.reason in (Reason.BONUS_STEP_DOWN.value, Reason.BONUS_PROBE_UP.value)
        and last.new_price == price
    )
    return BonusInputs(tuple(parse_unreachable(product.bonus_unreachable)), engaged, settling)


async def _probe_paused(ctx: SliceContext, shop_id: uuid.UUID) -> bool:
    """Магазин за окно квоты записи отправил не меньше половины лимита: проба вверх ждёт."""
    worker = ctx.worker
    since = worker.clock() - timedelta(seconds=PRICE_WRITE_WINDOW_SECONDS)
    async with worker.database.tenant(ctx.tenant_id) as scope:
        sent = await scope.price_changes.count_sent_since(shop_id, since)
    return sent >= PRICE_WRITE_LIMIT // 2


type Basis = tuple[int | None, int | None, int, bool]
# итоги записи без отправки в Kaspi: решение при них зависит только от настроек товара
NOT_SENT = frozenset(
    {
        WriteOutcome.DRY_RUN,
        WriteOutcome.BLOCKED_BOUNDS,
        WriteOutcome.SKIPPED,
        WriteOutcome.NOT_SENT_KNOWN,
    }
)


def _basis(product: Product) -> Basis:
    """Настройки товара, от которых зависит решение: границы, шаг, отслеживание."""
    return (product.min_price, product.max_price, product.step, product.tracked)


async def _settings_unchanged(scope: TenantScope, product: Product, basis: Basis) -> bool:
    """Под блокировкой товара: настройки те же, по которым считалось решение (ADR 0020).

    Иначе правка через API уже сбросила решение, и старое поверх сброса показало бы неверный текст.
    """
    fresh = await scope.products.get_for_update(product.id)
    return fresh is not None and _basis(fresh) == basis


async def check_product(ctx: SliceContext, product: Product) -> WriteResult | None:
    """Один товар до решения и записи. Исключения магазина (`ShopUnavailable`...) идут наверх."""
    shop = ctx.shop
    worker = ctx.worker
    client = worker.client
    merchant_uid = shop.merchant_uid
    city_id = shop.city_id
    if merchant_uid is None or city_id is None:  # условия захвата слайса
        raise ValueError("у магазина нет merchant_uid или города")

    async def finish(
        *,
        observation: tuple[int, Observation] | None = None,
        skip: SkipReason | None = None,
        no_change: tuple[Decision, str | None, Basis] | None = None,
        unreachable: Sequence[Unreachable] | None = None,
    ) -> None:
        """Итог проверки в товаре. `no_change` - решение «не менять» и имя конкурента.

        Для решения «менять» решение в товар не пишется: его пишет `record_write` после записи.
        `unreachable` - метки недостижимых продавцов из решения; `None` - столбец не трогать.
        """
        now = worker.clock()
        async with worker.database.tenant(ctx.tenant_id) as scope:
            if skip is not None:
                await scope.products.record_skip(product.id, skip, now)
            elif observation is not None:
                price, seen = observation
                reason: str | None = None
                target: int | None = None
                place: int | None = None
                if no_change is not None:
                    verdict, competitor_name, basis = no_change
                    # блокировка товара - первой строкой: журнал и решение в одной транзакции
                    if not await _settings_unchanged(scope, product, basis):
                        return  # товар правили: ни решения, ни строки; сброс остаётся
                    if verdict.reason is not Reason.BONUS_CARD_STALE:
                        # ожидание карточки - не решение: видно в товаре, в журнал не пишется
                        await journal_no_change(scope, product.id, verdict, price, competitor_name)
                    reason, target = verdict.reason.value, verdict.target_price
                    place = verdict.place
                await scope.products.record_observation(
                    product.id,
                    current_price=price,
                    position=seen.position,
                    position_over=seen.position_over,
                    competitors_count=seen.competitors_count,
                    first_place_price=seen.first_place_price,
                    decision_reason=reason,
                    decision_target_price=target,
                    decision_place=place,
                    checked_at=now,
                    bonus_unreachable=unreachable,
                )
            else:
                await scope.products.touch_checked(product.id, now)
            await scope.commit()

    if await _hold_active(ctx, product):
        await finish()
        return None
    listing = await ctx.access.cabinet(lambda s: client.find_product(s, merchant_uid, product.sku))
    if listing is None:  # причина хранится в товаре (ADR 0017); отказ записи она не затирает
        logger.info("товар %s: строки в списке нет (listing_missing)", product.id)
        now = worker.clock()
        due = (
            product.skip_reason != SkipReason.LISTING_MISSING.value  # первый пропуск серии
            or product.availability_checked_at is None
            or (now - product.availability_checked_at).total_seconds() >= OFF_SALE_RECHECK_SECONDS
        )
        if due:  # снят ли товар с продажи (ADR 0050): 404 и сбой чтения товар не выключают
            off = await read_off_sale(ctx, product.sku)
            async with worker.database.tenant(ctx.tenant_id) as scope:
                await scope.products.mark_availability_checked(product.id, now)
                if off is True:
                    await untrack_off_sale(scope, product.id, now)
                await scope.commit()
        await finish(skip=SkipReason.LISTING_MISSING)
        return None
    city_prices = {item.city_id: item.value for item in listing.city_prices}
    price = own_price(city_prices, city_id)
    if price is None:  # цены городов строки разные, города сверки среди них нет
        logger.info("товар %s: своя цена по строке неизвестна (own_price_unknown)", product.id)
        await finish(skip=SkipReason.OWN_PRICE_UNKNOWN)
        return None
    cities_differ = len(set(city_prices.values())) > 1
    fingerprint = listing_fingerprint(listing, product.min_price, product.max_price)
    if product.refusal_reason == WriteRefusal.STOCK_COUNTED.value:
        # клиент больше не отказывает по остатку (ADR 0037): старый отказ снимается сразу
        async with worker.database.tenant(ctx.tenant_id) as scope:
            await scope.products.clear_refusal(product.id)
            await scope.commit()
    elif product.refusal_fingerprint is not None and fingerprint == product.refusal_fingerprint:
        await finish()  # данные товара не менялись с отказа записи
        return None

    await ctx.access.renew_lease()
    try:
        # конкуренты - из карточки города сверки, своя цена - из городов строки (ADR 0015);
        # одна страница до 20 продавцов в порядке Kaspi (ADR 0048)
        page = await client.get_offers(product.master_sku, city_id, merchant_uid)
    except RateLimitedError as exc:
        await throttle(worker, OFFERS_LIMITER_KEY, exc)
    basis = _basis(product)
    if product.min_price is None or product.max_price is None:
        # без границ: цены конкурентов и решение «границы не заданы», движок и запись не вызываются
        seen = observe(page, own_merchant_id=merchant_uid, own_price=price)
        cheapest = cheapest_competitor(page.offers, merchant_uid)
        verdict = Decision(
            new_price=None,
            reason=Reason.BOUNDS_MISSING,
            target_price=None,
            competitor=(
                None
                if cheapest is None
                else Offer(merchant_id=cheapest.merchant_id, price=cheapest.price)
            ),
        )
        await finish(
            observation=(price, seen),
            no_change=(
                verdict,
                None if cheapest is None else cheapest.merchant_name,
                basis,
            ),
        )
        return None
    settings = pricing_settings_for(shop, product)
    if settings is None:  # границы заданы, merchant_uid проверен выше: сюда не попасть
        raise ValueError("настройки цены не собраны при заданных границах")
    bonus = await _bonus_inputs(ctx, product, price) if shop.seller_bonus else BonusInputs()
    try:
        decision = decide_price(
            price,
            to_pricing_offers(page.offers),
            settings,
            more_offers_unseen=more_offers_unseen(page),
            unreachable=bonus.unreachable,
            bonus_engaged=bonus.engaged,
            card_settling=bonus.settling,
        )
    except ValueError:
        logger.warning("решение по товару %s не рассчитано: вход отвергнут движком", product.id)
        await finish(skip=SkipReason.ENGINE_REJECTED)
        return None
    seen = observe(page, own_merchant_id=merchant_uid, own_price=price)
    competitor_name: str | None = None
    if decision.competitor is not None:  # имя - из прочитанных предложений карточки (ADR 0017)
        names = {o.merchant_id: o.merchant_name for o in page.offers}
        competitor_name = names.get(decision.competitor.merchant_id)
    # Н14: пауза действует на любой подъём цены у товара в бонусной борьбе, в том числе на
    # последний шаг, попавший ровно в обычную цель (причина у него обычная, не bonus_probe_up)
    # Случаи 3 и 4 (рекомендованная, следующее место) - решения пользователя, не проба.
    raising = decision.new_price is not None and decision.new_price > price
    not_probe = decision.reason in (Reason.BONUS_RECOMMENDED, Reason.BONUS_NEXT_PLACE)
    if bonus.engaged and raising and not not_probe and await _probe_paused(ctx, shop.id):
        decision = replace(decision, new_price=None, reason=Reason.BONUS_PROBE_PAUSED)
    new_price = decision.new_price
    if new_price is None:
        await finish(
            observation=(price, seen),
            no_change=(decision, competitor_name, basis),
            unreachable=decision.unreachable,
        )
        return None
    # решение «менять» - после записи, с её итогом; метки сохраняются до записи цены
    await finish(observation=(price, seen), unreachable=decision.unreachable)
    result = await write_price(
        ctx, product, decision, price, cities_differ=cities_differ, competitor_name=competitor_name
    )
    if result.reason == "lease_lost":  # магазин ведёт другой обработчик: его итог не трогаем
        return result
    async with worker.database.tenant(ctx.tenant_id) as scope:
        if result.outcome in NOT_SENT and not await _settings_unchanged(scope, product, basis):
            return result  # товар правили, пока считали: решение без отправки не сохраняем
        await scope.products.record_write(
            product.id,
            decision_reason=decision.reason.value,
            decision_target_price=decision.target_price or new_price,
            decision_write=write_code(result),
            decision_place=decision.place,
            checked_at=worker.clock(),
        )
        await scope.commit()
    return result
