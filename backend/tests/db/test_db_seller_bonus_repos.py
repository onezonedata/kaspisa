"""Этап 29: последнее отправленное изменение товара и столбец меток (ADR 0048)."""

from __future__ import annotations

import uuid
from datetime import datetime

from db_worker_seed import ago, insert_product, insert_shop, insert_tenant
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, TenantId
from kaspisa.pricing import Unreachable


async def _change(
    conn: AsyncConnection,
    tenant: uuid.UUID,
    shop: uuid.UUID,
    product: int,
    *,
    reason: str,
    result: str,
    old: int,
    new: int,
    created_at: datetime,
) -> int:
    row = await conn.execute(
        text(
            "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
            "new_price, reason, result) VALUES (:t, :s, :p, :c, :o, :n, :r, :res) RETURNING id"
        ),
        {
            "t": tenant,
            "s": shop,
            "p": product,
            "c": created_at,
            "o": old,
            "n": new,
            "r": reason,
            "res": result,
        },
    )
    return int(row.scalar_one())


async def test_last_sent_is_latest_applied_or_unconfirmed_of_own_product(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    other_tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    neighbour = await insert_product(connection, tenant, shop)
    t = TenantId(tenant)
    async with database.tenant(t) as scope:
        assert await scope.price_changes.last_sent(product) is None

    await _change(
        connection, tenant, shop, product,
        reason="undercut_first", result="applied", old=100, new=90, created_at=ago(900),
    )  # fmt: skip
    wanted = await _change(
        connection, tenant, shop, product,
        reason="bonus_step_down", result="unconfirmed", old=90, new=89, created_at=ago(600),
    )  # fmt: skip
    # не отправленные и чужие строки последней отправкой не бывают
    for reason, result, item in (
        ("x", "dry_run", product),
        ("x", "failed", product),
        ("x", "no_change", product),
        ("y", "applied", neighbour),
    ):
        new = 89 if result == "no_change" else 80
        await _change(
            connection, tenant, shop, item,
            reason=reason, result=result, old=89, new=new, created_at=ago(10),
        )  # fmt: skip
    async with database.tenant(t) as scope:
        found = await scope.price_changes.last_sent(product)
        assert found is not None
        assert (found.id, found.reason, found.new_price) == (wanted, "bonus_step_down", 89)
    async with database.tenant(TenantId(other_tenant)) as scope:
        # изоляция арендаторов: чужой товар по его номеру не виден
        assert await scope.price_changes.last_sent(product) is None


async def test_bonus_unreachable_defaults_empty_and_is_written_only_when_given(
    database: Database, connection: AsyncConnection
) -> None:
    tenant = await insert_tenant(connection)
    shop = await insert_shop(connection, tenant)
    product = await insert_product(connection, tenant, shop)
    t = TenantId(tenant)

    async def stored() -> object:
        row = await connection.execute(
            text("SELECT bonus_unreachable FROM product WHERE id = :i"), {"i": product}
        )
        return row.scalar_one()

    assert await stored() == []
    marks = [Unreachable("k", 1220, 1100)]
    async with database.tenant(t) as scope:
        await scope.products.record_observation(
            product,
            current_price=1100,
            position=2,
            position_over=None,
            competitors_count=2,
            first_place_price=1100,
            decision_reason=None,
            decision_target_price=None,
            checked_at=ago(0),
            bonus_unreachable=marks,
        )
        await scope.commit()
    assert await stored() == [{"merchant_id": "k", "price": 1220, "min_price": 1100}]
    async with database.tenant(t) as scope:  # None - столбец не трогать
        await scope.products.record_observation(
            product,
            current_price=1100,
            position=2,
            position_over=None,
            competitors_count=2,
            first_place_price=1100,
            decision_reason=None,
            decision_target_price=None,
            checked_at=ago(0),
        )
        await scope.commit()
    assert await stored() == [{"merchant_id": "k", "price": 1220, "min_price": 1100}]
    async with database.tenant(t) as scope:  # пустой список - очистить
        await scope.products.record_observation(
            product,
            current_price=1100,
            position=2,
            position_over=None,
            competitors_count=2,
            first_place_price=1100,
            decision_reason=None,
            decision_target_price=None,
            checked_at=ago(0),
            bonus_unreachable=[],
        )
        await scope.commit()
    assert await stored() == []
