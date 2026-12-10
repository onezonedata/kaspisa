"""Т21, Т22 этапа 29: настройка «Учитывать цену с бонусами продавца» в API и журнале действий
(ADR 0048)."""

from __future__ import annotations

from typing import Any

import pytest
from api_notify_testing import owner, shop_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    seed_product,
    sql_exec,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]


async def _events(raw: AsyncEngine) -> list[dict[str, Any]]:
    async with raw.connect() as conn:
        rows = await conn.execute(
            text("SELECT * FROM owner_event WHERE kind <> 'login' ORDER BY id")
        )
        return [dict(row._mapping) for row in rows]


async def _bonus(raw: AsyncEngine) -> bool:
    async with raw.connect() as conn:
        return bool((await conn.execute(text("SELECT seller_bonus FROM shop"))).scalar_one())


async def test_new_shop_has_bonus_off(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т21: новый магазин - настройка выключена, поле есть в ответе списка и карточки."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    listed = (await client.get("/api/shops")).json()
    assert [item["seller_bonus"] for item in listed] == [False]
    assert (await client.get(f"/api/shops/{shop}")).json()["seller_bonus"] is False


async def test_patch_turns_bonus_on_and_other_patch_keeps_it(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т21: PATCH включает настройку; тело без поля значение не меняет; выключение работает."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    url = f"/api/shops/{shop}/settings"

    on = await client.patch(url, json={"seller_bonus": True})
    assert on.status_code == 200
    assert on.json()["seller_bonus"] is True
    assert await _bonus(raw_engine) is True

    other = await client.patch(url, json={"default_step": 4})
    assert other.json()["seller_bonus"] is True
    assert await _bonus(raw_engine) is True

    off = await client.patch(url, json={"seller_bonus": False})
    assert off.json()["seller_bonus"] is False
    assert await _bonus(raw_engine) is False


@pytest.mark.parametrize("value", ["yes", None, 5, "on"])
async def test_patch_rejects_non_boolean(
    deps: ApiDeps, raw_engine: AsyncEngine, value: Any
) -> None:
    """Т21: не логическое значение - 422, настройка не меняется."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    response = await client.patch(f"/api/shops/{shop}/settings", json={"seller_bonus": value})
    assert response.status_code == 422
    assert await _bonus(raw_engine) is False
    assert await _events(raw_engine) == []


async def test_change_gives_action_log_event_and_repeat_does_not(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т22: включение даёт `shop_settings_changed` с кодами off -> on; повтор события не даёт."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant, city_id="710000000")
    url = f"/api/shops/{shop}/settings"

    assert (await client.patch(url, json={"seller_bonus": True})).status_code == 200
    events = await _events(raw_engine)
    assert [e["kind"] for e in events] == ["shop_settings_changed"]
    assert events[0]["changes"] == [{"field": "seller_bonus", "old": "off", "new": "on"}]
    assert events[0]["shop_id"] == shop

    assert (await client.patch(url, json={"seller_bonus": True})).status_code == 200
    assert len(await _events(raw_engine)) == 1

    assert (await client.patch(url, json={"seller_bonus": False})).status_code == 200
    events = await _events(raw_engine)
    assert events[-1]["changes"] == [{"field": "seller_bonus", "old": "on", "new": "off"}]


async def test_bonus_is_last_field_of_the_event(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т22: поле стоит последним в событии, остальные поля в прежнем порядке."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(
        deps, raw_engine, tenant, city_id="710000000", strategy="below", default_step=1
    )
    response = await client.patch(
        f"/api/shops/{shop}/settings",
        json={"seller_bonus": True, "default_step": 3, "strategy": "match"},
    )
    assert response.status_code == 200
    changes = (await _events(raw_engine))[0]["changes"]
    assert [c["field"] for c in changes] == ["strategy", "default_step", "seller_bonus"]


async def _marked_product(deps: ApiDeps, raw: AsyncEngine, tenant: Any, shop: Any, sku: str) -> int:
    product = await seed_product(raw, tenant, shop, sku=sku)
    await sql_exec(
        raw,
        "UPDATE product SET bonus_unreachable = CAST(:v AS jsonb) WHERE id = :i",
        v='[{"merchant_id": "K", "price": 1220, "min_price": 1100}]',
        i=product,
    )
    return product


async def _marks(raw: AsyncEngine) -> dict[int, str]:
    async with raw.connect() as conn:
        rows = await conn.execute(text("SELECT id, bonus_unreachable::text FROM product"))
        return {row[0]: row[1] for row in rows}


async def test_marks_cleared_when_bonus_turned_off_or_option_changed(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Н2 ревью: метки сбрасываются сразу при выключении настройки и смене опции; товары
    другого магазина и арендатора не затронуты; прочие поля метки не трогают."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant, city_id="710000000")
    _, other_tenant = await owner(deps, raw_engine, "b@example.com")
    foreign = await shop_of(deps, raw_engine, other_tenant, "30002", city_id="710000000")
    await sql_exec(raw_engine, "UPDATE shop SET seller_bonus = true")
    mine = await _marked_product(deps, raw_engine, tenant, shop, "s1")
    theirs = await _marked_product(deps, raw_engine, other_tenant, foreign, "s2")
    url = f"/api/shops/{shop}/settings"

    async def reset_marks() -> None:
        await sql_exec(
            raw_engine,
            "UPDATE product SET bonus_unreachable = CAST(:v AS jsonb) WHERE id = :i",
            v='[{"merchant_id": "K", "price": 1220, "min_price": 1100}]',
            i=mine,
        )

    # поля, не связанные с метками, и повтор того же значения метки не трогают
    for body in ({"default_step": 4}, {"seller_bonus": True}, {"min_reached": "next_place"}):
        assert (await client.patch(url, json=body)).status_code == 200
        assert (await _marks(raw_engine))[mine] != "[]"

    # выключил - включил
    assert (await client.patch(url, json={"seller_bonus": False})).status_code == 200
    assert (await client.patch(url, json={"seller_bonus": True})).status_code == 200
    assert (await _marks(raw_engine))[mine] == "[]"
    # сменил опцию - вернул
    await reset_marks()
    assert (await client.patch(url, json={"min_reached": "min_price"})).status_code == 200
    assert (await _marks(raw_engine))[mine] == "[]"
    await reset_marks()
    assert (await client.patch(url, json={"min_reached": "next_place"})).status_code == 200
    assert (await _marks(raw_engine))[mine] == "[]"
    # чужой магазин не затронут
    assert (await _marks(raw_engine))[theirs] != "[]"
