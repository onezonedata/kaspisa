"""ADR 0064: товар в продаже без `cityPrices` - чтение, тело записи, проверка записи, каталог."""

# ruff: noqa: F401, F811  (фикстуры импортируются из kaspi_fixtures; conftest.py здесь нельзя)

from __future__ import annotations

import copy
import json
from typing import Any

import httpx
import pytest
import respx
from hypothesis import given
from hypothesis import strategies as st
from kaspi_fixtures import client, fake_time, limiter, mock_kaspi
from kaspi_testing import (
    LIST_URL,
    MERCHANT_UID,
    WRITE_URL,
    authenticated_session,
    load_fixture,
    snapshot_from,
)

from kaspisa.kaspi import KaspiClient, ResponseFormatError, WriteRefusal, WriteRefusedError
from kaspisa.kaspi.cabinet import build_price_update
from kaspisa.kaspi.models import ListedProduct, ProductListPage, parse_model

CITY = "710000000"
OTHER = "750000000"


def _sample() -> tuple[dict[str, Any], dict[str, Any]]:
    data = load_fixture("file-price-product.json")
    return data["editPrice"], data["listRow"]


def _point(row: dict[str, Any], store: str) -> dict[str, Any]:
    found: dict[str, Any] = next(
        a for a in row["availabilities"] if a["storeId"] == f"90100003_{store}"
    )
    return found


def _add_city(state: dict[str, Any], price: int) -> None:
    city = copy.deepcopy(state["cities"][0])
    city.update(id=OTHER, price=price)
    state["cities"].append(city)


def _refusal(state: dict[str, Any], row: dict[str, Any], prices: dict[str, int]) -> WriteRefusal:
    with pytest.raises(WriteRefusedError) as info:
        build_price_update(snapshot_from(state, row), prices)
    return info.value.reason


# --- разбор строки ---


def test_null_and_missing_city_prices_parse_to_uniform_price() -> None:
    _, row = _sample()
    listing = parse_model(ListedProduct, row, "op")
    assert listing.city_prices is None
    assert listing.uniform_price == 1240
    del row["cityPrices"]
    assert parse_model(ListedProduct, row, "op").uniform_price == 1240


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1240, 1240),
        (1240.0, 1240),
        (0, None),
        (-5, None),
        (1240.5, None),
        (float("nan"), None),
        (True, None),
        ("1240", None),
        (None, None),
    ],
)
def test_unusable_price_is_unknown_not_an_error(raw: Any, expected: int | None) -> None:
    _, row = _sample()
    row["price"] = raw
    assert parse_model(ListedProduct, row, "op").uniform_price == expected


def test_price_is_ignored_when_city_prices_present() -> None:
    row = load_fixture("product-list.json")["data"][0]
    for price in (0, 555, 10.5):
        row["price"] = price
        listing = parse_model(ListedProduct, row, "op")
        assert listing.uniform_price is None
        assert listing.city_prices is not None
    row["cityPrices"] = []
    row["price"] = 555
    assert parse_model(ListedProduct, row, "op").uniform_price is None


def test_other_fields_stay_strict() -> None:
    _, row = _sample()
    row["availabilities"] = None
    with pytest.raises(ResponseFormatError):
        parse_model(ProductListPage, {"data": [row], "total": 1}, "op")
    _, row = _sample()
    row["cityPrices"] = [{"cityId": CITY}]
    with pytest.raises(ResponseFormatError):
        parse_model(ListedProduct, row, "op")


async def test_catalog_with_mixed_rows_is_loaded(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    _, row = _sample()
    rows = [*load_fixture("product-list.json")["data"], row]
    mock_kaspi.post(url__startswith=LIST_URL).mock(
        return_value=httpx.Response(201, json={"data": rows, "total": len(rows)})
    )
    products = await client.list_products(authenticated_session(), MERCHANT_UID)
    assert [p.sku for p in products] == [r["sku"] for r in rows]


# --- тело записи ---


async def test_body_takes_points_and_cities_from_fresh_read(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Выключенных точек, которых нет в чтении, в теле нет: как у кабинета."""
    route = mock_kaspi.post(WRITE_URL).mock(
        return_value=httpx.Response(200, json=load_fixture("price-update-response.json"))
    )
    state, row = _sample()
    for price in (1239, 1300):  # снижение и повышение
        await client.set_price(authenticated_session(), snapshot_from(state, row), {CITY: price})
        assert json.loads(route.calls.last.request.content) == {
            "merchantUid": "90100003",
            "availabilities": [
                {"available": "yes", "storeId": "90100003_PP3"},
                {"available": "yes", "storeId": "90100003_PP1"},
            ],
            "cityPrices": [{"cityId": CITY, "value": price}],
            "sku": "900000006_900000028",
            "model": "Тестовый товар из прайса",
        }


def test_every_read_city_must_match_the_row_price() -> None:
    """Расхождение источников останавливает запись, даже если город и так будет записан."""
    state, row = _sample()
    state["cities"][0]["price"] = 1250
    assert _refusal(state, row, {CITY: 1200}) is WriteRefusal.PRICE_MISMATCH
    state, row = _sample()
    _add_city(state, 1300)
    assert _refusal(state, row, {CITY: 1200, OTHER: 1200}) is WriteRefusal.PRICE_MISMATCH
    state, row = _sample()
    _add_city(state, 1240)
    body = build_price_update(snapshot_from(state, row), {CITY: 1200, OTHER: 1200})
    assert [(c.city_id, c.value) for c in body.city_prices] == [(CITY, 1200), (OTHER, 1200)]


def test_unknown_row_price_is_refused() -> None:
    state, row = _sample()
    row["price"] = 0
    assert _refusal(state, row, {CITY: 1200}) is WriteRefusal.PRICE_MISMATCH


@given(
    row_price=st.integers(min_value=1, max_value=10**6),
    prices=st.lists(st.integers(min_value=1, max_value=10**6), min_size=1, max_size=4),
    same=st.booleans(),
    new=st.integers(min_value=1, max_value=10**6),
)
def test_body_only_when_all_sources_agree(
    row_price: int, prices: list[int], same: bool, new: int
) -> None:
    state, row = _sample()
    row["price"] = row_price
    template = state["cities"][0]
    state["cities"] = [
        {**copy.deepcopy(template), "id": f"c{i}", "price": row_price if same else p}
        for i, p in enumerate(prices)
    ]
    target = {c["id"]: new for c in state["cities"]}
    if any(c["price"] != row_price for c in state["cities"]):
        assert _refusal(state, row, target) is WriteRefusal.PRICE_MISMATCH
        return
    body = build_price_update(snapshot_from(state, row), target)
    assert {c.city_id: c.value for c in body.city_prices} == target


# --- точки строки, которых нет в чтении ---


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"available": "yes"}, WriteRefusal.STORES_CHANGED),
        ({"stockCount": 3, "stockSpecified": True}, WriteRefusal.UNVERIFIED_STORE_STATE),
        ({"stockSpecified": True}, WriteRefusal.UNVERIFIED_STORE_STATE),
        ({"preOrder": 5}, WriteRefusal.UNVERIFIED_STORE_STATE),
    ],
)
def test_only_plainly_off_point_may_be_absent_from_read(
    changes: dict[str, Any], reason: WriteRefusal
) -> None:
    state, row = _sample()
    _point(row, "PP2").update(changes)
    assert _refusal(state, row, {CITY: 1200}) is reason


def test_off_point_present_in_read_is_refused() -> None:
    """Точка выключена в списке, но есть в чтении: тело `yes` включило бы её."""
    state, row = _sample()
    _point(row, "PP3")["available"] = "no"
    assert _refusal(state, row, {CITY: 1200}) is WriteRefusal.UNVERIFIED_STORE_STATE


def test_second_write_works_when_city_prices_return_and_off_points_stay() -> None:
    """Первая запись вернула `cityPrices`, выключенные точки остались: отказа нет."""
    state, row = _sample()
    row.update(cityPrices=[{"cityId": CITY, "value": 1240}], price=0)
    body = build_price_update(snapshot_from(state, row), {CITY: 1200})
    assert [a.store_id for a in body.availabilities] == ["90100003_PP3", "90100003_PP1"]
    _point(row, "PP3")["available"] = "no"  # точка чтения: прежний отказ
    assert _refusal(state, row, {CITY: 1200}) is WriteRefusal.UNVERIFIED_STORE_STATE


def test_extra_read_city_is_refused_when_city_prices_return() -> None:
    """Строка получила `cityPrices` с одним городом, а в чтении два: запись не уходит."""
    state, row = _sample()
    _add_city(state, 1240)
    row.update(cityPrices=[{"cityId": CITY, "value": 1240}], price=0)
    assert _refusal(state, row, {CITY: 1200}) is WriteRefusal.PRICE_MISMATCH


# --- проверка записи ---


def _after(price: int, *, cities: bool) -> dict[str, Any]:
    _, row = _sample()
    if cities:
        row["price"] = 0
        row["cityPrices"] = [{"cityId": CITY, "value": price}]
    else:
        row["price"] = price
    return row


@pytest.mark.parametrize("cities", [False, True])
@pytest.mark.parametrize("price", [1239, 1240])
async def test_verify_works_with_and_without_city_prices(
    client: KaspiClient, mock_kaspi: respx.MockRouter, cities: bool, price: int
) -> None:
    mock_kaspi.post(url__startswith=LIST_URL).mock(
        return_value=httpx.Response(201, json={"data": [_after(price, cities=cities)], "total": 1})
    )
    verdict = await client.verify_price(
        authenticated_session(), snapshot_from(*_sample()), {CITY: 1239}, settled=True
    )
    assert verdict.applied is (price == 1239)
    assert verdict.mismatches == ({} if price == 1239 else {CITY: (1239, 1240)})
    assert verdict.store_anomalies == ()  # выключенные точки остались выключенными


async def test_verify_without_any_price_is_not_applied(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    mock_kaspi.post(url__startswith=LIST_URL).mock(
        return_value=httpx.Response(201, json={"data": [_after(0, cities=False)], "total": 1})
    )
    verdict = await client.verify_price(
        authenticated_session(), snapshot_from(*_sample()), {CITY: 1239}
    )
    assert verdict.applied is False
    assert verdict.mismatches == {CITY: (1239, None)}


async def test_price_list_uploaded_after_write_is_not_an_anomaly(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    """Запись ушла по обычной строке, затем продавец загрузил прайс-лист: товар не выключается."""
    state, row = _sample()
    before = copy.deepcopy(row)
    before.update(cityPrices=[{"cityId": CITY, "value": 1240}], price=0)
    before["availabilities"] = [a for a in before["availabilities"] if a["available"] == "yes"]
    mock_kaspi.post(url__startswith=LIST_URL).mock(
        return_value=httpx.Response(201, json={"data": [row], "total": 1})
    )
    verdict = await client.verify_price(
        authenticated_session(), snapshot_from(state, before), {CITY: 1239}, settled=True
    )
    assert verdict.applied is False
    assert verdict.store_anomalies == ()


async def test_off_point_switched_on_after_write_is_anomaly(
    client: KaspiClient, mock_kaspi: respx.MockRouter
) -> None:
    row = _after(1239, cities=True)
    _point(row, "PP2")["available"] = "yes"
    mock_kaspi.post(url__startswith=LIST_URL).mock(
        return_value=httpx.Response(201, json={"data": [row], "total": 1})
    )
    verdict = await client.verify_price(
        authenticated_session(), snapshot_from(*_sample()), {CITY: 1239}
    )
    assert verdict.applied is True
    assert verdict.store_anomalies == ("90100003_PP2",)
