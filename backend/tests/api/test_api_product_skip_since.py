"""Т16 этапа 30: правка товара снимает начало серии пропусков вместе с причиной (ADR 0049, П10)."""

from datetime import UTC, datetime

from api_testing import (
    api_cipher,
    api_database_url,
    confirm_password,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    seed_product,
    seed_shop,
    signed_in,
    sql_scalar,
    tenant_of,
)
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

MOMENT = datetime(2030, 5, 1, 12, 30, tzinfo=UTC)


async def _series(raw_engine: AsyncEngine, product: int) -> tuple[bool, bool]:
    """Стоят ли причина пропуска и начало серии."""
    reason = await sql_scalar(
        raw_engine, "SELECT skip_reason IS NOT NULL FROM product WHERE id = :i", i=product
    )
    since = await sql_scalar(
        raw_engine, "SELECT skip_since IS NOT NULL FROM product WHERE id = :i", i=product
    )
    return bool(reason), bool(since)


async def test_patch_and_bulk_edit_clear_skip_since_with_the_reason(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    client = await signed_in(deps)
    await confirm_password(client)
    tenant = await tenant_of(raw_engine, "a@example.com")
    shop_id = await seed_shop(deps, raw_engine, tenant)
    first, second, third = [
        await seed_product(
            raw_engine, tenant, shop_id, skip_reason="kaspi_error", skipped_at=MOMENT
        )
        for _ in range(3)
    ]
    for product in (first, second, third):
        assert await _series(raw_engine, product) == (True, True)
    single = await client.patch(f"/api/shops/{shop_id}/products/{first}", json={"min_price": 900})
    assert single.status_code == 200, single.text
    assert await _series(raw_engine, first) == (False, False)
    bulk = await client.patch(
        f"/api/shops/{shop_id}/products",
        json={"product_ids": [second, third], "changes": {"tracked": True}},
    )
    assert bulk.status_code == 200, bulk.text
    for product in (second, third):
        assert await _series(raw_engine, product) == (False, False)
