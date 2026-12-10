"""Т11–Т14, Т81 этапа 30: данные для уведомлений, которые пишет обработчик (ADR 0049)."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from worker_testing import (
    NOW,
    Rig,
    execute,
    fetch,
    redis_client,
    redis_prefix,
    rig,
    run_one_slice,
    seed_shop,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, prepare

from kaspisa.db import ShopRepository
from kaspisa.pricing import Decision, Offer, Reason
from kaspisa.worker.constants import HEARTBEAT_SECONDS
from kaspisa.worker.runner import Worker


def _place_two() -> Decision:
    return Decision(
        new_price=94,
        reason=Reason.UNDERCUT_FIRST,
        target_price=94,
        competitor=Offer(merchant_id="other", price=95),
        place=2,
    )


async def _notice_columns(rig: Rig, shop_id: Any) -> list[tuple[Any, ...]]:
    return await fetch(
        rig,
        "SELECT result, place, min_price, notify_pending FROM price_change "
        "WHERE shop_id = :i ORDER BY id",
        i=shop_id,
    )


# --- Т11 ---


async def test_sent_write_journals_place_min_price_and_pending_flag(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т11: строка отправленной записи несёт место решения, минимум товара и признак «ждёт»."""
    p = await prepare(rig, redis_client, redis_prefix)
    await p.write(decision=_place_two())
    assert await _notice_columns(rig, p.shop.shop_id) == [("unconfirmed", 2, 50, True)]


async def test_sent_write_without_place_keeps_it_empty(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    await p.write(94)
    assert await _notice_columns(rig, p.shop.shop_id) == [("unconfirmed", None, 50, True)]


# --- Т12 ---


async def test_dry_run_row_is_not_pending(rig: Rig, redis_client: Redis, redis_prefix: str) -> None:
    """Т12: в режиме «Проверка без записи» строка `dry_run` не ждёт уведомления."""
    p = await prepare(rig, redis_client, redis_prefix, dry_run=True)
    await run_one_slice(p.ctx, p.database)
    # место решения («подрезать первого» — место 1) пишется и в строку без отправки
    assert await _notice_columns(rig, p.shop.shop_id) == [("dry_run", 1, 50, False)]


# --- Т14 ---


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize(("price", "bounds"), [(590, (600, 800)), (900, (600, 800))])
async def test_price_out_of_bounds_is_never_written(
    dry_run: bool,
    price: int,
    bounds: tuple[int, int],
    rig: Rig,
    redis_client: Redis,
    redis_prefix: str,
) -> None:
    """Т14: текущая цена вне границ — `set_price` не вызывается, строки отправки нет."""
    p = await prepare(rig, redis_client, redis_prefix, dry_run=dry_run)
    p.client.price, p.client.competitor_price = price, 700
    await execute(
        rig,
        "UPDATE product SET min_price=:lo, max_price=:hi WHERE id=:i",
        lo=bounds[0],
        hi=bounds[1],
        i=p.product_id,
    )
    await run_one_slice(p.ctx, p.database)
    assert "set_price" not in p.client.methods()
    assert await fetch(rig, "SELECT 1 FROM price_write") == []
    rows = await fetch(rig, "SELECT result, notify_pending FROM price_change")
    assert rows == [("no_change", False)]


# --- Т13, Т81 ---


async def _seen(rig: Rig, shop_id: Any) -> Any:
    rows = await fetch(rig, "SELECT worker_seen_at FROM shop WHERE id = :i", i=shop_id)
    return rows[0][0]


async def _wait_seen(rig: Rig, shop_id: Any, expected: Any) -> None:
    async with asyncio.timeout(10):
        while await _seen(rig, shop_id) != expected:  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def _off_shop(rig: Rig, p: Prepared) -> None:
    await execute(rig, "UPDATE shop SET bot_mode='off' WHERE id=:i", i=p.shop.shop_id)


async def test_heartbeat_is_set_on_start_and_not_more_often_than_every_minute(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т13: `Worker.run` ставит отметку «жив» при запуске и затем не чаще раза в 60 с."""
    assert HEARTBEAT_SECONDS == 60
    p = await prepare(rig, redis_client, redis_prefix)
    await _off_shop(rig, p)
    shop = p.shop.shop_id
    stop = asyncio.Event()
    task = asyncio.create_task(Worker(p.ctx, idle_sleep=0.02).run(stop))
    try:
        await _wait_seen(rig, shop, p.clock.now)
        stale = NOW - timedelta(hours=1)
        await execute(rig, "UPDATE shop SET worker_seen_at=:s WHERE id=:i", s=stale, i=shop)
        p.clock.advance(HEARTBEAT_SECONDS - 1)
        await asyncio.sleep(0.3)  # десяток оборотов цикла
        assert await _seen(rig, shop) == stale
        p.clock.advance(2)
        await _wait_seen(rig, shop, p.clock.now)
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task


async def test_heartbeat_failure_does_not_stop_the_loop(
    rig: Rig, redis_client: Redis, redis_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Т13: сбой запроса отметки пишется в лог, цикл продолжает захватывать магазины."""

    async def broken(self: ShopRepository, now: object) -> None:
        raise ConnectionError("down")

    monkeypatch.setattr(ShopRepository, "touch_worker", broken)
    p = await prepare(rig, redis_client, redis_prefix, dry_run=True)
    stop = asyncio.Event()
    task = asyncio.create_task(Worker(p.ctx, idle_sleep=0.02).run(stop))
    try:
        async with asyncio.timeout(10):
            while "get_offers" not in p.client.methods():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task


async def test_heartbeat_marks_every_tenant_and_survives_one_tenant_failure(
    rig: Rig, redis_client: Redis, redis_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Т81: отметка идёт по арендаторам; сбой у одного не мешает другому."""
    first = await prepare(rig, redis_client, redis_prefix)
    second_shop = await seed_shop(rig, first.database)
    await _off_shop(rig, first)
    await execute(rig, "UPDATE shop SET bot_mode='off' WHERE id=:i", i=second_shop.shop_id)
    stale = NOW - timedelta(hours=1)
    await execute(rig, "UPDATE shop SET worker_seen_at=:s", s=stale)
    original = ShopRepository.touch_worker

    async def flaky(self: ShopRepository, now: Any) -> None:
        if self._tenant_id == first.shop.tenant_id:
            raise ConnectionError("down")
        await original(self, now)

    monkeypatch.setattr(ShopRepository, "touch_worker", flaky)
    stop = asyncio.Event()
    task = asyncio.create_task(Worker(first.ctx, idle_sleep=0.02).run(stop))
    try:
        await _wait_seen(rig, second_shop.shop_id, first.clock.now)
        assert await _seen(rig, first.shop.shop_id) == stale  # сбой одного не тронул его строку
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task
    monkeypatch.setattr(ShopRepository, "touch_worker", original)
    stop = asyncio.Event()
    task = asyncio.create_task(Worker(first.ctx, idle_sleep=0.02).run(stop))
    try:
        await _wait_seen(rig, first.shop.shop_id, first.clock.now)  # оба арендатора отмечены
        assert await _seen(rig, second_shop.shop_id) == first.clock.now
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task
