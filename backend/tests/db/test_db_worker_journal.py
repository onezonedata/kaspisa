"""Журнал цен для обработчика: были ли отправки товара после момента (серия временных отказов)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from db_worker_seed import NOW, ago, insert_change, insert_product, insert_shop, insert_tenant
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, NotFoundError, TenantId


def _t(tenant: uuid.UUID) -> TenantId:
    return TenantId(tenant)


async def test_has_sent_since_counts_only_sent_rows_of_own_product(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other_tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    neighbour = await insert_product(connection, tenant, shop)
    await insert_change(connection, tenant, shop, product, result="failed", created_at=ago(10))
    await insert_change(connection, tenant, shop, product, result="dry_run", created_at=ago(10))
    await insert_change(connection, tenant, shop, neighbour, result="applied", created_at=ago(10))
    await insert_change(connection, tenant, shop, product, result="applied", created_at=ago(500))
    async with database.tenant(_t(tenant)) as scope:
        assert not await scope.price_changes.has_sent_since(product, ago(300))
        assert await scope.price_changes.has_sent_since(product, ago(501))
    await insert_change(connection, tenant, shop, product, result="unconfirmed", created_at=ago(5))
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.price_changes.has_sent_since(product, ago(300))
        assert not await scope.price_changes.has_sent_since(product, ago(5))  # строго после
    async with database.tenant(_t(other_tenant)) as scope:
        assert not await scope.price_changes.has_sent_since(product, ago(10_000))


async def _resolved_at(connection: AsyncConnection, change: int) -> datetime | None:
    row = await connection.execute(
        text("SELECT resolved_at FROM price_change WHERE id = :c"), {"c": change}
    )
    found: datetime | None = row.scalar_one()
    return found


async def test_set_resolved_at_is_never_before_created_at(
    database: Database, connection: AsyncConnection
) -> None:
    """Т7: часы позади `created_at` (другой экземпляр обработчика): время не раньше отправки."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    change = await insert_change(connection, tenant, shop, product, created_at=NOW)
    async with database.tenant(_t(tenant)) as scope:
        await scope.price_changes.set_resolved_at(change, NOW - timedelta(seconds=5))
        await scope.commit()
    assert await _resolved_at(connection, change) == NOW


async def test_set_resolved_at_keeps_the_first_time(
    database: Database, connection: AsyncConnection
) -> None:
    """Т8: повторный вызов время не меняет и ошибки не даёт."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    change = await insert_change(connection, tenant, shop, product, created_at=NOW)
    async with database.tenant(_t(tenant)) as scope:
        await scope.price_changes.set_resolved_at(change, NOW + timedelta(seconds=30))
        await scope.price_changes.set_resolved_at(change, NOW + timedelta(seconds=90))
        await scope.commit()
    assert await _resolved_at(connection, change) == NOW + timedelta(seconds=30)


async def test_set_resolved_at_of_foreign_tenant_is_not_found(
    database: Database, connection: AsyncConnection
) -> None:
    """Т10: строка чужого арендатора не находится и не меняется."""
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    change = await insert_change(connection, tenant, shop, product, created_at=NOW)
    async with database.tenant(_t(other)) as scope:
        with pytest.raises(NotFoundError):
            await scope.price_changes.set_resolved_at(change, NOW + timedelta(seconds=30))
    assert await _resolved_at(connection, change) is None
