"""Т11, Т12 этапа 34: миграция 0018 -> 0019 (`price_change.resolved_at`) и откат (ADR 0055)."""

from __future__ import annotations

import asyncio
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
from db_worker_seed import insert_change, insert_product, insert_shop, insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command


@contextmanager
def _database_at_0018() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0018")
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
    tenant = await insert_tenant(conn)
    shop = await insert_shop(conn, tenant)
    product = await insert_product(conn, tenant, shop)
    return await insert_change(conn, tenant, shop, product, result="applied")


async def _columns(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = 'price_change'")
    )
    return {row[0] for row in rows}


def test_upgrade_adds_empty_resolved_at_and_keeps_rows() -> None:
    with _database_at_0018() as (url, config):
        change = _run(url, _seed)
        assert "resolved_at" not in _run(url, _columns)
        command.upgrade(config, "0019")

        async def state(conn: AsyncConnection) -> Any:
            row = await conn.execute(
                text("SELECT resolved_at, result, old_price, new_price FROM price_change")
            )
            return tuple(row.one()), await _columns(conn)

        row, columns = _run(url, state)
        assert "resolved_at" in columns
        assert row == (None, "applied", 100, 90)
        assert change > 0


def test_downgrade_drops_the_column_and_upgrade_again_leaves_it_empty() -> None:
    with _database_at_0018() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0019")

        async def fill(conn: AsyncConnection) -> None:
            await conn.execute(text("UPDATE price_change SET resolved_at = now()"))

        _run(url, fill)
        command.downgrade(config, "0018")

        async def after_downgrade(conn: AsyncConnection) -> Any:
            count = await conn.execute(text("SELECT count(*) FROM price_change"))
            return count.scalar_one(), await _columns(conn)

        count, columns = _run(url, after_downgrade)
        assert count == 1
        assert "resolved_at" not in columns
        command.upgrade(config, "0019")

        async def value(conn: AsyncConnection) -> Any:
            row = await conn.execute(text("SELECT resolved_at FROM price_change"))
            return row.scalar_one()

        assert _run(url, value) is None
