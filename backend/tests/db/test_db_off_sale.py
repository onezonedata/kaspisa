"""Т7–Т9 этапа 31: ограничения, счёт, `hide_absent` и виды-события `SaleKind` (ADR 0050)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from db_worker_seed import NOW, insert_product, insert_shop, insert_tenant
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, NotFoundError, SaleKind, TenantId

LATER = NOW + timedelta(hours=1)


def _t(tenant: uuid.UUID) -> TenantId:
    return TenantId(tenant)


async def _set(conn: AsyncConnection, product: int, sql: str) -> None:
    # SQL задаёт тест, не пользователь
    await conn.execute(text(f"UPDATE product SET {sql} WHERE id = :p"), {"p": product, "n": NOW})


async def _row(conn: AsyncConnection, product: int) -> tuple[Any, ...]:
    result = await conn.execute(
        text("SELECT off_sale_at, tracked FROM product WHERE id = :p"),
        {"p": product},
    )
    return tuple(result.one())


async def test_tracked_product_cannot_be_off_sale(connection: AsyncConnection) -> None:
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop, tracked=True)
    with pytest.raises(IntegrityError, match="off_sale_not_tracked"):
        async with connection.begin_nested():
            await _set(connection, product, "off_sale_at = :n")


async def test_counts_exclude_off_sale_and_other_scopes(
    database: Database, connection: AsyncConnection
) -> None:
    """Т8: 5 товаров, 2 отслеживаются, 2 скрыты -> (3, 2); скрытых 2; чужие не считаются."""
    tenant = await insert_tenant(connection)
    other_tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    other_shop = await insert_shop(connection, tenant)
    foreign_shop = await insert_shop(connection, other_tenant)
    for index in range(5):
        product = await insert_product(connection, tenant, shop, tracked=index < 2)
        if index >= 3:
            await _set(connection, product, "off_sale_at = :n")
    hidden_elsewhere = await insert_product(connection, tenant, other_shop, tracked=False)
    await _set(connection, hidden_elsewhere, "off_sale_at = :n")
    foreign = await insert_product(connection, other_tenant, foreign_shop, tracked=False)
    await _set(connection, foreign, "off_sale_at = :n")
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.products.count_for_shop(shop) == (3, 2)
        assert await scope.products.count_off_sale(shop) == 2
        assert await scope.products.count_off_sale(other_shop) == 1
        assert await scope.products.count_off_sale(foreign_shop) == 0
        assert await scope.products.count_for_shop(foreign_shop) == (0, 0)


async def test_hide_absent_hides_untracked_absent_at_once(
    database: Database, connection: AsyncConnection
) -> None:
    """Т9: A скрывается сразу, C (отслеживается), D (скрыт ранее) и E (в выдаче) не меняются."""
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    a = await insert_product(connection, tenant, shop, tracked=False)
    c = await insert_product(connection, tenant, shop, tracked=True)
    d = await insert_product(connection, tenant, shop, tracked=False)
    e = await insert_product(connection, tenant, shop, tracked=False)
    await _set(connection, d, "off_sale_at = :n")
    sku_e = (
        await connection.execute(text("SELECT sku FROM product WHERE id = :p"), {"p": e})
    ).scalar_one()
    async with database.tenant(_t(tenant)) as scope:
        hidden = await scope.products.hide_absent(shop, [sku_e], LATER)
        await scope.commit()
    assert hidden == [a]
    assert await _row(connection, a) == (LATER, False)
    assert await _row(connection, c) == (None, True)
    assert await _row(connection, d) == (NOW, False)
    assert await _row(connection, e) == (None, False)


async def test_hide_absent_is_scoped_to_tenant_and_shop(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other_tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    other_shop = await insert_shop(connection, tenant)
    foreign_shop = await insert_shop(connection, other_tenant)
    mine = await insert_product(connection, tenant, shop, tracked=False)
    sibling = await insert_product(connection, tenant, other_shop, tracked=False)
    foreign = await insert_product(connection, other_tenant, foreign_shop, tracked=False)
    async with database.tenant(_t(tenant)) as scope:
        assert await scope.products.hide_absent(shop, [], LATER) == [mine]
        assert await scope.products.hide_absent(foreign_shop, [], LATER) == []
        await scope.commit()
    assert (await _row(connection, mine))[0] == LATER
    assert (await _row(connection, sibling))[0] is None
    assert (await _row(connection, foreign))[0] is None


async def test_mark_availability_checked_is_tenant_scoped(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    async with database.tenant(_t(other)) as scope:
        with pytest.raises(NotFoundError):
            await scope.products.mark_availability_checked(product, LATER)
    async with database.tenant(_t(tenant)) as scope:
        await scope.products.mark_availability_checked(product, LATER)
        await scope.commit()
    stored = (
        await connection.execute(
            text("SELECT availability_checked_at FROM product WHERE id = :p"), {"p": product}
        )
    ).scalar_one()
    assert stored == LATER


async def test_sale_kinds_go_through_notice_repository(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop, tracked=False)
    sent = datetime(2030, 1, 1, 13, 0, tzinfo=UTC)
    async with database.tenant(_t(tenant)) as scope:
        notices = scope.product_notices
        for kind in SaleKind:
            await notices.upsert(product, kind, active=True, seen_at=NOW, handled=False)
        listed = await notices.list_active(set(SaleKind))
        assert {row.kind for row in listed} == {kind.value for kind in SaleKind}
        assert len(await notices.list_unhandled(SaleKind.OFF_SALE)) == 1
        await notices.mark_handled(product, SaleKind.OFF_SALE, sent_at=sent)
        await notices.deactivate(product, SaleKind.OFF_SALE)
        row = await notices.get(product, SaleKind.OFF_SALE)
        assert row is not None
        assert (row.active, row.handled, row.sent_at) == (False, True, sent)
        assert {r.kind for r in await notices.list_active(set(SaleKind))} == {
            SaleKind.BACK.value,
            SaleKind.NEW.value,
            SaleKind.WRITE_ERRORS.value,
            SaleKind.STORE_ANOMALIES.value,
        }
