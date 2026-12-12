"""Помощники тестов этапа 33: серия ошибок записи по товару и пометки о выключенных товарах."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from worker_testing import NOW, Rig, SeededShop, fetch

from kaspisa.db import Database


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


async def product_state(rig: Rig, product_id: int) -> dict[str, Any]:
    """Серия итоговых ошибок товара и признак отслеживания."""
    rows = await fetch(
        rig,
        "SELECT write_error_streak, tracked FROM product WHERE id=:i",
        i=product_id,
    )
    return dict(zip(("streak", "tracked"), rows[0], strict=True))


async def halt_state(rig: Rig, shop_id: Any) -> tuple[str | None, datetime | None]:
    rows = await fetch(rig, "SELECT halt_reason, halted_at FROM shop WHERE id=:i", i=shop_id)
    return rows[0][0], rows[0][1]


async def notices(
    rig: Rig, product_id: int, kind: str = "product_write_errors"
) -> list[tuple[Any, ...]]:
    """Строки `product_notice` заданного вида: (active, handled)."""
    return await fetch(
        rig,
        "SELECT active, handled FROM product_notice WHERE product_id=:i AND kind=:k",
        i=product_id,
        k=kind,
    )


async def record(
    database: Database, shop: SeededShop, product_id: int, seconds: int, *, ok: bool = False
) -> None:
    """Итог записи товара в момент `seconds`; блокируется только товар."""
    from kaspisa.worker.confirm import record_write_result

    async with database.tenant(shop.tenant_id) as scope:
        product = await scope.products.get_for_update(product_id)
        assert product is not None
        await record_write_result(scope, product, ok=ok, now=at(seconds))
        await scope.commit()
