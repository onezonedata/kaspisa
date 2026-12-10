"""Т5–Т10 этапа 30: данные для уведомлений в репозиториях (ADR 0049)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from db_worker_seed import (
    NOW,
    ago,
    insert_change,
    insert_product,
    insert_shop,
    insert_tenant,
    insert_write,
    scalar,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import (
    ConstraintViolationError,
    Database,
    NotificationKind,
    PriceChangeResult,
    SkipReason,
    TenantId,
)


def _t(tenant: uuid.UUID) -> TenantId:
    return TenantId(tenant)


async def _add(
    database: Database,
    tenant: uuid.UUID,
    product: int,
    result: PriceChangeResult,
    place: int | None = None,
) -> int:
    async with database.tenant(_t(tenant)) as scope:
        change = await scope.price_changes.add(
            product_id=product,
            old_price=100,
            new_price=100 if result is PriceChangeResult.NO_CHANGE else 90,
            reason="undercut_first",
            result=result,
            place=place,
        )
        await scope.commit()
        return change.id


# --- Т5, Т6 ---


@pytest.mark.parametrize(
    ("result", "pending"),
    [
        (PriceChangeResult.UNCONFIRMED, True),
        (PriceChangeResult.DRY_RUN, False),
        (PriceChangeResult.FAILED, False),
        (PriceChangeResult.NO_CHANGE, False),
    ],
)
async def test_add_sets_pending_only_for_unconfirmed_and_copies_min_price(
    result: PriceChangeResult,
    pending: bool,
    database: Database,
    connection: AsyncConnection,
) -> None:
    """Т5: признак «ждёт уведомления» — только у отправленной записи; минимум берётся из товара."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop, min_price=120)
    change = await _add(database, tenant, product, result)
    row = (
        await connection.execute(
            text("SELECT notify_pending, min_price FROM price_change WHERE id = :i"), {"i": change}
        )
    ).one()
    assert tuple(row) == (pending, 120)


async def test_add_min_price_is_none_when_product_has_no_minimum(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop, min_price=None, max_price=None)
    change = await _add(database, tenant, product, PriceChangeResult.UNCONFIRMED)
    sql = "SELECT min_price FROM price_change WHERE id = :i"
    assert await scalar(connection, sql, i=change) is None


async def test_add_keeps_place_and_leaves_it_empty_by_default(
    database: Database, connection: AsyncConnection
) -> None:
    """Т6: `place` сохраняется; без него столбец пуст."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    with_place = await _add(database, tenant, product, PriceChangeResult.UNCONFIRMED, place=2)
    without = await _add(database, tenant, product, PriceChangeResult.UNCONFIRMED)
    sql = "SELECT place FROM price_change WHERE id = :i"
    assert await scalar(connection, sql, i=with_place) == 2
    assert await scalar(connection, sql, i=without) is None


# --- Т7 ---


async def test_record_skip_keeps_series_start_inside_a_class_and_restarts_between_classes(
    database: Database, connection: AsyncConnection
) -> None:
    """Т7: начало серии пропусков живёт, пока причина того же класса; сброс — наблюдением."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    sql = "SELECT skip_since FROM product WHERE id = :i"
    first, second, third, fourth, fifth = (NOW + timedelta(minutes=m) for m in range(5))

    async def skip(reason: SkipReason, at: object) -> None:
        async with database.tenant(_t(tenant)) as scope:
            await scope.products.record_skip(product, reason, at)  # type: ignore[arg-type]
            await scope.commit()

    assert await scalar(connection, sql, i=product) is None
    await skip(SkipReason.KASPI_ERROR, first)
    assert await scalar(connection, sql, i=product) == first
    await skip(SkipReason.KASPI_ERROR, second)  # та же причина
    assert await scalar(connection, sql, i=product) == first
    await skip(SkipReason.OWN_PRICE_UNKNOWN, third)  # другая причина того же класса
    assert await scalar(connection, sql, i=product) == first
    await skip(SkipReason.LISTING_MISSING, fourth)  # другой класс
    assert await scalar(connection, sql, i=product) == fourth
    await skip(SkipReason.LISTING_MISSING, fifth)
    assert await scalar(connection, sql, i=product) == fourth
    await skip(SkipReason.KASPI_ERROR, fifth)  # обратно в другой класс
    assert await scalar(connection, sql, i=product) == fifth
    async with database.tenant(_t(tenant)) as scope:
        await scope.products.touch_checked(product, fifth)
        await scope.commit()
    assert await scalar(connection, sql, i=product) == fifth  # `touch_checked` серию не трогает
    async with database.tenant(_t(tenant)) as scope:
        await scope.products.record_observation(
            product,
            current_price=100,
            position=1,
            position_over=None,
            competitors_count=1,
            first_place_price=100,
            decision_reason="hold_first",
            decision_target_price=None,
            checked_at=fifth,
        )
        await scope.commit()
    assert await scalar(connection, sql, i=product) is None
    reason_sql = "SELECT skip_reason FROM product WHERE id = :i"
    assert await scalar(connection, reason_sql, i=product) is None


# --- notice_rows ---


async def test_notice_rows_return_tracked_products_of_own_tenant_only(
    database: Database, connection: AsyncConnection
) -> None:
    """`notice_rows`: только отслеживаемые товары своего арендатора, нужные столбцы."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    other_shop = await insert_shop(connection, other)
    tracked = await insert_product(connection, tenant, shop, min_price=100, max_price=200)
    await insert_product(connection, tenant, shop, tracked=False)
    await insert_product(connection, other, other_shop)
    await connection.execute(
        text(
            "UPDATE product SET current_price = 90, decision_reason = 'out_of_bounds', "
            "refusal_reason = 'permanent:preorder' WHERE id = :i"
        ),
        {"i": tracked},
    )
    async with database.tenant(_t(tenant)) as scope:
        rows = await scope.products.notice_rows()
    assert len(rows) == 1
    row = rows[0]
    assert (row.id, row.shop_id, row.tracked) == (tracked, shop, True)
    assert (row.min_price, row.max_price, row.current_price) == (100, 200, 90)
    assert (row.decision_reason, row.decision_place) == ("out_of_bounds", None)
    assert (row.skip_reason, row.skip_since) == (None, None)
    assert row.refusal_reason == "permanent:preorder"
    async with database.tenant(_t(other)) as scope:
        assert [r.shop_id for r in await scope.products.notice_rows()] == [other_shop]


# --- Т8 ---


async def _pending(connection: AsyncConnection, change: int) -> None:
    await connection.execute(
        text("UPDATE price_change SET notify_pending = true WHERE id = :i"), {"i": change}
    )


async def test_pending_notices_shows_open_hold_in_one_statement_and_isolates_tenants(
    database: Database, connection: AsyncConnection
) -> None:
    """Т8: «запрет открыт» — для sending, receipt, unknown; чужой арендатор ничего не видит."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    expected: dict[int, bool] = {}
    for status in ("sending", "receipt", "unknown", "confirmed", "expired"):
        product = await insert_product(connection, tenant, shop)
        change = await insert_write(connection, tenant, shop, product, status=status)
        await _pending(connection, change)
        expected[change] = status in {"sending", "receipt", "unknown"}
    lonely = await insert_product(connection, tenant, shop)
    removed = await insert_change(connection, tenant, shop, lonely)
    await _pending(connection, removed)  # строки запрета нет
    expected[removed] = False
    await insert_change(connection, tenant, shop, await insert_product(connection, tenant, shop))
    # не ждёт: признак не стоит
    async with database.tenant(_t(tenant)) as scope:
        rows = await scope.price_changes.pending_notices(100)
        assert [row.change.id for row in rows] == sorted(expected)  # по возрастанию id
        assert {row.change.id: row.hold_open for row in rows} == expected
        assert [row.change.id for row in await scope.price_changes.pending_notices(2)] == sorted(
            expected
        )[:2]
    async with database.tenant(_t(other)) as scope:
        assert await scope.price_changes.pending_notices(100) == []


async def test_clear_notice_is_conditional_on_result_and_tenant(
    database: Database, connection: AsyncConnection
) -> None:
    """Т8: `clear_notice` снимает признак только при прежнем итоге и только у своего арендатора."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    change = await insert_change(connection, tenant, shop, product, result="unconfirmed")
    await _pending(connection, change)
    sql = "SELECT notify_pending FROM price_change WHERE id = :i"
    async with database.tenant(_t(other)) as scope:
        assert not await scope.price_changes.clear_notice(change, "unconfirmed")
    async with database.tenant(_t(tenant)) as scope:
        await connection.execute(
            text("UPDATE price_change SET result = 'applied' WHERE id = :i"), {"i": change}
        )
        assert not await scope.price_changes.clear_notice(change, "unconfirmed")  # итог сменился
    assert await scalar(connection, sql, i=change) is True
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.price_changes.clear_notice(change, "applied")
        assert not await scope.price_changes.clear_notice(change, "applied")  # уже снят
        await scope.commit()
    assert await scalar(connection, sql, i=change) is False


async def test_applied_since_returns_applied_rows_of_own_shop_after_the_moment(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    await insert_change(connection, tenant, shop, product, result="applied", created_at=ago(900))
    fresh = await insert_change(
        connection, tenant, shop, product, result="applied", created_at=ago(100)
    )
    await insert_change(connection, tenant, shop, product, result="failed", created_at=ago(100))
    async with database.tenant(_t(tenant)) as scope:
        rows = await scope.price_changes.applied_since(shop, ago(500))
        assert [row.id for row in rows] == [fresh]
    async with database.tenant(_t(other)) as scope:
        assert await scope.price_changes.applied_since(shop, ago(10_000)) == []


# --- Т9 ---


async def test_product_notice_repository_works_inside_one_tenant(
    database: Database, connection: AsyncConnection
) -> None:
    """Т9: запись, чтение, правка и удаление строк `product_notice` — только в своём арендаторе."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    kind = NotificationKind.STOCK_RESET
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.product_notices.get(product, kind) is None
        await scope.product_notices.upsert(product, kind, active=True, seen_at=NOW, handled=False)
        row = await scope.product_notices.get(product, kind)
        assert row is not None
        assert (row.active, row.seen_at, row.handled, row.sent_at) == (True, NOW, False, None)
        assert [r.product_id for r in await scope.product_notices.list_active()] == [product]
        await scope.product_notices.mark_handled(product, kind, sent_at=NOW)
        await scope.product_notices.upsert(
            product, kind, active=True, seen_at=NOW, handled=True
        )  # `sent_at` не затирается
        row = await scope.product_notices.get(product, kind)
        assert row is not None
        assert (row.handled, row.sent_at) == (True, NOW)
        await scope.product_notices.deactivate(product, kind)
        assert await scope.product_notices.list_active() == []
        await scope.commit()
    async with database.tenant(_t(other)) as scope:
        assert await scope.product_notices.get(product, kind) is None
        assert await scope.product_notices.list_active() == []
        await scope.product_notices.deactivate(product, kind)  # чужая строка не меняется
        assert await scope.product_notices.delete_stale(NOW + timedelta(days=1)) == 0
        with pytest.raises(ConstraintViolationError):  # чужого товара у арендатора нет
            await scope.product_notices.upsert(
                product, kind, active=True, seen_at=NOW, handled=False
            )
    async with database.tenant(_t(tenant)) as scope:
        row = await scope.product_notices.get(product, kind)
        assert row is not None
        assert row.active is False
        # неактивная строка с `sent_at` не старше порога остаётся, старше — удаляется
        assert await scope.product_notices.delete_stale(NOW - timedelta(hours=1)) == 0
        assert await scope.product_notices.delete_stale(NOW + timedelta(hours=1)) == 1
        assert await scope.product_notices.get(product, kind) is None


async def test_notification_state_repository_works_inside_one_tenant(
    database: Database, connection: AsyncConnection
) -> None:
    """Т9: `notification_state`: создание один раз, чтение, правка и удаление своей строки."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    later = NOW + timedelta(minutes=5)
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.notification_state.get() is None
        assert await scope.notification_state.create(NOW) is True
        assert await scope.notification_state.create(later) is False  # посев один раз
        state = await scope.notification_state.get()
        assert state is not None
        assert (state.observed_at, state.digest_at, state.daily_on) == (NOW, None, None)
        await scope.notification_state.set_observed_at(later)
        await scope.notification_state.set_digest_at(later)
        await scope.notification_state.set_daily_on(later.date())
        await scope.commit()
    async with database.tenant(_t(other)) as scope:
        assert await scope.notification_state.get() is None
        await scope.notification_state.set_observed_at(later)  # чужая строка не меняется
        assert await scope.notification_state.delete() is False
        await scope.commit()
    async with database.tenant(_t(tenant)) as scope:
        state = await scope.notification_state.get()
        assert state is not None
        assert (state.observed_at, state.digest_at, state.daily_on) == (
            later,
            later,
            later.date(),
        )
        assert await scope.notification_state.delete() is True
        assert await scope.notification_state.get() is None


# --- Т81 ---


async def test_touch_worker_marks_only_own_tenant_shops_and_all_tenants_are_listed(
    database: Database, connection: AsyncConnection
) -> None:
    """Т81: `touch_worker` арендатора А не меняет магазин арендатора Б; список арендаторов полон."""
    first = await insert_tenant(connection)
    second = await insert_tenant(connection)
    shop_a = await insert_shop(connection, first)
    shop_a2 = await insert_shop(connection, first, state="not_connected", merchant_uid=None)
    shop_b = await insert_shop(connection, second)
    await connection.execute(text("UPDATE shop SET worker_seen_at = :s"), {"s": ago(5000)})
    async with database.tenant(_t(first)) as scope:
        await scope.shops.touch_worker(NOW)
        await scope.commit()
    sql = "SELECT worker_seen_at FROM shop WHERE id = :i"
    assert await scalar(connection, sql, i=shop_a) == NOW
    assert await scalar(connection, sql, i=shop_a2) == NOW  # все магазины своего арендатора
    assert await scalar(connection, sql, i=shop_b) == ago(5000)
    async with database.system() as system:
        assert {first, second} <= set(await system.all_tenants())


# --- Т10 ---


async def test_episode_keys_are_not_set_when_the_episode_changed(
    database: Database, connection: AsyncConnection
) -> None:
    """Т10: ключи эпизодов Б2–Б4 ставятся условно: сменившийся эпизод ключ не получает."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant, catalog_synced_at=None)
    changed, seen, synced = ago(600), ago(900), ago(5000)
    await connection.execute(
        text(
            "UPDATE shop SET connection_changed_at = :c, worker_seen_at = :w, "
            "catalog_synced_at = :s, catalog_retry_at = :r WHERE id = :i"
        ),
        {"c": changed, "w": seen, "s": synced, "r": ago(10), "i": shop},
    )
    sql = "SELECT reauth_notified_at, idle_notified_at, catalog_notified_at FROM shop WHERE id = :i"

    async def keys() -> tuple[object, ...]:
        return tuple((await connection.execute(text(sql), {"i": shop})).one())

    async with database.tenant(_t(other)) as scope:  # чужой арендатор
        assert not await scope.shops.mark_reauth_notified(shop, changed)
        assert not await scope.shops.mark_idle_notified(shop, seen)
        assert not await scope.shops.mark_catalog_notified(shop, NOW, synced)
    assert await keys() == (None, None, None)
    async with database.tenant(_t(tenant)) as scope:
        assert not await scope.shops.mark_reauth_notified(shop, ago(1))  # эпизод сменился
        assert not await scope.shops.mark_idle_notified(shop, ago(1))
        assert not await scope.shops.mark_catalog_notified(shop, NOW, ago(1))
        assert not await scope.shops.mark_catalog_notified(shop, NOW, None)
    assert await keys() == (None, None, None)
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.shops.mark_reauth_notified(shop, changed)
        assert await scope.shops.mark_idle_notified(shop, seen)
        assert await scope.shops.mark_catalog_notified(shop, NOW, synced)
        await scope.commit()
    assert await keys() == (changed, seen, NOW)
    await connection.execute(
        text("UPDATE shop SET catalog_retry_at = NULL WHERE id = :i"), {"i": shop}
    )
    async with database.tenant(_t(tenant)) as scope:  # сбой каталога прошёл: ключ не нужен
        assert not await scope.shops.mark_catalog_notified(shop, NOW, synced)
