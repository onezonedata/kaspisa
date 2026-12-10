"""Методы репозиториев для шагов уведомлений этапа 30 (часть 2): выборки и изоляция."""

from __future__ import annotations

import uuid
from datetime import timedelta

from db_worker_seed import NOW, insert_product, insert_shop, insert_tenant
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, NotificationKind, TenantId

K = NotificationKind


def _t(tenant: uuid.UUID) -> TenantId:
    return TenantId(tenant)


async def test_list_active_filters_by_kinds_and_unhandled_is_ordered(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    first = await insert_product(connection, tenant, shop)
    second = await insert_product(connection, tenant, shop)
    async with database.tenant(_t(tenant)) as scope:
        repo = scope.product_notices
        await repo.upsert(second, K.PRICE_OUT_OF_BOUNDS, active=True, seen_at=NOW, handled=False)
        await repo.upsert(
            first,
            K.PRICE_OUT_OF_BOUNDS,
            active=True,
            seen_at=NOW + timedelta(seconds=5),
            handled=False,
        )
        await repo.upsert(first, K.NOT_FIRST_PLACE, active=True, seen_at=NOW, handled=True)
        await repo.upsert(first, K.OWN_OFFER_MISSING, active=False, seen_at=NOW, handled=False)
        await scope.commit()
    async with database.tenant(_t(tenant)) as scope:
        repo = scope.product_notices
        only = await repo.list_active([K.PRICE_OUT_OF_BOUNDS, K.OWN_OFFER_MISSING])
        assert {(r.product_id, r.kind) for r in only} == {
            (first, K.PRICE_OUT_OF_BOUNDS.value),
            (second, K.PRICE_OUT_OF_BOUNDS.value),
        }
        assert len(await repo.list_active()) == 3
        waiting = await repo.list_unhandled(K.PRICE_OUT_OF_BOUNDS)
        assert [r.product_id for r in waiting] == [second, first]  # по `seen_at`
        assert await repo.list_unhandled(K.NOT_FIRST_PLACE) == []
    async with database.tenant(_t(other)) as scope:
        assert await scope.product_notices.list_unhandled(K.PRICE_OUT_OF_BOUNDS) == []
        assert await scope.product_notices.list_active([K.PRICE_OUT_OF_BOUNDS]) == []


async def test_notice_row_reads_one_product_of_own_tenant(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    async with database.tenant(_t(tenant)) as scope:
        found = await scope.products.notice_row(product)
        assert found is not None
        assert (found.id, found.shop_id) == (product, shop)
        assert await scope.products.notice_row(product + 10_000) is None
    async with database.tenant(_t(other)) as scope:
        assert await scope.products.notice_row(product) is None
