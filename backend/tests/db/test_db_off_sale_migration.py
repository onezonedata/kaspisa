"""Т6 этапа 31: миграция 0016 -> 0017 (снятые с продажи товары) и откат (ADR 0050)."""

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

NEW_COLUMNS = {"off_sale_at", "availability_checked_at"}
SALE_KINDS = ("product_off_sale", "product_back_on_sale", "product_new")


@contextmanager
def _database_at_0016() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0016")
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


async def _seed(conn: AsyncConnection) -> int:
    """Магазин, отслеживаемый товар и четыре строки `product_notice`: три новых вида и старый."""
    tenant = await insert_tenant(conn)
    shop = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO shop (id, tenant_id, login_enc, password_enc, strategy, bot_mode) "
            "VALUES (:id, :t, :b, :b, 'below', 'live')"
        ),
        {"id": shop, "t": tenant, "b": b"x"},
    )
    row = await conn.execute(
        text(
            "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked) "
            "VALUES (:t, :s, 'sku-1', 'm', 'Товар', 3, true) RETURNING id"
        ),
        {"t": tenant, "s": shop},
    )
    product = int(row.scalar_one())
    for kind in ("product_missing", *SALE_KINDS):
        await conn.execute(
            text(
                "INSERT INTO product_notice (tenant_id, product_id, kind, active, handled) "
                "VALUES (:t, :p, :k, true, false)"
            ),
            {"t": tenant, "p": product, "k": kind},
        )
    return product


async def _columns(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = 'product'")
    )
    return {row[0] for row in rows}


def test_upgrade_adds_empty_columns_and_keeps_data() -> None:
    with _database_at_0016() as (url, config):
        product = _run(url, _seed)
        command.upgrade(config, "0017")

        async def state(conn: AsyncConnection) -> Any:
            row = await conn.execute(
                text(
                    "SELECT sku, step, tracked, off_sale_at, availability_checked_at "
                    "FROM product WHERE id = :p"
                ),
                {"p": product},
            )
            constraints = await conn.execute(
                text("SELECT conname FROM pg_constraint WHERE conname = 'absent_visible'")
            )
            return tuple(row.one()), await _columns(conn), constraints.all()

        row, columns, absent_visible = _run(url, state)
        assert row == ("sku-1", 3, True, None, None)
        assert columns >= NEW_COLUMNS
        assert "absent_since" not in columns
        assert absent_visible == []


def test_downgrade_drops_columns_and_new_notice_kinds_then_upgrades_again() -> None:
    with _database_at_0016() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0017")
        command.downgrade(config, "0016")

        async def state(conn: AsyncConnection) -> Any:
            kinds = await conn.execute(text("SELECT kind FROM product_notice ORDER BY kind"))
            return [row[0] for row in kinds], await _columns(conn)

        kinds, columns = _run(url, state)
        assert kinds == ["product_missing"]
        assert not NEW_COLUMNS & columns
        command.upgrade(config, "0017")
        assert _run(url, lambda conn: _columns(conn)) >= NEW_COLUMNS
