"""Т46 этапа 31: `hide_absent` не ждёт строки, которые держит правка пользователя (SKIP LOCKED)."""

from __future__ import annotations

import asyncio
import uuid

from db_worker_seed import NOW, insert_product, insert_shop, insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from kaspisa.db import Database, TenantId


async def _seed(engine: AsyncEngine, count: int) -> tuple[uuid.UUID, uuid.UUID, list[int]]:
    async with engine.begin() as conn:
        tenant = await insert_tenant(conn)
        shop = await insert_shop(conn, tenant)
        ids = [await insert_product(conn, tenant, shop, tracked=False) for _ in range(count)]
    return tenant, shop, ids


async def _absent(engine: AsyncEngine, ids: list[int]) -> dict[int, tuple[bool, bool]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT id, tracked, off_sale_at IS NOT NULL FROM product WHERE id = ANY(:i)"),
            {"i": ids},
        )
        return {row[0]: (row[1], row[2]) for row in rows}


async def test_hide_absent_skips_row_held_by_patch(
    committed_database: Database, database_url: str
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        tenant, shop, ids = await _seed(engine, 2)
        async with (
            committed_database.tenant(TenantId(tenant)) as patch,
            committed_database.tenant(TenantId(tenant)) as loader,
        ):
            held = await patch.products.get_for_update(ids[0])
            assert held is not None
            held.tracked = True  # правка пользователя ещё не закоммичена
            async with asyncio.timeout(5):  # ожидание блокировки дало бы TimeoutError
                await loader.products.hide_absent(shop, [], NOW)
            await loader.commit()
            await patch.commit()
        state = await _absent(engine, ids)
        assert state[ids[0]] == (True, False)  # отслеживается и не скрыт
        assert state[ids[1]] == (False, True)
    finally:
        await engine.dispose()


async def test_hide_absent_with_bulk_patch_has_no_deadlock(
    committed_database: Database, database_url: str
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        tenant, shop, ids = await _seed(engine, 5)
        async with (
            committed_database.tenant(TenantId(tenant)) as patch,
            committed_database.tenant(TenantId(tenant)) as loader,
        ):
            for product_id in ids[:3]:  # массовый PATCH держит три строки
                locked = await patch.products.get_for_update(product_id)
                assert locked is not None
                locked.tracked = True
            async with asyncio.timeout(5):
                await loader.products.hide_absent(shop, [], NOW)
            await loader.commit()
            await patch.commit()
        state = await _absent(engine, ids)
        assert [state[i] for i in ids[:3]] == [(True, False)] * 3
        assert [state[i] for i in ids[3:]] == [(False, True)] * 2
    finally:
        await engine.dispose()
