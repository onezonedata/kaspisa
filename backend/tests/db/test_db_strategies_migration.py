"""Т41-Т43 этапа 27: миграция 0012 -> 0013 на данных трёх старых стратегий и откат (ADR 0043)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from itertools import product as cartesian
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
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command

_REMOVED = ("excluded_merchant_ids", "auto_raise_enabled", "auto_decrease", "auto_raise")
_SWITCHES = ("ff", "ft", "tf", "tt")  # (auto_decrease, auto_raise)
_EXPECTED_LINE = (
    "снято с отслеживания: по выключателям товара — 3, по выключателю магазина — 1; "
    "осталось отслеживаемых — 8, из них с границами — 7, из них в режиме «работает» — 2"
)


@contextmanager
def _database_at_0012() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0012")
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


async def _shop(
    conn: AsyncConnection,
    tenant: uuid.UUID,
    *,
    strategy: str,
    bot_mode: str,
    auto_raise_enabled: bool,
    excluded: list[str],
) -> uuid.UUID:
    shop = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO shop (id, tenant_id, login_enc, password_enc, strategy, bot_mode, "
            "auto_raise_enabled, excluded_merchant_ids) "
            "VALUES (:id, :t, :b, :b, :s, :m, :a, :e)"
        ),
        {
            "id": shop,
            "t": tenant,
            "b": b"x",
            "s": strategy,
            "m": bot_mode,
            "a": auto_raise_enabled,
            "e": excluded,
        },
    )
    return shop


async def _products(
    conn: AsyncConnection, tenant: uuid.UUID, shop: uuid.UUID, *, unbounded_tt: bool
) -> None:
    """Восемь товаров: выключатели ff/ft/tf/tt, отслеживаемые и нет."""
    for switches, tracked in cartesian(_SWITCHES, (True, False)):
        bounded = not (unbounded_tt and switches == "tt" and tracked)
        await conn.execute(
            text(
                "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, auto_decrease, "
                "auto_raise, tracked, min_price, max_price, step) "
                "VALUES (:t, :s, :sku, 'm', 'title', :d, :r, :tr, :lo, :hi, 5)"
            ),
            {
                "t": tenant,
                "s": shop,
                "sku": f"{switches}-{int(tracked)}",
                "d": switches[0] == "t",
                "r": switches[1] == "t",
                "tr": tracked,
                "lo": 1000 if bounded else None,
                "hi": 2000 if bounded else None,
            },
        )


async def _seed(conn: AsyncConnection) -> dict[str, uuid.UUID]:
    shops: dict[str, uuid.UUID] = {}
    layout: tuple[tuple[str, str, bool, list[str]], ...] = (
        ("be_first", "off", True, ["m1", "m2"]),
        ("match_first", "dry_run", False, []),
        ("hold_second", "live", True, []),
    )
    for strategy, bot_mode, enabled, excluded in layout:
        tenant = await insert_tenant(conn)
        shop = await _shop(
            conn,
            tenant,
            strategy=strategy,
            bot_mode=bot_mode,
            auto_raise_enabled=enabled,
            excluded=excluded,
        )
        await _products(conn, tenant, shop, unbounded_tt=strategy == "hold_second")
        shops[strategy] = shop
        if strategy == "hold_second":
            await conn.execute(
                text(
                    "UPDATE product SET decision_reason = 'held_second', "
                    "decision_target_price = 1500, decision_write = 'sent' "
                    "WHERE shop_id = :s AND sku = 'ft-1'"
                ),
                {"s": shop},
            )
            await conn.execute(
                text(
                    "INSERT INTO price_change (tenant_id, shop_id, product_id, old_price, "
                    "new_price, reason, result) SELECT tenant_id, shop_id, id, 1600, 1500, "
                    "'held_second', 'applied' FROM product WHERE shop_id = :s AND sku = 'ft-1'"
                ),
                {"s": shop},
            )
    return shops


_UNTOUCHED = (
    "SELECT p.sku, p.min_price, p.max_price, p.step, "
    "p.decision_reason, p.decision_target_price, p.decision_write "
    "FROM product p JOIN shop s ON s.id = p.shop_id ORDER BY s.id, p.sku"
)
_JOURNAL = "SELECT old_price, new_price, reason, result FROM price_change"


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = :t AND table_schema = current_schema()"
        ),
        {"t": table},
    )
    return {row[0] for row in rows}


async def _tracked(conn: AsyncConnection) -> dict[tuple[str, str], bool]:
    """Отслеживание по (стратегия магазина, sku) - стратегия как в старой схеме или новой."""
    rows = await conn.execute(
        text("SELECT s.bot_mode, p.sku, p.tracked FROM product p JOIN shop s ON s.id = p.shop_id")
    )
    return {(row[0], row[1]): row[2] for row in rows}


def test_upgrade_converts_shops_and_keeps_data() -> None:
    """Т41: стратегии, опция, режим бота, удалённые колонки, прочие данные."""
    with _database_at_0012() as (url, config):
        _run(url, _seed)
        before = _run(url, lambda c: _fetch(c, _UNTOUCHED))
        journal_before = _run(url, lambda c: _fetch(c, _JOURNAL))
        command.upgrade(config, "0013")

        async def state(conn: AsyncConnection) -> dict[str, Any]:
            return {
                "shops": list(
                    await conn.execute(
                        text("SELECT bot_mode, strategy, min_reached FROM shop ORDER BY bot_mode")
                    )
                ),
                "shop_columns": await _columns(conn, "shop"),
                "product_columns": await _columns(conn, "product"),
                "places": [
                    row[0] for row in await conn.execute(text("SELECT decision_place FROM product"))
                ],
            }

        after = _run(url, state)
        assert after["shops"] == [
            ("dry_run", "match", "next_place"),
            ("live", "match", "next_place"),
            ("off", "below", "next_place"),
        ]
        assert not (set(_REMOVED) & (after["shop_columns"] | after["product_columns"]))
        assert {"min_reached"} <= after["shop_columns"]
        assert "decision_place" in after["product_columns"]
        assert set(after["places"]) == {None}
        assert _run(url, lambda c: _fetch(c, _UNTOUCHED)) == before
        assert _run(url, lambda c: _fetch(c, _JOURNAL)) == journal_before


async def _fetch(conn: AsyncConnection, sql: str) -> list[tuple[Any, ...]]:
    rows = await conn.execute(text(sql))
    return [tuple(row) for row in rows]


def test_upgrade_untracks_products_and_prints_numbers(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Т42: снятие с отслеживания по выключателям товара и магазина, строка в stderr."""
    with _database_at_0012() as (url, config):
        _run(url, _seed)
        capfd.readouterr()
        command.upgrade(config, "0013")
        printed = [
            line
            for line in capfd.readouterr().err.splitlines()
            if line.startswith("снято с отслеживания")
        ]
        assert printed == [_EXPECTED_LINE]
        tracked = _run(url, _tracked)
        # режим бота однозначно различает магазины: off - be_first, dry_run - match_first,
        # live - hold_second
        for mode in ("off", "live"):  # выключатель магазина включён
            assert [tracked[(mode, f"{s}-1")] for s in _SWITCHES] == [False, True, True, True]
        assert [tracked[("dry_run", f"{s}-1")] for s in _SWITCHES] == [False, False, True, True]
        for mode in ("off", "dry_run", "live"):
            assert not any(tracked[(mode, f"{s}-0")] for s in _SWITCHES)


def test_downgrade_restores_schema_but_not_data() -> None:
    """Т43: откат возвращает схему и безопасные значения, отслеживание остаётся прежним."""
    with _database_at_0012() as (url, config):
        _run(url, _seed)
        command.upgrade(config, "0013")
        tracked_after_upgrade = _run(url, _tracked)
        command.downgrade(config, "0012")

        async def state(conn: AsyncConnection) -> dict[str, Any]:
            return {
                "shops": list(
                    await conn.execute(
                        text(
                            "SELECT bot_mode, strategy, auto_raise_enabled, "
                            "excluded_merchant_ids FROM shop ORDER BY bot_mode"
                        )
                    )
                ),
                "switches": list(
                    await conn.execute(
                        text("SELECT DISTINCT auto_decrease, auto_raise FROM product")
                    )
                ),
                "shop_columns": await _columns(conn, "shop"),
                "product_columns": await _columns(conn, "product"),
            }

        back = _run(url, state)
        assert back["shops"] == [
            ("dry_run", "match_first", True, []),
            ("live", "match_first", True, []),
            ("off", "be_first", True, []),
        ]
        assert back["switches"] == [(False, False)]
        assert "min_reached" not in back["shop_columns"]
        assert "decision_place" not in back["product_columns"]
        assert _run(url, _tracked) == tracked_after_upgrade
        command.upgrade(config, "0013")  # и снова вперёд
