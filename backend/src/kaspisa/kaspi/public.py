"""Запрос продавцов публичной карточки (kaspi.kz, без cookie)."""

from __future__ import annotations

import re

from kaspisa.kaspi.models import OffersPage
from kaspisa.kaspi.transport import Transport, classify

OFFERS_PAGE_SIZE = 20
_ID_PATTERN = re.compile(r"[0-9A-Za-z_-]+")


async def get_offers(
    transport: Transport,
    master_sku: str,
    city_id: str,
    merchant_uid: str,
    page_size: int = OFFERS_PAGE_SIZE,
) -> OffersPage:
    """Продавцы карточки в порядке Kaspi и `total` карточки.

    Читается одна страница (20 продавцов), один запрос; второй страницы нет (ADR 0048).
    На странице может прийти меньше 20 строк: `total` считает и продавца, которого Kaspi
    показывает только для отдельной зоны доставки (`zoneId` бот не шлёт).

    `merchant_uid` не используется с ADR 0048, оставлен, чтобы не менять протоколы и вызовы;
    убрать отдельной правкой.
    """
    if not _ID_PATTERN.fullmatch(master_sku):
        raise ValueError("master_sku содержит недопустимые символы")
    if not _ID_PATTERN.fullmatch(city_id):
        raise ValueError("city_id содержит недопустимые символы")
    url = f"https://kaspi.kz/yml/offer-view/offers/{master_sku}"
    referer = f"https://kaspi.kz/shop/p/-{master_sku}/?c={city_id}"

    reply = await transport.send(
        "POST",
        url,
        operation="get_offers",
        retry=True,
        headers={"Referer": referer},
        json={
            "cityId": city_id,
            "id": master_sku,
            "limit": page_size,
            "page": 0,
            "sortOption": "PRICE",
        },
    )
    return classify(reply, "get_offers", OffersPage)
