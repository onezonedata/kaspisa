"""Т21–Т29 этапа 31: загрузка каталога скрывает снятые с продажи товары (ADR 0050)."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from worker_testing import (
    NOW,
    Rig,
    SeededShop,
    execute,
    fetch,
    listed_product,
    rig,
    seed_shop,
    worker_cipher,
    worker_database_url,
)

from kaspisa.db import TenantId
from kaspisa.worker.catalog import CATALOG_MAX, merge_catalog


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


async def _shop(rig: Rig, *, synced: datetime | None = NOW) -> SeededShop:
    return await seed_shop(rig, rig.new_database(), products=0, catalog_synced_at=synced)


async def _product(
    rig: Rig,
    s: SeededShop,
    sku: str,
    *,
    tracked: bool = False,
    off_sale_at: datetime | None = None,
) -> int:
    async with rig.engine.begin() as conn:
        found = await conn.execute(
            text(
                "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked, "
                "min_price, max_price, off_sale_at) VALUES "
                "(:t, :s, :sku, 'm', 'Товар', 1, :tr, :mn, :mx, :off) RETURNING id"
            ),
            {
                "t": s.tenant_id,
                "s": s.shop_id,
                "sku": sku,
                "tr": tracked,
                "mn": 50 if tracked else None,
                "mx": 500 if tracked else None,
                "off": off_sale_at,
            },
        )
        return int(found.scalar_one())


async def _merge(rig: Rig, s: SeededShop, skus: list[str], now: datetime) -> Any:
    listed = [listed_product(sku, s.merchant_uid, 100) for sku in skus]
    async with rig.new_database().tenant(TenantId(s.tenant_id)) as scope:
        result = await merge_catalog(scope, s.shop_id, listed, limit=CATALOG_MAX, now=now)
        await scope.commit()
    return result


async def _state(rig: Rig, s: SeededShop) -> dict[str, tuple[Any, bool]]:
    rows = await fetch(
        rig,
        "SELECT sku, off_sale_at, tracked FROM product WHERE shop_id=:i",
        i=s.shop_id,
    )
    return {row[0]: (row[1], row[2]) for row in rows}


async def _events(rig: Rig, s: SeededShop) -> list[tuple[str, str, bool, bool]]:
    return await fetch(
        rig,
        "SELECT p.sku, n.kind, n.active, n.handled FROM product_notice n "
        "JOIN product p ON p.id = n.product_id WHERE n.tenant_id=:t ORDER BY p.sku, n.kind",
        t=s.tenant_id,
    )


async def test_hides_on_first_load_without_product(rig: Rig) -> None:
    """Т21: первая загрузка без товара скрывает его сразу; отслеживаемый и присутствующие целы."""
    s = await _shop(rig)
    for sku in ("A", "B", "C"):
        await _product(rig, s, sku)
    await _product(rig, s, "D", tracked=True)

    first = await _merge(rig, s, ["A", "B"], at(10))

    state = await _state(rig, s)
    assert state["C"] == (at(10), False)
    assert state["D"] == (None, True)
    assert state["A"] == (None, False)
    assert state["B"] == (None, False)
    assert (first.added, first.hidden, first.hiding_skipped) == (0, 1, False)
    assert await _events(rig, s) == []


async def test_product_back_after_hiding_gives_event(rig: Rig) -> None:
    """Т22: скрытый первой загрузкой товар вернулся - виден, не отслеживается, есть событие."""
    s = await _shop(rig)
    for sku in ("A", "B", "C"):
        await _product(rig, s, sku)
    await _merge(rig, s, ["A", "B"], at(10))
    second = await _merge(rig, s, ["A", "B", "C"], at(20))
    assert (await _state(rig, s))["C"] == (None, False)
    assert second.hidden == 0
    assert await _events(rig, s) == [("C", "product_back_on_sale", True, False)]


async def test_returned_product_gets_event_and_stays_untracked(rig: Rig) -> None:
    """Т23: вернувшийся: отметка снята, отслеживание не включено, событие записано."""
    s = await _shop(rig)
    await _product(rig, s, "A", off_sale_at=at(-100))
    await _product(rig, s, "B")

    result = await _merge(rig, s, ["A", "B"], at(10))

    assert (await _state(rig, s))["A"] == (None, False)
    assert await _events(rig, s) == [("A", "product_back_on_sale", True, False)]
    assert result.hidden == 0


async def test_new_sku_is_added_untracked_with_event(rig: Rig) -> None:
    """Т24: новый артикул добавлен выключенным, событие «новый товар»."""
    s = await _shop(rig)
    await _product(rig, s, "A")

    result = await _merge(rig, s, ["A", "N"], at(10))

    assert result.added == 1
    assert (await _state(rig, s))["N"] == (None, False)
    assert await _events(rig, s) == [("N", "product_new", True, False)]


async def test_short_feed_hides_nothing(rig: Rig) -> None:
    """Т25: пустая и короче половины выдача отсутствия не учитывает; половина - учитывает."""
    s = await _shop(rig)
    skus = [f"S{i}" for i in range(10)]
    for sku in skus:
        await _product(rig, s, sku)

    empty = await _merge(rig, s, [], at(10))
    assert empty.hiding_skipped is True
    assert empty.hidden == 0
    assert all(v[0] is None for v in (await _state(rig, s)).values())

    short = await _merge(rig, s, skus[:4], at(20))
    assert short.hiding_skipped is True
    assert short.hidden == 0
    assert all(v[0] is None for v in (await _state(rig, s)).values())

    half = await _merge(rig, s, skus[:5], at(30))
    assert half.hiding_skipped is False
    assert half.hidden == 5
    state = await _state(rig, s)
    assert {sku for sku, v in state.items() if v[0] == at(30)} == set(skus[5:])


async def test_short_feed_still_handles_returns_and_hides_nothing(rig: Rig) -> None:
    """Т26: в короткой выдаче возврат снимается, остальные видимые не скрываются."""
    s = await _shop(rig)
    for index in range(10):
        await _product(rig, s, f"S{index}")
    await _product(rig, s, "H", off_sale_at=at(-100))

    result = await _merge(rig, s, ["S0", "S1", "S2", "H"], at(10))

    assert result.hiding_skipped is True
    state = await _state(rig, s)
    assert state["H"] == (None, False)
    assert all(state[f"S{i}"] == (None, False) for i in range(10))
    assert await _events(rig, s) == [("H", "product_back_on_sale", True, False)]


async def test_first_load_gives_no_events(rig: Rig) -> None:
    """Т27: первая загрузка магазина добавляет товары без событий."""
    s = await _shop(rig, synced=None)

    result = await _merge(rig, s, ["A", "B", "C"], at(10))

    assert result.added == 3
    assert await _events(rig, s) == []
    assert len(await _state(rig, s)) == 3


async def test_update_flow_hides_silently(rig: Rig) -> None:
    """Т28: после обновления 5 видимых, в выдаче 3: первая загрузка скрывает 2 без событий."""
    s = await _shop(rig)
    for sku in ("A", "B", "C", "D", "E"):
        await _product(rig, s, sku)

    result = await _merge(rig, s, ["A", "B", "C"], at(10))

    state = await _state(rig, s)
    assert {k for k, v in state.items() if v[0] == at(10)} == {"D", "E"}
    assert result.hidden == 2
    assert await _events(rig, s) == []


async def test_already_hidden_stays_and_is_not_counted(rig: Rig) -> None:
    """Т29: скрытый, которого снова нет в выдаче, не меняется и не считается."""
    s = await _shop(rig)
    await _product(rig, s, "A")
    await _product(rig, s, "H", off_sale_at=at(-100))

    result = await _merge(rig, s, ["A"], at(10))

    assert (await _state(rig, s))["H"] == (at(-100), False)
    assert result.hidden == 0
    assert await _events(rig, s) == []


async def test_merge_keeps_tenant_scope(rig: Rig) -> None:
    """Скрытие не трогает товары другого арендатора с теми же артикулами."""
    mine = await _shop(rig)
    other = await _shop(rig)
    await _product(rig, mine, "X")
    await _product(rig, other, "X")
    await _product(rig, mine, "Y")

    await _merge(rig, mine, ["Y"], at(10))

    assert (await _state(rig, mine))["X"] == (at(10), False)
    assert (await _state(rig, other))["X"] == (None, False)
