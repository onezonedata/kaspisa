"""Методы репозиториев для сводки этапа 30 (часть 3): отметка отправки, недавние отправки."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from db_worker_seed import (
    NOW,
    ago,
    insert_change,
    insert_product,
    insert_shop,
    insert_tenant,
    scalar,
)
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, NotificationKind, TenantId

K = NotificationKind


def _t(tenant: uuid.UUID) -> TenantId:
    return TenantId(tenant)


async def test_record_sent_creates_inactive_row_and_keeps_state_of_existing(
    database: Database, connection: AsyncConnection
) -> None:
    """`record_sent`: события без состояния - неактивная строка с `sent_at`; у Г7 `active` цел."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    async with database.tenant(_t(tenant)) as scope:
        repo = scope.product_notices
        await repo.record_sent(product, K.RECOMMENDED_NO_COMPETITORS, NOW)
        await repo.upsert(product, K.NOT_FIRST_PLACE, active=True, seen_at=NOW, handled=True)
        await repo.record_sent(product, K.NOT_FIRST_PLACE, NOW + timedelta(seconds=5))
        await scope.commit()
    async with database.tenant(_t(tenant)) as scope:
        repo = scope.product_notices
        event = await repo.get(product, K.RECOMMENDED_NO_COMPETITORS)
        assert event is not None
        assert (event.active, event.handled, event.sent_at) == (False, True, NOW)
        place = await repo.get(product, K.NOT_FIRST_PLACE)
        assert place is not None
        assert (place.active, place.sent_at) == (True, NOW + timedelta(seconds=5))


async def test_recent_sent_returns_only_own_tenant_rows_after_the_moment(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    other_shop = await insert_shop(connection, other)
    product = await insert_product(connection, tenant, shop)
    foreign = await insert_product(connection, other, other_shop)
    async with database.tenant(_t(tenant)) as scope:
        await scope.product_notices.record_sent(product, K.MIN_FLOOR, ago(100))
        await scope.product_notices.record_sent(product, K.CAPPED_AT_RECOMMENDED, ago(5000))
        await scope.commit()
    async with database.tenant(_t(other)) as scope:
        await scope.product_notices.record_sent(foreign, K.MIN_FLOOR, ago(100))
        await scope.commit()
    async with database.tenant(_t(tenant)) as scope:
        found = await scope.product_notices.recent_sent(ago(3600))
    assert found == {(product, K.MIN_FLOOR.value): ago(100)}


async def test_restore_notice_sets_flag_only_in_own_tenant(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    change = await insert_change(connection, tenant, shop, product, result="unconfirmed")
    sql = "SELECT notify_pending FROM price_change WHERE id = :i"
    assert await scalar(connection, sql, i=change) is False
    async with database.tenant(_t(other)) as scope:
        assert not await scope.price_changes.restore_notice(change, "unconfirmed")
        await scope.commit()
    assert await scalar(connection, sql, i=change) is False
    async with database.tenant(_t(tenant)) as scope:
        assert not await scope.price_changes.restore_notice(change, "applied")  # итог иной
        assert await scope.price_changes.restore_notice(change, "unconfirmed")
        await scope.commit()
    assert await scalar(connection, sql, i=change) is True


async def test_delete_stale_keeps_recently_sent_event_rows(
    database: Database, connection: AsyncConnection
) -> None:
    """Строка события с недавней отправкой переживает чистку и держит дрожание."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    async with database.tenant(_t(tenant)) as scope:
        await scope.product_notices.record_sent(product, K.MIN_FLOOR, ago(100))
        await scope.product_notices.record_sent(product, K.CAPPED_AT_RECOMMENDED, ago(5000))
        removed: Any = await scope.product_notices.delete_stale(ago(3600))
        assert removed == 1
        await scope.commit()
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.product_notices.get(product, K.MIN_FLOOR) is not None
        assert await scope.product_notices.get(product, K.CAPPED_AT_RECOMMENDED) is None
