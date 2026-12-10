"""Т1–Т4 этапа 30: миграция 0015 -> 0016 (новые уведомления) на данных и откат (ADR 0049)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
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
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command

SKIPPED_AT = datetime(2030, 1, 1, 10, 0, 0, tzinfo=UTC)
RESULTS = ("applied", "dry_run", "failed", "unconfirmed", "no_change")
NEW_SHOP_COLUMNS = {
    "worker_seen_at",
    "reauth_notified_at",
    "idle_notified_at",
    "catalog_notified_at",
}
NEW_CHANGE_COLUMNS = {"place", "min_price", "notify_pending"}


@contextmanager
def _database_at_0015() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0015")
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


async def _seed(conn: AsyncConnection) -> uuid.UUID:
    """Магазин, два товара (один с причиной пропуска), строки журнала всех итогов, выбор."""
    tenant = await insert_tenant(conn)
    shop = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO shop (id, tenant_id, login_enc, password_enc, strategy, bot_mode) "
            "VALUES (:id, :t, :b, :b, 'below', 'live')"
        ),
        {"id": shop, "t": tenant, "b": b"x"},
    )
    products: list[int] = []
    for sku in ("skipped", "plain"):
        row = await conn.execute(
            text(
                "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked) "
                "VALUES (:t, :s, :sku, 'm', 'title', 1, true) RETURNING id"
            ),
            {"t": tenant, "s": shop, "sku": sku},
        )
        products.append(int(row.scalar_one()))
    await conn.execute(
        text("UPDATE product SET skip_reason = 'kaspi_error', skipped_at = :at WHERE id = :p"),
        {"at": SKIPPED_AT, "p": products[0]},
    )
    for result in RESULTS:
        new_price = 100 if result == "no_change" else 90
        await conn.execute(
            text(
                "INSERT INTO price_change (tenant_id, shop_id, product_id, old_price, new_price, "
                "reason, result) VALUES (:t, :s, :p, 100, :n, 'undercut_first', :r)"
            ),
            {"t": tenant, "s": shop, "p": products[1], "n": new_price, "r": result},
        )
    for kind in ("bot_halted", "stock_reset"):
        await conn.execute(
            text(
                "INSERT INTO notification_setting (tenant_id, kind, enabled, changed_at) "
                "VALUES (:t, :k, false, now())"
            ),
            {"t": tenant, "k": kind},
        )
    return tenant


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
        {"t": table},
    )
    return {row[0] for row in rows}


async def _tables(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {row[0] for row in rows}


def test_upgrade_leaves_old_journal_rows_without_marks() -> None:
    """Т1: у строк журнала всех итогов признак «ждёт» выключен, место и минимум пусты."""
    with _database_at_0015() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0016")

        async def state(conn: AsyncConnection) -> Any:
            rows = await conn.execute(
                text(
                    "SELECT result, notify_pending, place, min_price FROM price_change ORDER BY id"
                )
            )
            return [tuple(r) for r in rows]

        rows = _run(url, state)
        assert [r[0] for r in rows] == list(RESULTS)
        assert all(r[1:] == (False, None, None) for r in rows)


def test_upgrade_fills_skip_since_and_creates_empty_tables() -> None:
    """Т2: `skip_since = skipped_at`, у магазина отметка «жив», ключи пусты, новые таблицы пусты."""
    with _database_at_0015() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0016")

        async def state(conn: AsyncConnection) -> Any:
            products = await conn.execute(text("SELECT sku, skip_since FROM product ORDER BY sku"))
            shop = await conn.execute(
                text(
                    "SELECT worker_seen_at IS NOT NULL, reauth_notified_at, idle_notified_at, "
                    "catalog_notified_at FROM shop"
                )
            )
            notices = (await conn.execute(text("SELECT count(*) FROM product_notice"))).scalar_one()
            states = (
                await conn.execute(text("SELECT count(*) FROM notification_state"))
            ).scalar_one()
            return [tuple(r) for r in products], [tuple(r) for r in shop], notices, states

        products, shop, notices, states = _run(url, state)
        assert products == [("plain", None), ("skipped", SKIPPED_AT)]
        assert shop == [(True, None, None, None)]
        assert (notices, states) == (0, 0)


def test_downgrade_drops_new_objects_keeps_settings_and_upgrades_again() -> None:
    """Т3: откат удаляет таблицы и столбцы, выбор уведомлений остаётся, повтор проходит."""
    with _database_at_0015() as (url, config):
        tenant = _run(url, _seed)
        command.upgrade(config, "0016")

        async def add_new_kind_setting(conn: AsyncConnection) -> None:
            await conn.execute(
                text(
                    "INSERT INTO notification_setting (tenant_id, kind, enabled, changed_at) "
                    "VALUES (:t, 'write_refused', false, now())"
                ),
                {"t": tenant},
            )

        _run(url, add_new_kind_setting)
        command.downgrade(config, "0015")

        async def state(conn: AsyncConnection) -> Any:
            kinds = await conn.execute(text("SELECT kind FROM notification_setting ORDER BY kind"))
            return (
                [row[0] for row in kinds],
                await _tables(conn),
                await _columns(conn, "shop"),
                await _columns(conn, "product"),
                await _columns(conn, "price_change"),
            )

        kinds, tables, shop, product, change = _run(url, state)
        assert kinds == ["bot_halted", "stock_reset", "write_refused"]
        assert not {"product_notice", "notification_state"} & tables
        assert not NEW_SHOP_COLUMNS & shop
        assert "skip_since" not in product
        assert not NEW_CHANGE_COLUMNS & change
        command.upgrade(config, "0016")

        async def again(conn: AsyncConnection) -> Any:
            return await _columns(conn, "price_change"), await _tables(conn)

        columns, tables = _run(url, again)
        assert columns >= NEW_CHANGE_COLUMNS
        assert {"product_notice", "notification_state"} <= tables


async def test_tenant_id_is_immutable_and_product_delete_cascades(
    connection: AsyncConnection,
) -> None:
    """Т4: смену `tenant_id` в обеих новых таблицах отклоняет триггер; товар уносит свои строки."""
    from db_worker_seed import insert_product, insert_shop

    first = await insert_tenant(connection)
    second = await insert_tenant(connection)
    shop = await insert_shop(connection, first)
    product = await insert_product(connection, first, shop)
    await connection.execute(
        text(
            "INSERT INTO product_notice (tenant_id, product_id, kind, active, handled) "
            "VALUES (:t, :p, 'write_refused', true, false)"
        ),
        {"t": first, "p": product},
    )
    await connection.execute(
        text("INSERT INTO notification_state (tenant_id, observed_at) VALUES (:t, now())"),
        {"t": first},
    )
    for table in ("product_notice", "notification_state"):
        with pytest.raises(DBAPIError):
            async with connection.begin_nested():
                # имя таблицы задаёт тест, не пользователь
                await connection.execute(
                    text(f"UPDATE {table} SET tenant_id = :new WHERE tenant_id = :old"),
                    {"new": second, "old": first},
                )
    await connection.execute(text("DELETE FROM product WHERE id = :p"), {"p": product})
    left = (await connection.execute(text("SELECT count(*) FROM product_notice"))).scalar_one()
    assert left == 0
