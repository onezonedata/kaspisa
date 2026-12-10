"""Ядро слияния каталога магазина: общий код кнопки API и суточной загрузки обработчика.

Новые товары добавляются с выключенным отслеживанием, названия обновляются, пропавшие не
удаляются (настройки и журнал сохраняются). Журнал цен и настройки товаров не трогаются.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

from kaspisa.db import Product, SaleKind, TenantScope
from kaspisa.kaspi.models import ListedProduct

# Предел каталога: больше - ошибка (неполный список хуже явной ошибки).
CATALOG_MAX = 10_000


class CatalogTooLargeError(Exception):
    """В каталоге больше `limit` товаров."""


async def load_catalog(scope: TenantScope, shop_id: uuid.UUID, *, limit: int) -> Sequence[Product]:
    """Все товары магазина; больше предела - `CatalogTooLargeError`."""
    rows = await scope.products.list_for_shop(shop_id, limit=limit + 1)
    if len(rows) > limit:
        raise CatalogTooLargeError
    return rows


class MergeResult(NamedTuple):
    """Итог слияния: счётчики для ответа кнопки и признак короткой выдачи."""

    added: int
    updated: int
    hidden: int  # скрыто при этой загрузке
    hiding_skipped: bool  # выдача подозрительно короткая: отсутствия не учитывались


async def merge_catalog(
    scope: TenantScope,
    shop_id: uuid.UUID,
    listed: list[ListedProduct],
    *,
    limit: int,
    now: datetime,
) -> MergeResult:
    """Добавляет новые товары, обновляет названия, скрывает снятые, ставит метку загрузки.

    Неотслеживаемый видимый товар, которого нет в выдаче, скрывается сразу, на первой загрузке
    (ADR 0051); отслеживаемый не скрывается: его выключает обработчик по подтверждённому
    снятию. Выдача короче половины видимых отсутствия не учитывает. Вернувшийся скрытый товар
    становится видимым (отслеживание не включается), новый артикул добавляется выключенным;
    оба дают событие в `product_notice`, кроме первой загрузки магазина.

    Слишком большой каталог: `commit()` (чтобы сохранить изменения сессии, сделанные
    вызывающим) и `CatalogTooLargeError`; каталог и метка не меняются. Коммит успеха - за
    вызывающим: метка уходит в нём же.
    """
    unique: dict[str, ListedProduct] = {}
    for row in listed:
        unique.setdefault(row.sku, row)
    if len(unique) > limit:
        await scope.commit()
        raise CatalogTooLargeError
    try:
        rows = await load_catalog(scope, shop_id, limit=limit)
    except CatalogTooLargeError:
        await scope.commit()
        raise
    shop = await scope.shops.get(shop_id)
    events = shop is not None and shop.catalog_synced_at is not None  # первая загрузка без событий
    existing = {product.sku: product for product in rows}
    visible = sum(1 for product in rows if product.off_sale_at is None)
    hiding_skipped = visible > 0 and 2 * len(unique) < visible
    added = updated = 0
    for sku, row in unique.items():
        title = row.master_title or sku
        product = existing.get(sku)
        if product is None:
            created = await scope.products.add(
                shop_id=shop_id, sku=sku, master_sku=row.master_sku, title=title
            )
            added += 1
            if events:
                await _event(scope, created.id, SaleKind.NEW, now)
            continue
        if product.off_sale_at is not None:  # вернулся в продажу; отслеживание не включается
            product.off_sale_at = None
            if events:
                await _event(scope, product.id, SaleKind.BACK, now)
        if (product.master_sku, product.title) != (row.master_sku, title):
            product.master_sku = row.master_sku
            product.title = title
            updated += 1
    hidden = 0
    if not hiding_skipped:
        hidden = len(await scope.products.hide_absent(shop_id, unique.keys(), now))
    await scope.shops.mark_catalog_synced(shop_id, now)
    return MergeResult(added, updated, hidden, hiding_skipped)


async def _event(scope: TenantScope, product_id: int, kind: SaleKind, now: datetime) -> None:
    await scope.product_notices.upsert(product_id, kind, active=True, seen_at=now, handled=False)
