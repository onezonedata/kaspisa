"""Товары, снятые с продажи: чтение доступности и отказ ARCHIVED (Т1-Т3, этап 31)."""

# ruff: noqa: F401, F811  (фикстуры импортируются из kaspi_fixtures; conftest.py здесь нельзя)

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from kaspi_fixtures import client, fake_time, limiter, mock_kaspi
from kaspi_testing import (
    EDIT_PRICE_URL,
    MERCHANT_UID,
    SKU,
    WRITE_URL,
    authenticated_session,
    load_fixture,
    snapshot_from,
)

from kaspisa.kaspi import (
    KaspiClient,
    RateLimitedError,
    ResponseFormatError,
    SessionExpiredError,
    UnexpectedStatusError,
    WriteRefusal,
    WriteRefusedError,
)
from kaspisa.kaspi.cabinet import build_price_update

MANUAL_SKU = "900000005_900000026"
STOCK_OUT_SKU = "900000004_900000027"
CITY = "710000000"


def _sample() -> dict[str, Any]:
    data: dict[str, Any] = load_fixture("off-sale-product.json")
    return data


def _route(mock_kaspi: respx.MockRouter, response: httpx.Response) -> respx.Route:
    return mock_kaspi.get(url__startswith=EDIT_PRICE_URL).mock(return_value=response)


async def _read(client: KaspiClient, sku: str) -> bool | None:
    return await client.read_availability(authenticated_session(), MERCHANT_UID, sku)


@pytest.mark.parametrize(
    ("body_name", "sku", "expected"),
    [
        ("editPriceManual", MANUAL_SKU, False),
        ("editPriceStockOut", STOCK_OUT_SKU, False),
    ],
)
async def test_read_availability_off_sale_is_false(
    client: KaspiClient,
    mock_kaspi: respx.MockRouter,
    body_name: str,
    sku: str,
    expected: bool,
) -> None:
    """Т1: снятые товары (в том числе `title: null`) читаются как `available: false`."""
    route = _route(mock_kaspi, httpx.Response(200, json=_sample()[body_name]))
    assert await _read(client, sku) is expected
    request = route.calls.last.request
    assert request.method == "GET"
    assert request.url.params["m"] == MERCHANT_UID
    assert request.url.params["s"] == sku
    assert request.headers["x-auth-version"] == "3"


async def test_read_availability_on_sale_is_true(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Т1: обычный `edit-price.json` - в продаже."""
    _route(mock_kaspi, httpx.Response(200, json=load_fixture("edit-price.json")))
    assert await _read(client, SKU) is True


async def test_read_availability_missing_is_none(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Т2: 404 `product not found` - товара нет, `None`."""
    _route(mock_kaspi, httpx.Response(404, json=_sample()["editPriceMissing"]))
    assert await _read(client, "999999901_999999902") is None


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (500, UnexpectedStatusError),
        (401, SessionExpiredError),
        (429, RateLimitedError),
    ],
)
async def test_read_availability_errors(
    client: KaspiClient,
    mock_kaspi: respx.MockRouter,
    status: int,
    error: type[Exception],
) -> None:
    """Т2: прочие статусы разбираются, как у остальных запросов кабинета."""
    _route(mock_kaspi, httpx.Response(status))
    with pytest.raises(error):
        await _read(client, SKU)


@pytest.mark.parametrize(
    "body",
    [
        {"sku": SKU},
        {"sku": SKU, "available": None},
        {"sku": "other-sku", "available": False},
    ],
    ids=["no-available", "null-available", "foreign-sku"],
)
async def test_read_availability_bad_format(
    client: KaspiClient, mock_kaspi: respx.MockRouter, body: dict[str, Any]
) -> None:
    """Т2: нет `available`, `null` или чужой `sku` - `ResponseFormatError`."""
    _route(mock_kaspi, httpx.Response(200, json=body))
    with pytest.raises(ResponseFormatError):
        await _read(client, SKU)


async def test_read_availability_needs_no_cities(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Т2: узкая модель: ответ без `cities` не мешает признаку снятия."""
    _route(mock_kaspi, httpx.Response(200, json={"sku": SKU, "available": False}))
    assert await _read(client, SKU) is False


# --- Т3: отказ ARCHIVED ---


def _stock_out_state() -> dict[str, Any]:
    state: dict[str, Any] = _sample()["editPriceStockOut"]
    return state


def _stock_out_row() -> dict[str, Any]:
    row: dict[str, Any] = _sample()["stockOutRow"]
    return row


def _in_sale_pair() -> tuple[dict[str, Any], dict[str, Any]]:
    """Чтение и строка обычного товара в продаже (`available: true`, без `archivedAt`)."""
    state = _stock_out_state()
    row = _stock_out_row()
    state["available"] = True
    row["available"] = True
    row["archivedAt"] = None
    return state, row


def test_build_price_update_state_unavailable_listing_available_is_archived() -> None:
    """Т3: чтение `available: false`, строка в продаже без `archivedAt` - `ARCHIVED`."""
    state, row = _in_sale_pair()
    state["available"] = False
    with pytest.raises(WriteRefusedError) as info:
        build_price_update(snapshot_from(state, row), {CITY: 5000})
    assert info.value.reason is WriteRefusal.ARCHIVED


def test_build_price_update_stock_out_pair_is_archived() -> None:
    """Т3: чтение `STOCK_OUT` и его строка списка - `ARCHIVED`."""
    with pytest.raises(WriteRefusedError) as info:
        build_price_update(snapshot_from(_stock_out_state(), _stock_out_row()), {CITY: 5000})
    assert info.value.reason is WriteRefusal.ARCHIVED


def test_build_price_update_archived_at_alone_is_archived() -> None:
    """Т3: оба `available: true`, но у строки задан `archivedAt` - прежняя защита."""
    state, row = _in_sale_pair()
    row["archivedAt"] = "2026-12-07T12:47:26.808"
    with pytest.raises(WriteRefusedError) as info:
        build_price_update(snapshot_from(state, row), {CITY: 5000})
    assert info.value.reason is WriteRefusal.ARCHIVED


def test_build_price_update_row_unavailable_is_archived() -> None:
    """Т3: строка `available: false` при чтении `available: true` - `ARCHIVED`."""
    state, row = _in_sale_pair()
    row["available"] = False
    with pytest.raises(WriteRefusedError) as info:
        build_price_update(snapshot_from(state, row), {CITY: 5000})
    assert info.value.reason is WriteRefusal.ARCHIVED


def test_build_price_update_in_sale_is_not_archived() -> None:
    """Т3: оба `available: true`, `archivedAt: null` - отказ, если он есть, другой."""
    state, row = _in_sale_pair()
    try:
        build_price_update(snapshot_from(state, row), {CITY: 5000})
    except WriteRefusedError as error:
        assert error.reason is not WriteRefusal.ARCHIVED


async def test_set_price_archived_sends_nothing(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Т3: при `ARCHIVED` запрос записи не отправляется."""
    route = mock_kaspi.post(WRITE_URL).mock(return_value=httpx.Response(200, json={"id": "1"}))
    snapshot = snapshot_from(_stock_out_state(), _stock_out_row())
    with pytest.raises(WriteRefusedError) as info:
        await client.set_price(authenticated_session(), snapshot, {CITY: 5000})
    assert info.value.reason is WriteRefusal.ARCHIVED
    assert route.call_count == 0
