"""Наблюдения за товаром по предложениям продавцов и своя цена по строке списка: чистые функции."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TypeGuard

from kaspisa.kaspi.models import ListedProduct, OffersPage
from kaspisa.kaspi.models import Offer as KaspiOffer
from kaspisa.kaspi.public import OFFERS_PAGE_SIZE
from kaspisa.pricing import Offer, Unreachable

__all__ = [
    "OFFERS_PAGE_SIZE",
    "Observation",
    "card_longer",
    "cheapest_competitor",
    "cities_differ",
    "first_place_of",
    "listed_own_price",
    "more_offers_unseen",
    "observe",
    "own_price",
    "parse_unreachable",
    "position_of",
    "to_pricing_offers",
]


@dataclass(frozen=True)
class Observation:
    """Числа товара для интерфейса.

    position — место своего магазина: номер его первой строки в ответе Kaspi (ADR 0048).
    position_over — размер страницы, если своего магазина на странице нет, а карточка длиннее
    (интерфейс показывает «20+»). Оба поля None, если карточка прочитана целиком и своего
    магазина в ней нет или если прочитанных продавцов нет вовсе.
    """

    position: int | None
    position_over: int | None
    competitors_count: int
    first_place_price: int


def position_of(offers: Sequence[KaspiOffer], own_merchant_id: str) -> int | None:
    """Номер (с 1) первой строки своего магазина в ответе Kaspi; `None`, если его нет.

    Может быть на 1 меньше, чем в карточке на сайте: продавец, показанный только для отдельной
    зоны доставки, в ответ не попадает (ADR 0048).
    """
    for index, offer in enumerate(offers, start=1):
        if offer.merchant_id == own_merchant_id:
            return index
    return None


def first_place_of(offers: Sequence[KaspiOffer], own_merchant_id: str, own_price: int) -> int:
    """Цена первого места: минимум по всем прочитанным предложениям, включая свою цену."""
    return min([own_price, *(o.price for o in offers if o.merchant_id != own_merchant_id)])


def more_offers_unseen(page: OffersPage) -> bool:
    """В карточке есть продавцы за прочитанными: `total` считает и скрытого продавца."""
    return page.total > len(page.offers)


def card_longer(page: OffersPage) -> bool:
    """Карточка длиннее страницы Kaspi: «20+» ставится по размеру страницы, а не по числу строк,
    иначе скрытый продавец дал бы ложное «19+» (ADR 0048)."""
    return page.total > OFFERS_PAGE_SIZE


def observe(
    page: OffersPage,
    *,
    own_merchant_id: str,
    own_price: int,
) -> Observation:
    """Место по порядку Kaspi, «20+», число конкурентов из `total` (без своего магазина, если он
    в выдаче) и цена первого места (ADR 0016, 0048).
    """
    offers = page.offers
    position = position_of(offers, own_merchant_id)
    position_over: int | None = None
    if position is None and offers and card_longer(page):
        position_over = OFFERS_PAGE_SIZE
    return Observation(
        position=position,
        position_over=position_over,
        competitors_count=max(0, page.total - (0 if position is None else 1)),
        first_place_price=first_place_of(offers, own_merchant_id, own_price),
    )


def parse_unreachable(raw: object) -> list[Unreachable]:
    """Метки недостижимых продавцов из столбца товара (ADR 0048).

    При любой ошибке формата (не список, не объект, нет ключа, не тот тип, цена меньше 1)
    возвращает пустой список целиком: испорченная память не должна ронять цикл.
    """
    if not isinstance(raw, list):
        return []
    marks: list[Unreachable] = []
    for item in raw:
        if not isinstance(item, dict):
            return []
        merchant_id = item.get("merchant_id")
        price = item.get("price")
        min_price = item.get("min_price")
        if not isinstance(merchant_id, str) or not merchant_id:
            return []
        # bool - подкласс int: True как цена - ошибка формата
        if not (_is_price(price) and _is_price(min_price)):
            return []
        marks.append(Unreachable(merchant_id, price, min_price))
    return marks


def _is_price(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def cheapest_competitor(offers: Sequence[KaspiOffer], own_merchant_id: str) -> KaspiOffer | None:
    """Самый дешёвый конкурент: без своего магазина, первый по порядку Kaspi.

    Определение конкурента то же, что у движка цен (ADR 0030, 0043).
    """
    candidates = [o for o in offers if o.merchant_id != own_merchant_id]
    if not candidates:
        return None
    return min(candidates, key=lambda o: o.price)  # min берёт первый из равных


def to_pricing_offers(offers: Sequence[KaspiOffer]) -> list[Offer]:
    """Предложения Kaspi в виде входа движка цен: все продавцы, своя строка и продавцы
    с предзаказом в том числе (ADR 0016)."""
    return [Offer(merchant_id=o.merchant_id, price=o.price) for o in offers]


def listed_own_price(listing: ListedProduct, shop_city_id: str) -> int | None:
    """Своя цена по строке списка: общая цена строки без `cityPrices` (ADR 0064) или `own_price`."""
    if listing.city_prices is None:
        return listing.uniform_price
    return own_price({item.city_id: item.value for item in listing.city_prices}, shop_city_id)


def cities_differ(listing: ListedProduct) -> bool:
    """В городах строки разные цены; у строки без `cityPrices` цена одна."""
    return len({item.value for item in listing.city_prices or ()}) > 1


def own_price(city_prices: Mapping[str, int], shop_city_id: str) -> int | None:
    """Своя цена по городам строки списка (ADR 0015).

    Город сверки есть среди городов строки - его цена; иначе одна цена всех городов строки
    (город склада); иначе (цены разные или городов нет) - `None`, своя цена неизвестна.
    """
    if shop_city_id in city_prices:
        return city_prices[shop_city_id]
    values = set(city_prices.values())
    if len(values) == 1:
        return values.pop()
    return None
