"""Т20 этапа 29: миграция 0014 -> 0015 (бонусы продавца) на данных и откат (ADR 0048)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

from db_testing import (
    alembic_config,
    create_test_database_sync,
    drop_test_database_sync,
    new_test_db_name,
    sqlalchemy_url,
)
from db_worker_seed import insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command


@contextmanager
def _database_at_0014() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0014")
        yield url, config
    finally:
        drop_test_database_sync(name)


def _run(url: str, work: Callable[[AsyncConnection], Awaitable[Any]]) -> Any:
    async def go() -> Any:
        engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        try:
            async with engine.begin() as conn:
                return await work(conn)
        finally:
            await engine.dispose()

    return asyncio.run(go())


async def _seed(conn: AsyncConnection) -> None:
    tenant = await insert_tenant(conn)
    shop = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO shop (id, tenant_id, login_enc, password_enc, strategy, bot_mode) "
            "VALUES (:id, :t, :b, :b, 'below', 'live')"
        ),
        {"id": shop, "t": tenant, "b": b"x"},
    )
    await conn.execute(
        text(
            "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked) "
            "VALUES (:t, :s, 'sku', 'm', 'title', 1, true)"
        ),
        {"t": tenant, "s": shop},
    )


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
        {"t": table},
    )
    return {row[0] for row in rows}


def test_existing_shops_get_bonus_off_and_no_marks() -> None:
    """Т20: магазин и товар, созданные на 0014, после 0015: настройка выключена, меток нет."""
    with _database_at_0014() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0015")

        async def state(conn: AsyncConnection) -> Any:
            shop = (await conn.execute(text("SELECT seller_bonus FROM shop"))).all()
            product = (await conn.execute(text("SELECT bonus_unreachable FROM product"))).all()
            return [tuple(r) for r in shop], [tuple(r) for r in product]

        shops, products = _run(url, state)
        assert shops == [(False,)]
        assert products == [([],)]


def test_new_shop_defaults_and_downgrade_drops_columns() -> None:
    """Т20: у нового магазина настройка выключена; откат удаляет оба столбца, повтор возможен."""
    with _database_at_0014() as (url, config):
        command.upgrade(config, "0015")

        async def insert_shop(conn: AsyncConnection) -> Any:
            tenant = await insert_tenant(conn)
            await conn.execute(
                text(
                    "INSERT INTO shop (id, tenant_id, login_enc, password_enc) "
                    "VALUES (:id, :t, :b, :b)"
                ),
                {"id": uuid.uuid4(), "t": tenant, "b": b"x"},
            )
            return (await conn.execute(text("SELECT seller_bonus FROM shop"))).scalar_one()

        assert _run(url, insert_shop) is False
        command.downgrade(config, "0014")

        async def columns(conn: AsyncConnection) -> Any:
            return await _columns(conn, "shop"), await _columns(conn, "product")

        shop_columns, product_columns = _run(url, columns)
        assert "seller_bonus" not in shop_columns
        assert "bonus_unreachable" not in product_columns
        command.upgrade(config, "0015")
