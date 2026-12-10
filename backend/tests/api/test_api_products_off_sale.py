"""Т30, Т41–Т45 этапа 31: скрытые снятые с продажи товары в API (ADR 0050)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from api_testing import (
    api_cipher,
    api_database_url,
    connected_shop,
    deps,
    fake_client,
    listed,
    raw_engine,
    redis_client,
    redis_prefix,
    seed_product,
    seed_shop,
    signed_in,
    sql_exec,
    sql_scalar,
    tenant_of,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.notices import journal_marks
from kaspisa.db import PriceChange

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

HIDDEN_AT = datetime(2030, 1, 1, tzinfo=UTC)


async def sql_row(raw: AsyncEngine, statement: str, **params: Any) -> tuple[Any, ...]:
    async with raw.begin() as conn:
        return tuple((await conn.execute(text(statement), params)).one())


async def _hide(raw: AsyncEngine, product: int) -> None:
    await sql_exec(raw, "UPDATE product SET off_sale_at = :t WHERE id = :p", t=HIDDEN_AT, p=product)


async def _five(
    deps: ApiDeps, raw: AsyncEngine
) -> tuple[httpx.AsyncClient, uuid.UUID, uuid.UUID, list[int]]:
    """Клиент, арендатор, магазин и 5 товаров: 0 и 1 отслеживаются, 3 и 4 скрыты."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw, "a@example.com")
    shop = await seed_shop(deps, raw, tenant)
    ids = [
        await seed_product(
            raw, tenant, shop, sku=f"S{i}", tracked=i < 2, min_price=100, max_price=200
        )
        for i in range(5)
    ]
    await _hide(raw, ids[3])
    await _hide(raw, ids[4])
    return client, tenant, shop, ids


async def test_hidden_products_are_not_listed_or_searched(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т41: список, `total`, поиск и фильтр не видят скрытых."""
    client, _, shop, _ = await _five(deps, raw_engine)
    base = f"/api/shops/{shop}/products"

    page = (await client.get(base)).json()
    assert page["total"] == 3
    assert [item["sku"] for item in page["items"]] == ["S0", "S1", "S2"]
    assert (await client.get(base, params={"q": "S3"})).json()["total"] == 0
    untracked = (await client.get(base, params={"tracked": "false"})).json()
    assert [item["sku"] for item in untracked["items"]] == ["S2"]


async def test_catalog_summary_counts_off_sale(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т42: `total` - в продаже, `off_sale` - скрытые; чужой магазин - 404."""
    client, _, shop, _ = await _five(deps, raw_engine)

    response = await client.get(f"/api/shops/{shop}/catalog-summary")
    assert response.json() == {"total": 3, "tracked": 2, "off_sale": 2}

    other = await signed_in(deps, email="b@example.com")
    foreign = await other.get(f"/api/shops/{shop}/catalog-summary")
    assert foreign.status_code == 404


async def test_hidden_product_cannot_be_tracked_but_bounds_change(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т43: включить отслеживание скрытого нельзя (409), границы менять можно."""
    client, _, shop, ids = await _five(deps, raw_engine)
    url = f"/api/shops/{shop}/products/{ids[3]}"

    refused = await client.patch(url, json={"tracked": True})
    assert refused.status_code == 409
    assert refused.json()["code"] == "product_off_sale"
    assert (
        await sql_scalar(raw_engine, "SELECT tracked FROM product WHERE id = :p", p=ids[3]) is False
    )

    bounds = await client.patch(url, json={"min_price": 150, "max_price": 300})
    assert bounds.status_code == 200, bounds.text
    assert (bounds.json()["min_price"], bounds.json()["max_price"]) == (150, 300)
    assert bounds.json()["tracked"] is False


async def test_bulk_skips_hidden_products_and_changes_the_rest(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т44: скрытые пропускаются, остальные меняются; чужой id - 404 без изменений."""
    client, _, shop, ids = await _five(deps, raw_engine)
    url = f"/api/shops/{shop}/products"
    visible, hidden = ids[2], ids[3]

    select = "SELECT step FROM product WHERE id = :p"
    old_step = (await sql_row(raw_engine, select, p=hidden))[0]
    assert old_step != 7
    stepped = await client.patch(
        url, json={"product_ids": [visible, hidden], "changes": {"step": 7}}
    )
    assert stepped.status_code == 200, stepped.text
    assert stepped.json() == {"updated": 1, "skipped": 1}
    assert await sql_row(raw_engine, select, p=visible) == (7,)
    assert await sql_row(raw_engine, select, p=hidden) == (old_step,)

    tracked = await client.patch(
        url, json={"product_ids": [visible, hidden], "changes": {"tracked": True}}
    )
    assert tracked.status_code == 200, tracked.text
    assert tracked.json() == {"updated": 1, "skipped": 1}
    flag = "SELECT tracked FROM product WHERE id = :p"
    assert await sql_scalar(raw_engine, flag, p=visible) is True
    assert await sql_scalar(raw_engine, flag, p=hidden) is False

    only_hidden = await client.patch(
        url, json={"product_ids": [hidden, ids[4]], "changes": {"step": 9}}
    )
    assert only_hidden.status_code == 200, only_hidden.text
    assert only_hidden.json() == {"updated": 0, "skipped": 2}
    assert await sql_row(raw_engine, select, p=hidden) == (old_step,)

    tenant = await tenant_of(raw_engine, "a@example.com")
    sibling_shop = await seed_shop(deps, raw_engine, tenant)
    foreign = await seed_product(raw_engine, tenant, sibling_shop, sku="X")
    refused = await client.patch(
        url, json={"product_ids": [ids[2], foreign], "changes": {"step": 11}}
    )
    assert refused.status_code == 404
    assert await sql_row(raw_engine, select, p=visible) == (7,)


async def test_off_sale_journal_row_is_listed_and_gives_no_marks(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т56: строка `off_sale` видна в журнале товара и не даёт пометок сводки."""
    client, tenant, shop, ids = await _five(deps, raw_engine)
    await sql_exec(
        raw_engine,
        "INSERT INTO price_change (tenant_id, shop_id, product_id, old_price, new_price, "
        "reason, result) VALUES (:t, :s, :p, 1500, 1500, 'off_sale', 'no_change')",
        t=tenant,
        s=shop,
        p=ids[0],
    )

    response = await client.get(f"/api/shops/{shop}/price-changes", params={"product_id": ids[0]})

    assert response.status_code == 200, response.text
    (item,) = response.json()["items"]
    assert (item["reason"], item["result"]) == ("off_sale", "no_change")
    assert item["old_price"] == item["new_price"] == 1500
    row = PriceChange(
        old_price=1500, new_price=1500, reason="off_sale", result="no_change", capped_at_max=False
    )
    assert journal_marks(row) == []


async def test_get_hidden_product_shows_off_sale_at(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т45: скрытый отдаётся с `off_sale_at`, видимый - с `null`; чужой арендатор - 404."""
    client, _, shop, ids = await _five(deps, raw_engine)

    hidden = await client.get(f"/api/shops/{shop}/products/{ids[3]}")
    assert hidden.status_code == 200
    assert hidden.json()["off_sale_at"] is not None
    visible = await client.get(f"/api/shops/{shop}/products/{ids[2]}")
    assert visible.json()["off_sale_at"] is None

    other = await signed_in(deps, email="b@example.com")
    foreign = await other.get(f"/api/shops/{shop}/products/{ids[3]}")
    assert foreign.status_code == 404


async def test_sync_reports_hidden_and_skipped(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т30: ответ кнопки: `hidden` на первой загрузке без товара, `hiding_skipped` при короткой."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw_engine, "a@example.com")
    shop = await connected_shop(deps, raw_engine, tenant)
    await sql_exec(
        raw_engine, "UPDATE shop SET catalog_synced_at = :t WHERE id = :s", t=HIDDEN_AT, s=shop
    )
    for sku in ("A", "B", "C"):
        await seed_product(raw_engine, tenant, shop, sku=sku)
    url = f"/api/shops/{shop}/products/sync"

    fake_client(deps).queue("list_products", [listed("A"), listed("B")])
    first = (await client.post(url)).json()
    fake_client(deps).queue("list_products", [listed("A"), listed("B")])
    second = (await client.post(url)).json()
    fake_client(deps).queue("list_products", [])
    short = (await client.post(url)).json()

    assert (first["hidden"], first["hiding_skipped"]) == (1, False)
    assert (second["hidden"], second["hiding_skipped"]) == (0, False)
    assert (short["hidden"], short["hiding_skipped"]) == (0, True)
