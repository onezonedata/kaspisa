"""Т10–Т20 этапа 31: снятые с продажи товары в проверке и подтверждении записи (ADR 0050)."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from worker_testing import (
    NOW,
    Rig,
    execute,
    fetch,
    journal,
    listed_product,
    not_applied,
    redis_client,
    redis_prefix,
    rig,
    row_gone,
    run_one_slice,
    shop_row,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, hold_lease, prepare

from kaspisa.kaspi import ResponseFormatError, UnexpectedStatusError
from kaspisa.kaspi.models import PriceVerification


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


async def _product(rig: Rig, p: Prepared, index: int = 0) -> dict[str, Any]:
    rows = await fetch(
        rig,
        "SELECT tracked, off_sale_at, availability_checked_at, skip_reason, skip_since "
        "FROM product WHERE id=:i",
        i=p.shop.product_ids[index],
    )
    keys = ("tracked", "off_sale_at", "checked", "skip_reason", "skip_since")
    return dict(zip(keys, rows[0], strict=True))


async def _notices(rig: Rig, p: Prepared) -> list[tuple[Any, ...]]:
    return await fetch(
        rig,
        "SELECT kind, active, handled, seen_at FROM product_notice WHERE tenant_id=:t "
        "ORDER BY product_id, kind",
        t=p.shop.tenant_id,
    )


def _reads(p: Prepared) -> int:
    return p.client.methods().count("read_availability")


# --- проверка товара (cycle.py) ---


async def test_off_sale_product_is_untracked_once(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т10: строки нет, чтение `available: false` -> товар выключен, событие записано."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None]
    p.client.availability = False
    assert await run_one_slice(p.ctx, p.database)
    row = await _product(rig, p)
    assert row["tracked"] is False
    assert row["off_sale_at"] == row["checked"] == p.clock.now
    assert row["skip_reason"] == "listing_missing"
    assert await _notices(rig, p) == [("product_off_sale", True, False, p.clock.now)]
    assert p.client.methods() == ["find_product", "read_availability"]


async def test_untracked_off_sale_product_is_not_checked_again(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т11: выключенный товар не выбирается, строка события не меняется."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None]
    p.client.availability = False
    assert await run_one_slice(p.ctx, p.database)
    first = await _notices(rig, p)
    for _ in range(3):
        p.clock.advance(61)
        await run_one_slice(p.ctx, p.database)
    assert p.client.methods() == ["find_product", "read_availability"]
    assert await _notices(rig, p) == first


async def test_owner_untracked_product_gets_no_off_sale_mark(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т12: владелец выключил товар до чтения -> ни отметки, ни события."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None]
    p.client.availability = False

    async def owner_untracks(method: str, key: str) -> None:
        if method == "read_availability":
            await execute(rig, "UPDATE product SET tracked=false WHERE id=:i", i=p.product_id)

    p.client.on_call = owner_untracks
    assert await run_one_slice(p.ctx, p.database)
    row = await _product(rig, p)
    assert row["off_sale_at"] is None
    assert row["checked"] == p.clock.now
    assert await _notices(rig, p) == []


_OFF_SALE_ROW = [(1500, 1500, "off_sale", "no_change", None)]


async def _set_price(rig: Rig, p: Prepared, price: int | None) -> None:
    await execute(rig, "UPDATE product SET current_price=:c WHERE id=:i", c=price, i=p.product_id)


async def test_off_sale_untrack_writes_one_journal_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т52: выключение из-за снятия пишет ровно одну строку журнала с последней ценой."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _set_price(rig, p, 1500)
    p.client.find_results = [None]
    p.client.availability = False
    assert await run_one_slice(p.ctx, p.database)
    assert (await _product(rig, p))["tracked"] is False
    assert await journal(rig, p.shop.shop_id) == _OFF_SALE_ROW
    assert await fetch(rig, "SELECT notify_pending FROM price_change") == [(False,)]
    for _ in range(3):
        p.clock.advance(61)
        await run_one_slice(p.ctx, p.database)
    assert await journal(rig, p.shop.shop_id) == _OFF_SALE_ROW


async def test_off_sale_after_write_adds_journal_row_next_to_write_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т53: после записи товар снят: строка записи (unconfirmed) и строка выключения."""
    p = await _sent(rig, redis_client, redis_prefix)
    await _set_price(rig, p, 1500)
    p.client.verify_results = [row_gone() for _ in range(40)]
    p.client.availability = False
    await _verify(p, 300)
    assert await journal(rig, p.shop.shop_id) == [
        (100, 94, "undercut_first", "unconfirmed", "off_sale"),
        (1500, 1500, "off_sale", "no_change", None),
    ]
    rows = await fetch(rig, "SELECT result, resolved_at FROM price_change ORDER BY id")
    assert rows == [("unconfirmed", at(300)), ("no_change", None)]


async def test_off_sale_without_known_price_writes_no_journal_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т54: цену товара бот не видел: товар выключен, событие есть, строки журнала нет."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _set_price(rig, p, None)
    p.client.find_results = [None]
    p.client.availability = False
    assert await run_one_slice(p.ctx, p.database)
    row = await _product(rig, p)
    assert (row["tracked"], row["off_sale_at"]) == (False, p.clock.now)
    assert [n[0] for n in await _notices(rig, p)] == ["product_off_sale"]
    assert await journal(rig, p.shop.shop_id) == []


async def test_owner_untracked_product_gets_no_journal_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т55: владелец выключил товар до чтения: строки журнала нет."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _set_price(rig, p, 1500)
    p.client.find_results = [None]
    p.client.availability = False

    async def owner_untracks(method: str, key: str) -> None:
        if method == "read_availability":
            await execute(rig, "UPDATE product SET tracked=false WHERE id=:i", i=p.product_id)

    p.client.on_call = owner_untracks
    assert await run_one_slice(p.ctx, p.database)
    assert await journal(rig, p.shop.shop_id) == []


async def test_no_change_after_return_is_journaled_despite_off_sale_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т57: после возврата решение «не менять» пишется: причина отличается от `off_sale`."""
    from kaspisa.db import TenantId
    from kaspisa.pricing import Decision, Offer, Reason
    from kaspisa.worker.writer import journal_no_change

    p = await prepare(rig, redis_client, redis_prefix)
    await _set_price(rig, p, 1500)
    p.client.find_results = [None]
    p.client.availability = False
    assert await run_one_slice(p.ctx, p.database)
    verdict = Decision(
        new_price=None,
        reason=Reason.ALREADY_AT_TARGET,
        target_price=1500,
        competitor=Offer(merchant_id="other", price=1501),
    )
    async with p.database.tenant(TenantId(p.shop.tenant_id)) as scope:
        assert await journal_no_change(scope, p.product_id, verdict, 1500, "Чужой")
        await scope.commit()
    assert [(r[2], r[3]) for r in await journal(rig, p.shop.shop_id)] == [
        ("off_sale", "no_change"),
        ("already_at_target", "no_change"),
    ]


async def test_confirming_read_is_limited_to_once_per_15_minutes(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т13: «не найден, но в продаже» - отслеживается; повторное чтение не раньше 900 с."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None] * 40
    assert await run_one_slice(p.ctx, p.database)
    assert _reads(p) == 1
    for _ in range(14):  # до 854 с
        p.clock.advance(61)
        assert await run_one_slice(p.ctx, p.database)
        assert _reads(p) == 1
    p.clock.advance(61)  # 915 с
    assert await run_one_slice(p.ctx, p.database)
    assert _reads(p) == 2
    row = await _product(rig, p)
    assert (row["tracked"], row["skip_reason"]) == (True, "listing_missing")


async def test_confirming_read_boundary_is_exactly_900_seconds(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Граница Т13: на 899 с чтения нет, ровно на 900 с оно есть."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None] * 5
    assert await run_one_slice(p.ctx, p.database)
    for age, reads in ((899, 1), (900, 2)):
        p.clock.advance(61)  # товар снова подошёл по сроку проверки
        await execute(
            rig,
            "UPDATE product SET availability_checked_at=:c WHERE id=:i",
            c=p.clock.now - timedelta(seconds=age),
            i=p.product_id,
        )
        assert await run_one_slice(p.ctx, p.database)
        assert _reads(p) == reads


async def test_deleted_product_stays_tracked_and_series_continues(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т14: 404 (`None`) оставляет `listing_missing`, `skip_since` прежний, срок 900 с действует."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None] * 5
    p.client.availability = None
    assert await run_one_slice(p.ctx, p.database)
    started = await _product(rig, p)
    p.clock.advance(61)
    assert await run_one_slice(p.ctx, p.database)
    assert _reads(p) == 1
    p.clock.advance(900)
    assert await run_one_slice(p.ctx, p.database)
    assert _reads(p) == 2
    row = await _product(rig, p)
    assert (row["tracked"], row["skip_reason"]) == (True, "listing_missing")
    assert row["skip_since"] == started["skip_since"] == NOW


async def test_read_failures_keep_tracking_and_log_class_only(
    rig: Rig, redis_client: Redis, redis_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Т15: сбой чтения не выключает товар; в лог идёт имя класса без текста."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.find_results = [None] * 5
    p.client.availability_results = [UnexpectedStatusError("read_availability", 500)]
    with caplog.at_level(logging.WARNING):
        assert await run_one_slice(p.ctx, p.database)
        first = await _product(rig, p)
        p.clock.advance(901)
        p.client.availability_results = [ResponseFormatError("read_availability", ("SECRET-F",))]
        assert await run_one_slice(p.ctx, p.database)
    assert (first["tracked"], first["skip_reason"], first["checked"]) == (
        True,
        "listing_missing",
        NOW,
    )
    assert (await _product(rig, p))["tracked"] is True
    assert "UnexpectedStatusError" in caplog.text and "ResponseFormatError" in caplog.text
    assert "SECRET" not in caplog.text and "500" not in caplog.text


async def test_new_series_reads_at_once(rig: Rig, redis_client: Redis, redis_prefix: str) -> None:
    """Т16: на прошлой проверке строка была (причины нет) - чтение сразу, хотя прошло 2 минуты."""
    p = await prepare(rig, redis_client, redis_prefix)
    await execute(
        rig,
        "UPDATE product SET availability_checked_at=:c WHERE id=:i",
        c=NOW - timedelta(minutes=2),
        i=p.product_id,
    )
    p.client.find_results = [None]
    assert await run_one_slice(p.ctx, p.database)
    assert _reads(p) == 1


async def test_write_skips_when_row_disappears_and_state_is_off_sale(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т17: чтение товара `available: false`, строки нет -> `listing_missing`, запись не ушла."""
    p = await prepare(rig, redis_client, redis_prefix)
    p.client.state_available = False
    p.client.find_results = [None]
    result = await p.write(94)
    assert (result.outcome.value, result.reason) == ("skipped", "listing_missing")
    assert p.client.sent == []


# --- подтверждение записи (confirm.py) ---


async def _sent(rig: Rig, redis: Redis, prefix: str, **kw: Any) -> Prepared:
    p = await prepare(rig, redis, prefix, **kw)
    for index in range(len(p.shop.product_ids)):
        async with p.database.tenant(p.shop.tenant_id) as scope:
            product = await scope.products.get(p.shop.product_ids[index])
        assert product is not None
        assert (await p.write(94, product=product)).outcome.value == "sent"
    await hold_lease(rig, p.shop, "w1", at(100_000))
    return p


async def _verify(p: Prepared, seconds: int) -> None:
    from kaspisa.worker.confirm import verify_open_writes

    p.clock.now = at(seconds)
    await verify_open_writes(p.sctx)


async def _writes(rig: Rig, p: Prepared) -> list[tuple[Any, ...]]:
    return await fetch(
        rig,
        "SELECT status, next_verify_at FROM price_write WHERE shop_id=:s ORDER BY product_id",
        s=p.shop.shop_id,
    )


async def test_off_sale_after_write_closes_it_without_error(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т18: чтение только с 300 с; снят -> `expired`, `off_sale`, без В3 и без ошибки записи."""
    p = await _sent(rig, redis_client, redis_prefix)
    p.client.verify_results = [row_gone() for _ in range(40)]
    p.client.availability = False
    for t in range(30, 300, 30):
        await _verify(p, t)
    assert _reads(p) == 0
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 0
    await _verify(p, 300)
    assert _reads(p) == 1
    assert await _writes(rig, p) == [("expired", None)]
    assert await journal(rig, p.shop.shop_id) == [
        (100, 94, "undercut_first", "unconfirmed", "off_sale")
    ]
    pending = await fetch(rig, "SELECT notify_pending FROM price_change")
    assert pending == [(False,)]
    shop = await shop_row(rig, p.shop.shop_id)
    assert (shop["write_streak"], shop["halt"]) == (0, None)
    row = await _product(rig, p)
    assert (row["tracked"], row["off_sale_at"]) == (False, p.clock.now)
    assert [n[0] for n in await _notices(rig, p)] == ["product_off_sale"]
    # закрытие по снятию не учитывает ошибку записи (Н6)
    assert await fetch(rig, "SELECT error_counted FROM price_write") == [(False,)]


async def test_delayed_availability_does_not_halt_the_bot(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т19: чтение `true` на 300 с, `false` на 600 с у трёх товаров: ошибок нет, бот работает."""
    p = await _sent(rig, redis_client, redis_prefix, products=3)
    p.client.verify_results = [row_gone() for _ in range(100)]
    p.client.availability_results = [True, True, True, False, False, False]
    await _verify(p, 300)
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 0
    await _verify(p, 600)
    shop = await shop_row(rig, p.shop.shop_id)
    assert (shop["write_streak"], shop["halt"]) == (0, None)
    assert await _writes(rig, p) == [("expired", None)] * 3
    results = await journal(rig, p.shop.shop_id)
    assert [(r[3], r[4]) for r in results] == [("unconfirmed", "off_sale")] * 3


async def test_gone_row_without_off_sale_counts_one_error_at_600(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т19, вариант: чтение `true` на 300 и 600 с (удалён) -> одна ошибка на 600 с."""
    p = await _sent(rig, redis_client, redis_prefix)
    p.client.verify_results = [row_gone() for _ in range(40)]
    p.client.availability_results = [True, True]
    await _verify(p, 300)
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 0
    await _verify(p, 600)
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 1
    assert await _writes(rig, p) == [("expired", None)]
    assert (await journal(rig, p.shop.shop_id))[0][3:] == ("unconfirmed", "not_confirmed")
    assert (await _product(rig, p))["tracked"] is True


async def test_no_read_when_row_exists_or_write_applied(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т20: строка есть, цены не совпали - ошибка на 300 с без чтения; применено - без чтения."""
    p = await _sent(rig, redis_client, redis_prefix)
    mismatch = PriceVerification(
        applied=False,
        listing=listed_product(p.sku, p.shop.merchant_uid, 100),
        mismatches={"750000000": (94, 100)},
        store_anomalies=(),
    )
    p.client.verify_results = [mismatch for _ in range(40)]
    await _verify(p, 300)
    assert _reads(p) == 0
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 0  # срок 300 с не ошибка

    other = await _sent(rig, redis_client, redis_prefix)  # applied=True, listing=None
    await _verify(other, 300)
    assert _reads(other) == 0


async def test_batch_of_gone_rows_reads_at_most_twice_per_write(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т20: пять записей с пропавшей строкой - не больше 10 чтений за всё подтверждение."""
    p = await _sent(rig, redis_client, redis_prefix, products=5)
    p.client.verify_results = [row_gone() for _ in range(500)]
    for t in range(30, 901, 30):
        await _verify(p, t)
    assert 1 <= _reads(p) <= 10


# --- этап 35 (ADR 0057): чтение `edit-price` только на отметках 300 и 600 с ---


async def test_edit_price_is_read_only_at_300_and_600(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т4: проверки раз в 30 с, но `edit-price` читается только на отметках 300 и 600 с."""
    p = await _sent(rig, redis_client, redis_prefix)
    p.client.verify_results = [row_gone() for _ in range(20)]
    p.client.availability_results = [True, True]
    for t in range(30, 601, 30):
        before = len(p.client.calls)
        await _verify(p, t)
        new = p.client.methods()[before:]
        if t in (300, 600):
            assert new == ["verify_price", "read_availability"], t
        else:
            assert new == ["verify_price"], t
        assert _reads(p) == (0 if t < 300 else 1 if t < 600 else 2), t
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 1
    assert [r[3:] for r in await journal(rig, p.shop.shop_id)] == [("unconfirmed", "not_confirmed")]
    assert await _writes(rig, p) == [("expired", None)]


@pytest.mark.parametrize("late_only", [True, False], ids=["late_300", "late_300_and_600"])
async def test_late_first_check_after_300_reads_edit_price_once(
    late_only: bool, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т5: опоздавшая первая проверка после 300 с - отметка 300; промежуточная читать не будет."""
    p = await _sent(rig, redis_client, redis_prefix)
    p.client.verify_results = [row_gone() for _ in range(20)]
    p.client.availability_results = [True, True]
    if late_only:
        for t in range(30, 271, 30):
            await _verify(p, t)
        assert _reads(p) == 0
        await _verify(p, 350)
        assert _reads(p) == 1
        await _verify(p, 380)
        assert _reads(p) == 1
        await _verify(p, 600)
        assert _reads(p) == 2
    else:
        await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(300))
        await _verify(p, 610)
        assert _reads(p) == 1
        assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 1
        assert await _writes(rig, p) == [("expired", None)]


@pytest.mark.parametrize("failure", [False, True], ids=["not_applied", "kaspi_error"])
async def test_no_deadline_mark_between_marks(
    failure: bool, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т14: пометка «не подтверждена» ставится только на отметках, не на промежуточной проверке."""
    from kaspisa.kaspi import KaspiTransportError

    p = await _sent(rig, redis_client, redis_prefix)
    p.client.verify_results = [*[not_applied() for _ in range(9)], row_gone()]
    p.client.availability_results = [True]
    for t in range(30, 301, 30):
        await _verify(p, t)
    unmarked = [(100, 94, "undercut_first", "unconfirmed", None)]
    assert await journal(rig, p.shop.shop_id) == unmarked  # строка пропала: `defer`

    async def reported() -> bool:
        return bool((await fetch(rig, "SELECT deadline_reported FROM price_write"))[0][0])

    assert await reported() is False
    if failure:
        p.client.verify_results = [KaspiTransportError("verify_price", "timeout")]
    else:
        p.client.verify_results = [not_applied()]
    await _verify(p, 330)
    assert await journal(rig, p.shop.shop_id) == unmarked
    assert await reported() is False
    assert (await _writes(rig, p))[0][1] == at(360)
    p.client.verify_results = [not_applied() for _ in range(8)]
    for t in range(360, 571, 30):
        await _verify(p, t)
    assert await journal(rig, p.shop.shop_id) == unmarked
    assert await reported() is False
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 0
    assert (await _writes(rig, p))[0][1] == at(600)
    p.client.verify_results = [not_applied()]
    await _verify(p, 600)
    assert [r[3:] for r in await journal(rig, p.shop.shop_id)] == [("unconfirmed", "not_confirmed")]
    assert await reported() is True
    assert (await shop_row(rig, p.shop.shop_id))["write_streak"] == 1
    assert await _writes(rig, p) == [("expired", None)]
