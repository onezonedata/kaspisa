"""Подтверждение записей цены: проверки раз в 30 с до 600 с, отметки 300 и 600 с.

ADR 0008 (раздел 5.5 проекта), ADR 0053, ADR 0057. Сверка остатков, чтение `edit-price` и
пометка «не подтверждена» - только на отметках; промежуточные проверки (330...570 с) лишь
закрывают применённую запись и идут после остальных проверок (ADR 0058).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from kaspisa.db import PriceChangeResult, PriceWrite, Product, SaleKind, TenantScope
from kaspisa.kaspi import (
    PRICE_VERIFY_DEADLINE_SECONDS,
    PRICE_VERIFY_FIRST_CHECK_SECONDS,
    PRICE_WRITE_HOLD_SECONDS,
    KaspiError,
    error_label,
    reset_points,
)
from kaspisa.kaspi.models import PriceVerification, ProductSnapshot
from kaspisa.worker.constants import (
    EXPIRED_UNCHECKED_SECONDS,
    LEASE_SECONDS,
    MAX_VERIFY_PER_SLICE,
    PRODUCT_WRITE_ERROR_LIMIT,
)
from kaspisa.worker.context import SliceContext
from kaspisa.worker.off_sale import read_off_sale, untrack_off_sale
from kaspisa.worker.snapshot_codec import snapshot_from_json

logger = logging.getLogger(__name__)

# Причины строки журнала товара, выключенного после ошибок записи или изменения складов.
WRITE_ERRORS_REASON = "write_errors"
STORE_ANOMALIES_REASON = "store_anomalies"


def _next_check(sent_at: datetime, now: datetime) -> datetime:
    """Следующая проверка: раз в 30 с, но не позже ближайшей отметки (300 с, затем 600 с).

    Инвариант (ADR 0057, `_milestone`): до 300 с срок не позже `sent_at + 300`, после - позже.
    """
    elapsed = (now - sent_at).total_seconds()
    mark = (
        PRICE_VERIFY_DEADLINE_SECONDS
        if elapsed < PRICE_VERIFY_DEADLINE_SECONDS
        else PRICE_WRITE_HOLD_SECONDS
    )
    step = timedelta(seconds=PRICE_VERIFY_FIRST_CHECK_SECONDS)
    return min(now + step, sent_at + timedelta(seconds=mark))


def _milestone(write: PriceWrite, now: datetime) -> bool:
    """Эта проверка - отметка 300 или 600 с (ADR 0057, п. 2).

    Отметка 300 - первая проверка после 300 с: её срок `next_verify_at` не позже
    `sent_at + 300` (начальный срок и расписание до 300 с дальше не уходят, а после 300 с
    следующая проверка всегда позже). Отметка 600 - любая проверка при `t >= 600`.
    """
    elapsed = (now - write.sent_at).total_seconds()
    if elapsed >= PRICE_WRITE_HOLD_SECONDS:
        return True
    deadline = write.sent_at + timedelta(seconds=PRICE_VERIFY_DEADLINE_SECONDS)
    return (
        elapsed >= PRICE_VERIFY_DEADLINE_SECONDS
        and write.next_verify_at is not None
        and write.next_verify_at <= deadline
    )


def _between_marks(write: PriceWrite, now: datetime) -> bool:
    """Промежуточная проверка: неподтверждённая запись, 300 <= t < 600, не отметка."""
    elapsed = (now - write.sent_at).total_seconds()
    return (
        write.status != "confirmed"
        and PRICE_VERIFY_DEADLINE_SECONDS <= elapsed < PRICE_WRITE_HOLD_SECONDS
        and not _milestone(write, now)
    )


def _retry_last_check(sent_at: datetime, now: datetime) -> datetime:
    """Повтор сбойной последней проверки: через 30 с, но не позже простоя (900 с)."""
    step = timedelta(seconds=PRICE_VERIFY_FIRST_CHECK_SECONDS)
    return min(now + step, sent_at + timedelta(seconds=EXPIRED_UNCHECKED_SECONDS))


async def verify_open_writes(ctx: SliceContext) -> bool:
    """Проверяет открытые записи магазина (не больше `MAX_VERIFY_PER_SLICE` за слайс).

    Сначала идут все должные проверки, кроме промежуточных (330...570 с), затем промежуточные -
    всё в пределах `MAX_VERIFY_PER_SLICE` (ADR 0057, 0058, Н6).
    После каждой проверки продлевает аренду; `False` - аренда потеряна, слайс должен
    закончиться. Ошибки доступа (`ShopUnavailable`, 429) идут наверх.
    """
    worker = ctx.worker
    shop_id = ctx.shop.id
    now = worker.clock()
    async with worker.database.tenant(ctx.tenant_id) as scope:
        due = list(await scope.price_writes.due_for_verification(shop_id, now))
    first = [w for w in due if not _between_marks(w, now)]
    between = [w for w in due if _between_marks(w, now)]
    batch = (first + between)[:MAX_VERIFY_PER_SLICE]
    for write in batch:
        await _verify_one(ctx, write)
        async with worker.database.tenant(ctx.tenant_id) as scope:
            until = worker.clock() + timedelta(seconds=LEASE_SECONDS)
            renewed = await scope.shops.renew_lease(shop_id, worker.config.worker_id, until)
            await scope.commit()
        if not renewed:
            logger.warning("аренда магазина %s потеряна при подтверждении записей", shop_id)
            return False
    return True


def _has_counted_stock(snapshot: ProductSnapshot) -> bool:
    """Есть ли в чтении снимка точка с остатком не меньше 1: в запись ушёл `stockCount >= 1`."""
    return any(
        point.stock is not None and point.stock >= 1
        for city in snapshot.state.cities
        for point in city.points
    )


def _anomaly_notes(resets: tuple[str, ...], others: tuple[str, ...]) -> list[str]:
    """Примечания журнала: `store_anomalies:<прочие>`, затем `stock_reset:<сбросы>`."""
    notes = [f"store_anomalies:{','.join(others)}"] if others else []
    if resets:
        notes.append(f"stock_reset:{','.join(resets)}")
    return notes


def _split(
    snapshot: ProductSnapshot, verdict: PriceVerification
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Делит аномалии ответа на сброс остатка и прочие: `(resets, others)` (ADR 0037, п. 3в)."""
    anomalies = set(verdict.store_anomalies)
    resets: set[str] = set()
    if verdict.listing is not None:
        resets = set(reset_points(snapshot.state, verdict.listing)) & anomalies
    return tuple(sorted(resets)), tuple(sorted(anomalies - resets))


async def untrack_stock_reset(
    scope: TenantScope, product_id: int, points: tuple[str, ...], now: datetime
) -> bool:
    """Выключает отслеживание товара, у которого сброшен остаток; `False` - уже выключен.

    Предупреждение пишется один раз: повторная обработка выключенного товара ничего не меняет.
    Время и точки сброса (`now`) остаются для уведомления в Telegram (ADR 0038).
    """
    product = await scope.products.get_for_update(product_id)
    if product is None or not product.tracked:
        return False
    product.tracked = False
    product.stock_reset_at = now
    product.stock_reset_points = ",".join(sorted(points))
    logger.warning(
        "товар %s: остаток точек %s стал не указан после записи с остатком, отслеживание выключено",
        product_id,
        ",".join(points),
    )
    return True


async def untrack_write_errors(scope: TenantScope, product: Product, now: datetime) -> bool:
    """Выключает товар после серии итоговых ошибок записи; `False` - уже выключен (ADR 0053).

    Товар уже заблокирован вызывающим. Пометка идёт в сводку Telegram событием
    `product_write_errors`, причина - строкой журнала товара (`reason=write_errors`).
    """
    if not product.tracked:
        return False
    product.tracked = False
    await scope.product_notices.upsert(
        product.id, SaleKind.WRITE_ERRORS, active=True, seen_at=now, handled=False
    )
    if product.current_price is not None:  # цены в журнале не меньше 1
        await scope.price_changes.add(
            product_id=product.id,
            old_price=product.current_price,
            new_price=product.current_price,
            reason=WRITE_ERRORS_REASON,
            result=PriceChangeResult.NO_CHANGE,
        )
    logger.warning(
        "товар %s: Kaspi не применил %s записей подряд, отслеживание выключено",
        product.id,
        PRODUCT_WRITE_ERROR_LIMIT,
    )
    return True


async def untrack_store_anomalies(scope: TenantScope, product: Product, now: datetime) -> bool:
    """Выключает товар, у которого Kaspi изменил склады или остатки; `False` - уже выключен.

    Товар уже заблокирован вызывающим. Магазин не останавливается (ADR 0054, п. 3). Пометка идёт
    в сводку Telegram событием `product_store_anomalies`, причина - строкой журнала товара
    (`reason=store_anomalies`); точки складов записаны в примечании строки этой записи цены.
    Серию ошибок записи не трогает: её обнуляет включение товара владельцем.
    """
    if not product.tracked:
        return False
    product.tracked = False
    await scope.product_notices.upsert(
        product.id, SaleKind.STORE_ANOMALIES, active=True, seen_at=now, handled=False
    )
    if product.current_price is not None:  # цены в журнале не меньше 1
        await scope.price_changes.add(
            product_id=product.id,
            old_price=product.current_price,
            new_price=product.current_price,
            reason=STORE_ANOMALIES_REASON,
            result=PriceChangeResult.NO_CHANGE,
        )
    logger.warning("товар %s: Kaspi изменил склады или остатки, отслеживание выключено", product.id)
    return True


async def record_write_result(
    scope: TenantScope, product: Product, *, ok: bool, now: datetime
) -> None:
    """Учитывает итог записи товара: применена (`ok`) или итоговая ошибка (ADR 0053, 3.3).

    Транзакцию открывает и закрывает вызывающий; он же до вызова блокирует товар
    (`get_for_update`), затем строку `price_write`. Магазин не блокируется и не меняется.

    Применённая запись обнуляет серию товара. Итоговая ошибка у отслеживаемого товара растит
    серию, на пороге выключает товар; у выключенного товара серию не меняет (ADR 0054, п. 4).
    """
    if ok:
        product.write_error_streak = 0
        return
    if not product.tracked:
        return
    streak = product.write_error_streak + 1
    if streak >= PRODUCT_WRITE_ERROR_LIMIT:
        product.write_error_streak = 0
        await untrack_write_errors(scope, product, now)
    else:
        product.write_error_streak = streak


async def _lock_row(
    scope: TenantScope, write: PriceWrite, *, product: bool = False
) -> PriceWrite | None:
    """Блокирует строки в порядке товар, `price_write` и сверяет строку записи.

    Магазин не блокируется (ADR 0054, п. 1). Возвращает свежую строку или `None`, если её
    заменила новая запись, удалили или закрыли: такая проверка устарела и ничего не пишет
    (ADR 0053, 3.6).
    """
    if product:
        await scope.products.get_for_update(write.product_id)
    return await _fresh_row(scope, write)


async def _lock_all(scope: TenantScope, write: PriceWrite) -> tuple[Product, PriceWrite] | None:
    """Как `_lock_row`, но отдаёт товар для `record_write_result` и `untrack_*`."""
    product = await scope.products.get_for_update(write.product_id)
    if product is None:
        return None
    fresh = await _fresh_row(scope, write)
    if fresh is None:
        return None
    return product, fresh


async def _untrack_anomaly(scope: TenantScope, write: PriceWrite, now: datetime) -> bool:
    """`untrack_store_anomalies` по товару записи; товар уже заблокирован вызывающим."""
    product = await scope.products.get_for_update(write.product_id)
    if product is None:
        return False
    return await untrack_store_anomalies(scope, product, now)


async def _fresh_row(scope: TenantScope, write: PriceWrite) -> PriceWrite | None:
    fresh = await scope.price_writes.get_for_update(write.product_id)
    if (
        fresh is None
        or fresh.price_change_id != write.price_change_id
        or fresh.next_verify_at is None
    ):
        logger.info("товар %s: запись заменена или закрыта, проверка отброшена", write.product_id)
        return None
    return fresh


async def _verify_stock(ctx: SliceContext, write: PriceWrite) -> None:
    """Вторая проверка остатков подтверждённой записи с остатком (ADR 0037, раздел 3.4).

    Цена уже учтена первой проверкой: серия ошибок и отметки срока не трогаются. Остаток,
    показанный как «не указан» (сброс), выключает товар из отслеживания; прочие аномалии тоже
    выключают товар, магазин не останавливается (ADR 0054). Журнал получает примечания.
    """
    worker = ctx.worker
    now = worker.clock()
    elapsed = (now - write.sent_at).total_seconds()
    snapshot = snapshot_from_json(write.snapshot)
    expected = {city: int(price) for city, price in write.expected_prices.items()}
    client = worker.client
    try:
        verdict = await ctx.access.cabinet(
            lambda s: client.verify_price(s, snapshot, expected, settled=True)
        )
    except KaspiError as exc:  # проверка не удалась: повтор, пока не прошёл срок запрета
        retry = elapsed < PRICE_WRITE_HOLD_SECONDS
        logger.warning(
            "товар %s: проверка остатков не удалась (%s)%s",
            write.product_id,
            error_label(exc),
            "" if retry else ", проверка остатков не выполнена",
        )
        next_at = now + timedelta(seconds=PRICE_VERIFY_FIRST_CHECK_SECONDS) if retry else None
        async with worker.database.tenant(ctx.tenant_id) as scope:
            if await _lock_row(scope, write) is None:
                return
            await scope.price_writes.set_status(
                write.product_id, "confirmed", next_verify_at=next_at
            )
            await scope.commit()
        return
    if verdict.listing is None:
        logger.warning(
            "товар %s: строка товара не найдена, проверка остатков не выполнена",
            write.product_id,
        )
    resets, others = _split(snapshot, verdict)
    notes = _anomaly_notes(resets, others)
    # порядок блокировок: товар, затем price_write, затем журнал
    async with worker.database.tenant(ctx.tenant_id) as scope:
        if await _lock_row(scope, write, product=bool(resets or others)) is None:
            return
        if resets:
            await untrack_stock_reset(scope, write.product_id, resets, worker.clock())
        if others:
            await _untrack_anomaly(scope, write, now)
        await scope.price_writes.set_status(write.product_id, "confirmed", next_verify_at=None)
        if notes:
            await scope.price_changes.set_result(
                write.price_change_id, PriceChangeResult.APPLIED, "; ".join(notes)
            )
        await scope.commit()


@dataclass(frozen=True)
class _Check:
    """Исход проверки записи, посчитанный до транзакции (без базы)."""

    write: PriceWrite
    verdict: PriceVerification | None
    now: datetime
    elapsed: float
    with_stock: bool
    settled: bool
    defer: bool  # строки товара нет, ошибку не учитывать до последней проверки
    last: bool  # последняя проверка (600 <= t < 900)
    milestone: bool  # отметка 300 или 600 с (до 600 с проверки идут раз в 30 с, ADR 0057)
    resets: tuple[str, ...]
    others: tuple[str, ...]


async def _verify_one(ctx: SliceContext, write: PriceWrite) -> None:
    """Одна проверка записи по 5.5 проекта и ADR 0053.

    Срок 300 с отмечается по времени, а не по успеху проверки; последняя проверка - при
    `600 <= t < 900`; при `t >= 900` (простой обработчика) - `expired` без проверки и без
    ошибки. Серию товара меняют только применение (обнуляет) и итоговая ошибка отслеживаемого
    товара: последняя проверка прошла и не увидела цену. Подтверждённая запись с остатком
    получает вторую проверку остатков на 300 с (ADR 0037). Порядок блокировок в транзакции:
    товар, затем `price_write` и журнал; магазин не блокируется. Каждая транзакция после сети
    сверяет строку записи. Причина выключения товара одна: сброс остатка, затем прочая
    аномалия, затем ошибки записи (ADR 0054, п. 4).
    """
    worker = ctx.worker
    now = worker.clock()
    sent_at = write.sent_at
    elapsed = (now - sent_at).total_seconds()
    if write.status == "confirmed":  # только вторая проверка остатков: цена уже подтверждена
        await _verify_stock(ctx, write)
        return
    if elapsed >= EXPIRED_UNCHECKED_SECONDS:
        async with worker.database.tenant(ctx.tenant_id) as scope:
            if await _lock_row(scope, write) is None:
                return
            await scope.price_writes.set_status(write.product_id, "expired", next_verify_at=None)
            await scope.price_changes.set_result(
                write.price_change_id, PriceChangeResult.UNCONFIRMED, "expired_unchecked"
            )
            await scope.commit()
        return
    snapshot = snapshot_from_json(write.snapshot)
    expected = {city: int(price) for city, price in write.expected_prices.items()}
    client = worker.client
    with_stock = _has_counted_stock(snapshot)
    milestone = _milestone(write, now)
    settled = with_stock and milestone
    verdict = None
    try:
        verdict = await ctx.access.cabinet(
            lambda s: client.verify_price(s, snapshot, expected, settled=settled)
        )
    except KaspiError as exc:  # проверка не удалась: это не «применено»
        logger.warning(
            "товар %s: проверка записи не удалась (%s)", write.product_id, error_label(exc)
        )
    # строки товара нет и запись не применена: возможно, товар снят с продажи (ADR 0050, Н15)
    gone = verdict is not None and not verdict.applied and verdict.listing is None
    last = elapsed >= PRICE_WRITE_HOLD_SECONDS  # последняя проверка выполнена
    off = False
    if gone and milestone:  # чтение - только на отметках 300 и 600 с
        off = await read_off_sale(ctx, snapshot.state.sku) is True
    defer = (
        gone and not off and not last
    )  # пропажа строки: ошибку не учитывать до последней проверки
    resets: tuple[str, ...] = ()
    others: tuple[str, ...] = ()
    if verdict is not None and not off:
        anomalies_seen = (
            elapsed >= PRICE_VERIFY_DEADLINE_SECONDS and settled and bool(verdict.store_anomalies)
        )
        if verdict.applied or anomalies_seen:
            resets, others = _split(snapshot, verdict)
    check = _Check(
        write, verdict, now, elapsed, with_stock, settled, defer, last, milestone, resets, others
    )
    async with worker.database.tenant(ctx.tenant_id) as scope:
        if off:  # товар снят: запись закрыта без ошибки, В3 не приходит (Н6)
            await _close_off_sale(ctx, scope, check)
        elif verdict is not None and verdict.applied:
            await _close_applied(ctx, scope, check)
        elif verdict is not None and last:  # итоговая ошибка: последняя проверка не увидела цену
            await _close_final_error(ctx, scope, check)
        else:
            await _close_pending(ctx, scope, check)


async def _close_off_sale(ctx: SliceContext, scope: TenantScope, check: _Check) -> None:
    write = check.write
    fresh = await _lock_row(scope, write, product=True)
    if fresh is None:
        return
    await untrack_off_sale(scope, write.product_id, ctx.worker.clock())
    await scope.price_writes.set_status(
        write.product_id,
        "expired",
        next_verify_at=None,
        deadline_reported=True,
        error_counted=fresh.error_counted,
    )
    await scope.price_changes.set_result(
        write.price_change_id, PriceChangeResult.UNCONFIRMED, "off_sale"
    )
    await scope.price_changes.clear_notice(
        write.price_change_id, PriceChangeResult.UNCONFIRMED.value
    )
    await scope.price_changes.set_resolved_at(write.price_change_id, ctx.worker.clock())
    await scope.commit()


async def _close_applied(ctx: SliceContext, scope: TenantScope, check: _Check) -> None:
    """Запись применена, в том числе позднее: серия товара обнуляется (Р2)."""
    write = check.write
    locked = await _lock_all(scope, write)
    if locked is None:
        return
    product, fresh = locked
    resets, others = check.resets, check.others
    anomalies = (*resets, *others)
    late = check.elapsed >= PRICE_VERIFY_DEADLINE_SECONDS
    notes = ["late_applied"] if late else []
    notes.extend(_anomaly_notes(resets, others))
    await record_write_result(scope, product, ok=True, now=check.now)
    if resets:  # остаток сброшен: товар выключается из отслеживания (ADR 0037, п. 3в)
        await untrack_stock_reset(scope, write.product_id, resets, ctx.worker.clock())
    if others:  # прочая аномалия складов: товар выключается, магазин нет (ADR 0054)
        await untrack_store_anomalies(scope, product, check.now)
    # запись с остатком, подтверждённая вовремя и без аномалий: вторая проверка на 300 с
    second = check.with_stock and not late and not anomalies
    await scope.price_writes.set_status(
        write.product_id,
        "confirmed",
        next_verify_at=(
            write.sent_at + timedelta(seconds=PRICE_VERIFY_DEADLINE_SECONDS) if second else None
        ),
        deadline_reported=fresh.deadline_reported or late,
    )
    await scope.price_changes.set_result(
        write.price_change_id, PriceChangeResult.APPLIED, "; ".join(notes) or None
    )
    await scope.price_changes.set_resolved_at(write.price_change_id, ctx.worker.clock())
    await scope.commit()


async def _close_final_error(ctx: SliceContext, scope: TenantScope, check: _Check) -> None:
    """Последняя проверка (600 <= t < 900) прошла и не увидела цену: итоговая ошибка."""
    write = check.write
    locked = await _lock_all(scope, write)
    if locked is None:
        return
    product, fresh = locked
    mark_deadline = not fresh.deadline_reported
    # причина одна: сброс остатка, затем прочая аномалия, затем ошибки записи; ошибка
    # выключенного товара не засчитывается (ADR 0054, п. 4)
    resets = await _settled_anomalies(ctx, scope, check)
    if not fresh.error_counted:
        await record_write_result(scope, product, ok=False, now=check.now)
    await scope.price_writes.set_status(
        write.product_id,
        "expired",
        next_verify_at=None,
        deadline_reported=True,
        error_counted=True,
    )
    if mark_deadline or resets:
        await _mark_not_confirmed(scope, write, resets)
    await scope.price_changes.set_resolved_at(write.price_change_id, ctx.worker.clock())
    await scope.commit()


async def _close_pending(ctx: SliceContext, scope: TenantScope, check: _Check) -> None:
    """Запись ещё ждёт: до 300 с, срок 300 с (без ошибки) или сбой последней проверки.

    Ветка `else` (после 300 с) срабатывает и на промежуточной проверке: пометка и сверка остатков
    идут только на отметках, на промежуточной запись лишь получает следующий срок.
    """
    write = check.write
    resets = check.resets
    fresh = await _lock_row(scope, write, product=bool(resets or check.others))
    if fresh is None:
        return
    elapsed = check.elapsed
    if elapsed < PRICE_VERIFY_DEADLINE_SECONDS:
        await scope.price_writes.set_status(
            write.product_id, fresh.status, next_verify_at=_next_check(write.sent_at, check.now)
        )
    elif check.last:  # сбой последней проверки: не ошибка, повтор через 30 с (ADR 0053, 3.2)
        await scope.price_writes.set_status(
            write.product_id,
            fresh.status,
            next_verify_at=_retry_last_check(write.sent_at, check.now),
        )
    else:
        # пометка и сверка остатков - только на отметках; промежуточная проверка их не пишет
        mark_deadline = not fresh.deadline_reported and not check.defer and check.milestone
        resets = await _settled_anomalies(ctx, scope, check)
        await scope.price_writes.set_status(
            write.product_id,
            fresh.status,
            next_verify_at=_next_check(write.sent_at, check.now),
            deadline_reported=fresh.deadline_reported or mark_deadline,
        )
        if mark_deadline or resets:
            await _mark_not_confirmed(scope, write, resets)
    await scope.commit()


async def _settled_anomalies(
    ctx: SliceContext, scope: TenantScope, check: _Check
) -> tuple[str, ...]:
    """Цена не подтверждена, но остатки записи с остатком изменились (ADR 0037, Н15)."""
    write = check.write
    if not (check.settled and check.verdict is not None and check.verdict.store_anomalies):
        return ()
    if check.resets:
        await untrack_stock_reset(scope, write.product_id, check.resets, ctx.worker.clock())
    if check.others:
        logger.warning(
            "товар %s: запись не подтверждена, точки %s не согласуются с записью",
            write.product_id,
            ",".join(check.others),
        )
        await _untrack_anomaly(scope, write, check.now)
    return check.resets


async def _mark_not_confirmed(
    scope: TenantScope, write: PriceWrite, resets: tuple[str, ...]
) -> None:
    await scope.price_changes.set_result(
        write.price_change_id,
        PriceChangeResult.UNCONFIRMED,
        f"not_confirmed; stock_reset:{','.join(resets)}" if resets else "not_confirmed",
    )
