"""Помощники тестов цикла с правилом бонусов продавца (этап 29, ADR 0048)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from redis.asyncio import Redis
from worker_testing import FakeKaspiClient, Rig, execute, fetch
from writer_testing import Prepared, hold_lease, prepare

from kaspisa.kaspi.models import Offer, OffersPage
from kaspisa.worker.cycle import check_product

K_MARK = [{"merchant_id": "K", "price": 1220, "min_price": 1100}]
STEP_PAGE = [("K", 1220), ("own", 1218), ("GOLD", 1219)]


def offer(merchant: str, price: int) -> Offer:
    return Offer.model_validate({"merchantId": merchant, "merchantName": merchant, "price": price})


async def setup(
    rig: Rig,
    redis: Redis,
    prefix: str,
    rows: list[tuple[str, int]],
    *,
    price: int,
    bonus: bool = True,
    dry_run: bool = True,
    low: int = 1100,
    high: int = 2000,
    min_reached: str | None = None,
    total: int | None = None,
) -> Prepared:
    """Магазин с товаром 1100-2000, шаг 1, «Ниже конкурента»; страница продавцов задана строками
    (`own` - свой магазин) в порядке Kaspi, своя цена в строке списка - `price`."""
    p = await prepare(rig, redis, prefix, dry_run=dry_run, client=FakeKaspiClient())
    await execute(
        rig,
        "UPDATE product SET min_price=:lo, max_price=:hi WHERE id=:i",
        lo=low,
        hi=high,
        i=p.product_id,
    )
    await execute(rig, "UPDATE shop SET seller_bonus=:b WHERE id=:i", b=bonus, i=p.shop.shop_id)
    p.sctx.shop.seller_bonus = bonus
    if min_reached is not None:
        await execute(
            rig, "UPDATE shop SET min_reached=:m WHERE id=:i", m=min_reached, i=p.shop.shop_id
        )
        p.sctx.shop.min_reached = min_reached
    p.client.price = price
    page(p, rows, total=total)
    return p


def page(p: Prepared, rows: list[tuple[str, int]], *, total: int | None = None) -> None:
    offers = [offer(p.shop.merchant_uid if m == "own" else m, price) for m, price in rows]
    p.client.offers_page = OffersPage(offers=offers, total=len(offers) if total is None else total)


async def check(p: Prepared, *, after: int = 61) -> Any:
    """Один цикл товара; время между циклами идёт вперёд."""
    p.clock.advance(after)
    await hold_lease(p.rig, p.shop, "w1", p.clock.now + timedelta(days=3650))
    return await check_product(p.sctx, await p.product())


async def journal(p: Prepared) -> list[tuple[Any, ...]]:
    """Журнал товара: (result, reason, old, new, competitor_name)."""
    return await fetch(
        p.rig,
        "SELECT result, reason, old_price, new_price, competitor_name "
        "FROM price_change WHERE product_id=:i ORDER BY id",
        i=p.product_id,
    )


async def decision(p: Prepared) -> tuple[Any, ...]:
    return (
        await fetch(
            p.rig,
            "SELECT decision_reason, decision_target_price, decision_place, bonus_unreachable "
            "FROM product WHERE id=:i",
            i=p.product_id,
        )
    )[0]


async def marks(p: Prepared) -> Any:
    return (
        await fetch(p.rig, "SELECT bonus_unreachable FROM product WHERE id=:i", i=p.product_id)
    )[0][0]


async def set_marks(p: Prepared, raw: object) -> None:
    await execute(
        p.rig,
        "UPDATE product SET bonus_unreachable = CAST(:v AS jsonb) WHERE id=:i",
        v=json.dumps(raw),
        i=p.product_id,
    )


async def add_sent(
    p: Prepared,
    reason: str,
    old: int,
    new: int,
    *,
    minutes_ago: float,
    result: str = "applied",
) -> None:
    await execute(
        p.rig,
        "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
        "new_price, reason, result) VALUES (:t, :s, :p, :c, :o, :n, :r, :res)",
        t=p.shop.tenant_id,
        s=p.shop.shop_id,
        p=p.product_id,
        c=p.clock.now - timedelta(minutes=minutes_ago),
        o=old,
        n=new,
        r=reason,
        res=result,
    )
