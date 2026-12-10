"""Товары, снятые с продажи: подтверждающее чтение и выключение (ADR 0050)."""

from __future__ import annotations

import logging
from datetime import datetime

from kaspisa.db import PriceChangeResult, SaleKind, TenantScope
from kaspisa.kaspi import KaspiTransportError, ResponseFormatError, UnexpectedStatusError
from kaspisa.worker.context import SliceContext

logger = logging.getLogger(__name__)

# Причина строки журнала о выключении из-за снятия (ADR 0051).
OFF_SALE_REASON = "off_sale"


async def read_off_sale(ctx: SliceContext, sku: str) -> bool | None:
    """`True` - товар снят (`available: false`), `False` - в продаже, `None` - не узнали.

    `None` - это 404 (товара нет) и сбой чтения: в лог идёт только имя класса ошибки.
    Лимит запросов и истёкшая сессия разбираются доступом магазина и сюда не доходят.
    """
    client = ctx.worker.client
    merchant_uid = ctx.shop.merchant_uid
    if merchant_uid is None:  # условие захвата слайса
        raise ValueError("у магазина нет merchant_uid")
    try:
        available = await ctx.access.cabinet(
            lambda s: client.read_availability(s, merchant_uid, sku)
        )
    except (UnexpectedStatusError, ResponseFormatError, KaspiTransportError) as exc:
        logger.warning("подтверждающее чтение товара не удалось (%s)", type(exc).__name__)
        return None
    if available is None:
        return None
    return available is False


async def untrack_off_sale(scope: TenantScope, product_id: int, now: datetime) -> bool:
    """Выключает снятый товар один раз; `False` - товар уже не отслеживается.

    Строка события `product_off_sale` уходит в сводку Telegram. Отметки сброса остатка
    не трогаются: это независимая причина.
    """
    product = await scope.products.get_for_update(product_id)
    if product is None or not product.tracked:
        return False
    product.tracked = False
    product.off_sale_at = now
    await scope.product_notices.upsert(
        product_id, SaleKind.OFF_SALE, active=True, seen_at=now, handled=False
    )
    if product.current_price is not None:  # цены в журнале не меньше 1 (ADR 0051, Н16)
        await scope.price_changes.add(
            product_id=product_id,
            old_price=product.current_price,
            new_price=product.current_price,
            reason=OFF_SALE_REASON,
            result=PriceChangeResult.NO_CHANGE,
        )
    logger.warning("товар %s снят с продажи, отслеживание выключено", product_id)
    return True
