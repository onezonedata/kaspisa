"""Т28, Т46: pricing_settings_for собирает настройки движка из модели без запросов к базе."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from kaspisa.db import Product, Shop, pricing_settings_for
from kaspisa.pricing.engine import decide_price
from kaspisa.pricing.types import MinReached, Offer, PricingSettings, Strategy


def _shop(**overrides: object) -> Shop:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "merchant_uid": "my-shop",
        "strategy": "match",
        "min_reached": "recommended",
        "default_step": 5,
        "seller_bonus": False,
    }
    values.update(overrides)
    return Shop(**values)


def _product(**overrides: object) -> Product:
    values: dict[str, object] = {
        "sku": "s",
        "master_sku": "m",
        "title": "t",
        "min_price": 900,
        "max_price": 1500,
        "step": 7,
    }
    values.update(overrides)
    return Product(**values)


def test_seller_bonus_comes_from_shop() -> None:
    """ADR 0048: настройка бонусов продавца берётся из магазина, а не из товара."""
    off = pricing_settings_for(_shop(), _product())
    on = pricing_settings_for(_shop(seller_bonus=True), _product())
    assert off is not None and on is not None
    assert (off.seller_bonus, on.seller_bonus) == (False, True)


def test_all_fields_come_from_the_right_columns() -> None:
    settings = pricing_settings_for(_shop(), _product())
    assert settings == PricingSettings(
        strategy=Strategy.MATCH,
        min_reached=MinReached.RECOMMENDED,
        min_price=900,
        max_price=1500,
        step=7,
        own_merchant_id="my-shop",
    )


@pytest.mark.parametrize(
    ("shop", "product"),
    [
        (_shop(), _product(min_price=None)),
        (_shop(), _product(max_price=None)),
        (_shop(), _product(min_price=None, max_price=None)),
        (_shop(merchant_uid=None), _product()),
    ],
)
def test_none_without_bounds_or_merchant_uid(shop: Shop, product: Product) -> None:
    assert pricing_settings_for(shop, product) is None


def test_result_is_accepted_by_engine() -> None:
    settings = pricing_settings_for(_shop(), _product())
    assert settings is not None
    offers = [Offer("my-shop", 1200), Offer("rival", 1100)]
    decision = decide_price(1200, offers, settings)
    assert decision.new_price is None or 900 <= decision.new_price <= 1500
    # Граничный случай: границы совпадают.
    pinned = replace(settings, min_price=1000, max_price=1000)
    assert decide_price(1200, offers, pinned).new_price in (None, 1000)
