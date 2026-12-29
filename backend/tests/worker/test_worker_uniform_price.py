"""ADR 0064: обработчик и товар без `cityPrices` - цена, запись, отпечаток, автовход, журнал."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from redis.asyncio import Redis
from worker_testing import (
    CITY_ID,
    FakeKaspiClient,
    Rig,
    execute,
    fetch,
    journal,
    listed_product,
    redis_client,
    redis_prefix,
    rig,
    run_one_slice,
    shop_row,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, prepare

from kaspisa.kaspi import ResponseFormatError, SessionExpiredError, error_label
from kaspisa.kaspi.models import ListedProduct
from kaspisa.worker.snapshot_codec import (
    listing_fingerprint,
    snapshot_from_json,
    snapshot_to_json,
)
from kaspisa.worker.writer import WriteOutcome

OTHER_CITY = "999"
FIXTURES = Path(__file__).resolve().parents[3] / "docs" / "fixtures" / "kaspi"
# отпечаток первой строки `product-list.json`, посчитанный кодом v0.11.3
V0113_FINGERPRINT = "8c9c04f21ad8729d802688817ebdd09496a356802b121ff7ee9465d95444824d"


def _uniform(p: Prepared, price: int | None) -> ListedProduct:
    """Строка без `cityPrices`: цена в `price`."""
    data = listed_product(p.sku, p.shop.merchant_uid, 1).model_dump(by_alias=True)
    data.update(cityPrices=None, price=price)
    return ListedProduct.model_validate(data)


async def _skip(rig: Rig, p: Prepared) -> str | None:
    rows = await fetch(rig, "SELECT skip_reason FROM product WHERE id=:i", i=p.product_id)
    value: str | None = rows[0][0]
    return value


# --- чтение и запись ---


async def test_uniform_row_is_checked_and_written(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.extra_cities = {OTHER_CITY: 100}
    p.client.find_results = [_uniform(p, 100), _uniform(p, 100)]
    assert await run_one_slice(p.ctx, p.database)
    _, prices = p.client.sent[0]
    assert prices == {CITY_ID: 94, OTHER_CITY: 94}  # города - из свежего чтения
    assert await journal(rig, p.shop.shop_id) == [(100, 94, "undercut_first", "unconfirmed", None)]
    assert await _skip(rig, p) is None


async def test_uniform_row_does_not_add_requests_without_write(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix, dry_run=True)
    p.client.find_results = [_uniform(p, 100)]
    assert await run_one_slice(p.ctx, p.database)
    assert p.client.methods() == ["find_product", "get_offers"]


async def test_unknown_uniform_price_is_skipped(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [_uniform(p, None)]
    assert await run_one_slice(p.ctx, p.database)
    assert await _skip(rig, p) == "own_price_unknown"
    assert p.client.sent == []


async def test_fresh_uniform_row_with_other_price_is_not_written(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [_uniform(p, 97)]
    result = await p.write(94, 100)
    assert (result.outcome, result.reason) == (WriteOutcome.SKIPPED, "price_changed")
    p.client.find_results = [_uniform(p, None)]
    result = await p.write(94, 100)
    assert (result.outcome, result.reason) == (WriteOutcome.SKIPPED, "own_price_unknown")
    assert p.client.sent == []


async def test_row_gets_city_prices_between_reads(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [
        _uniform(p, 100),
        listed_product(p.sku, p.shop.merchant_uid, 100),
    ]
    assert await run_one_slice(p.ctx, p.database)
    assert p.client.sent[0][1] == {CITY_ID: 94}  # прежнее правило: города строки


async def test_bounds_hold_for_uniform_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [_uniform(p, 100), _uniform(p, 100)]
    p.client.competitor_price = 40  # ниже минимума 50
    await run_one_slice(p.ctx, p.database)
    assert all(50 <= v <= 500 for _, sent in p.client.sent for v in sent.values())
    assert (await p.write(49, 100)).outcome is WriteOutcome.BLOCKED_BOUNDS
    assert (await p.write(501, 100)).outcome is WriteOutcome.BLOCKED_BOUNDS


# --- снимок и отпечаток ---


def _row() -> dict[str, Any]:
    data = json.loads((FIXTURES / "product-list.json").read_text(encoding="utf-8"))
    row: dict[str, Any] = data["data"][0]
    return row


def test_fingerprint_of_usual_row_is_unchanged() -> None:
    """Обновление не сбрасывает сохранённые отказы записи."""
    assert listing_fingerprint(ListedProduct.model_validate(_row()), 100, 200) == V0113_FINGERPRINT


def test_fingerprint_of_uniform_row_follows_the_price() -> None:
    row = {**_row(), "cityPrices": None, "price": 931}
    first = listing_fingerprint(ListedProduct.model_validate(row), 1, 2)
    assert first == listing_fingerprint(ListedProduct.model_validate(row), 1, 2)
    row["price"] = 932
    assert listing_fingerprint(ListedProduct.model_validate(row), 1, 2) != first


def test_snapshot_roundtrip_and_old_snapshot() -> None:
    from kaspisa.kaspi.models import ProductSnapshot, ProductState

    data = json.loads((FIXTURES / "file-price-product.json").read_text(encoding="utf-8"))
    snapshot = ProductSnapshot(
        ProductState.model_validate(data["editPrice"]),
        ListedProduct.model_validate(data["listRow"]),
    )
    stored = json.loads(json.dumps(snapshot_to_json(snapshot)))
    assert snapshot_from_json(stored) == snapshot
    old = snapshot_to_json(
        ProductSnapshot(snapshot.state, ListedProduct.model_validate({**_row(), "price": 0}))
    )
    del old["listing"]["price"]  # снимок, записанный v0.11.3
    assert snapshot_from_json(old).listing.city_prices is not None


# --- автовход ---


async def _login_then(p: Prepared, error: BaseException) -> None:
    """Автовход, затем ответ кабинета с `error`, затем новое истечение сессии."""
    expired = SessionExpiredError("find_product")
    p.client.find_results = [expired]
    await run_one_slice(p.ctx, p.database)
    p.client.find_results = [error]
    await run_one_slice(p.ctx, p.database)
    p.clock.advance(61)
    p.client.find_results = [expired]
    await run_one_slice(p.ctx, p.database)


async def test_unknown_format_still_proves_the_login(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Kaspi принял сессию и отдал данные: следующее истечение - снова автовход."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _login_then(p, ResponseFormatError("find_product", ("data[0].cityPrices",)))
    assert p.client.methods().count("login") == 2
    assert (await shop_row(rig, p.shop.shop_id))["state"] == "connected"


@pytest.mark.parametrize("fields", [("<body>",), ("<root>",), ("data", "total"), ()])
async def test_unreadable_body_does_not_prove_the_login(
    rig: Rig, redis_client: Redis, redis_prefix: str, fields: tuple[str, ...]
) -> None:
    """Пришла страница или `{"error": ...}`: возможно, это вход; второго автовхода нет."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _login_then(p, ResponseFormatError("find_product", fields))
    assert p.client.methods().count("login") == 1
    row = await shop_row(rig, p.shop.shop_id)
    assert (row["state"], row["error"]) == ("reauth_required", "session_expired_after_login")


# --- журнал ---


def test_error_label_names_operation_and_fields() -> None:
    fields = tuple(f"data[{i}].cityPrices" for i in range(76))
    assert (
        error_label(ResponseFormatError("list_products", fields))
        == "ResponseFormatError (list_products: data[].cityPrices)"
    )
    many = tuple(f"f{i}" for i in range(9))
    assert error_label(ResponseFormatError("op", many)) == (
        "ResponseFormatError (op: f0, f1, f2, f3, f4 и ещё 4)"
    )
    assert error_label(RuntimeError("SECRET")) == "RuntimeError"


async def test_slice_and_catalog_log_the_field(
    rig: Rig, redis_client: Redis, redis_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE shop SET catalog_synced_at=NULL WHERE id=:i", i=p.shop.shop_id)
    p.client.errors["find_product"] = ResponseFormatError("find_product", ("data[0].x",))
    p.client.errors["list_products"] = ResponseFormatError("list_products", ("data[3].y",))
    caplog.set_level(logging.WARNING)
    assert await run_one_slice(p.ctx, p.database)
    assert "ResponseFormatError (find_product: data[].x)" in caplog.text
    assert "ResponseFormatError (list_products: data[].y)" in caplog.text
