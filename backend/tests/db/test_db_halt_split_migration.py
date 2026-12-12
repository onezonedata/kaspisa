"""Т26 этапа 33: миграция 0017 -> 0018 (серия ошибок записи по товару) и откат (ADR 0053)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from db_testing import (
    alembic_config,
    create_test_database_sync,
    drop_test_database_sync,
    new_test_db_name,
    sqlalchemy_url,
)
from db_worker_seed import insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command

PRODUCT_COLUMNS = {"write_error_streak"}


@contextmanager
def _database_at_0017() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0017")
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


async def _seed(conn: AsyncConnection) -> tuple[uuid.UUID, int]:
    """Остановленный `write_errors` магазин с серией 2 и один товар."""
    tenant = await insert_tenant(conn)
    shop = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO shop (id, tenant_id, login_enc, password_enc, strategy, bot_mode, "
            "write_error_streak, halt_reason, halted_at) "
            "VALUES (:id, :t, :b, :b, 'below', 'live', 2, 'write_errors', now())"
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
    return shop, int(row.scalar_one())


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
        {"t": table},
    )
    return {row[0] for row in rows}


def test_upgrade_adds_columns_without_changing_data() -> None:
    with _database_at_0017() as (url, config):
        shop, product = _run(url, _seed)
        command.upgrade(config, "0018")

        async def state(conn: AsyncConnection) -> Any:
            product_row = await conn.execute(
                text("SELECT write_error_streak FROM product WHERE id = :p"), {"p": product}
            )
            shop_row = await conn.execute(
                text("SELECT write_error_streak, halt_reason FROM shop WHERE id = :s"),
                {"s": shop},
            )
            return (
                tuple(product_row.one()),
                tuple(shop_row.one()),
                await _columns(conn, "product"),
                await _columns(conn, "shop"),
            )

        product_state, shop_state, product_columns, shop_columns = _run(url, state)
        assert product_state == (0,)
        assert shop_state == (2, "write_errors")  # остановку миграция не снимает
        assert "write_error_at" not in product_columns
        assert "write_errors_since" not in shop_columns


def test_negative_product_series_is_rejected() -> None:
    with _database_at_0017() as (url, config):
        _, product = _run(url, _seed)
        command.upgrade(config, "0018")

        async def break_check(conn: AsyncConnection) -> None:
            await conn.execute(
                text("UPDATE product SET write_error_streak = -1 WHERE id = :p"), {"p": product}
            )

        with pytest.raises(IntegrityError):
            _run(url, break_check)


def test_downgrade_drops_columns_zeroes_the_shop_series_and_upgrades_again() -> None:
    with _database_at_0017() as (url, config):
        shop, product = _run(url, _seed)
        command.upgrade(config, "0018")

        async def add_notice(conn: AsyncConnection) -> None:
            await conn.execute(
                text(
                    "INSERT INTO product_notice (tenant_id, product_id, kind, active, handled) "
                    "SELECT tenant_id, id, kind, true, false FROM product, "
                    "(VALUES ('product_write_errors'), ('product_store_anomalies'), "
                    "('product_missing'), ('product_off_sale')) "
                    "AS k(kind) "
                    "WHERE id = :p"
                ),
                {"p": product},
            )

        _run(url, add_notice)
        command.downgrade(config, "0017")

        async def state(conn: AsyncConnection) -> Any:
            kinds = await conn.execute(text("SELECT kind FROM product_notice ORDER BY kind"))
            streak = await conn.execute(
                text("SELECT write_error_streak, halt_reason FROM shop WHERE id = :s"), {"s": shop}
            )
            return (
                [row[0] for row in kinds],
                tuple(streak.one()),
                await _columns(conn, "product"),
                await _columns(conn, "shop"),
            )

        kinds, streak, product_columns, shop_columns = _run(url, state)
        assert kinds == ["product_missing", "product_off_sale"]  # чужие виды остаются
        assert streak == (0, "write_errors")
        assert not PRODUCT_COLUMNS & product_columns
        assert "write_errors_since" not in shop_columns
        assert "write_error_at" not in product_columns
        command.upgrade(config, "0018")
        assert _run(url, lambda conn: _columns(conn, "product")) >= PRODUCT_COLUMNS
