"""Этап 33 (ADR 0053): серия ошибок записи по товару, остановка магазина по трём товарам."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

import pytest
from halt_split_testing import at, halt_state, notices, product_state, record
from redis.asyncio import Redis
from worker_testing import (
    CITY_ID,
    NOW,
    FakeClock,
    FakeKaspiClient,
    Rig,
    anomalies,
    execute,
    fetch,
    journal,
    not_applied,
    redis_client,
    redis_prefix,
    rig,
    run_one_slice,
    seed_shop,
    shop_row,
    stock_reset,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, add_open_writes, hold_lease, prepare

from kaspisa.kaspi import KaspiTransportError


async def _sent(rig: Rig, redis: Redis, prefix: str, **kw: Any) -> Prepared:
    """Запись отправлена в момент NOW; аренда за обработчиком w1."""
    p = await prepare(rig, redis, prefix, **kw)
    assert (await p.write(94)).outcome.value == "sent"
    await hold_lease(rig, p.shop, "w1", at(100_000))
    return p


async def _verify(p: Prepared, seconds: int) -> None:
    from kaspisa.worker.confirm import verify_open_writes

    p.clock.now = at(seconds)
    await verify_open_writes(p.sctx)


async def _until_deadline(p: Prepared) -> None:
    """Проверки 30, 60, ..., 300 с: запись не применилась, срок 300 с отмечен."""
    p.client.verify_results = [not_applied() for _ in range(10)]
    for t in range(30, 301, 30):
        await _verify(p, t)


async def _write_row(rig: Rig, p: Prepared) -> tuple[Any, ...]:
    rows = await fetch(
        rig,
        "SELECT status, next_verify_at, error_counted, price_change_id FROM price_write "
        "WHERE product_id=:i",
        i=p.product_id,
    )
    return rows[0]


async def _stale_copy(p: Prepared) -> Any:
    """Копия строки `price_write`, как её читает проверка до обращения к Kaspi."""
    async with p.database.tenant(p.shop.tenant_id) as scope:
        write = await scope.price_writes.get(p.product_id)
    assert write is not None
    return write


async def _set_streak(rig: Rig, product_id: int, streak: int) -> None:
    await execute(
        rig, "UPDATE product SET write_error_streak=:s WHERE id=:i", s=streak, i=product_id
    )


# --- Т2: поздние применения не меняют серию и не выключают товар ---


async def test_three_late_applications_do_not_touch_the_series(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    await hold_lease(rig, p.shop, "w1", at(100_000))
    for index in range(3):
        base = 1000 * index
        p.clock.now = at(base)
        assert (await p.write(94)).outcome.value == "sent"
        await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(base + 450))
        await _verify(p, base + 450)
        state = await product_state(rig, p.product_id)
        assert (state["streak"], state["tracked"]) == (0, True)
        assert (await halt_state(rig, p.shop.shop_id))[0] is None
        assert await notices(rig, p.product_id) == []
    assert [r[4] for r in await journal(rig, p.shop.shop_id)] == ["late_applied"] * 3


# --- Т5: итоговая ошибка ---


async def test_final_check_without_application_counts_one_product_error(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await _sent(rig, redis_client, redis_prefix)
    await _until_deadline(p)
    assert (await product_state(rig, p.product_id))["streak"] == 0  # срок 300 с не ошибка
    p.client.verify_results = [not_applied()]
    await _verify(p, 600)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (1, True)
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("expired", None, True)
    assert (await halt_state(rig, p.shop.shop_id))[0] is None


# --- Т6, Т33: двойной счёт ---


@pytest.mark.parametrize("case", ["error", "anomaly"])
async def test_stale_copy_does_not_count_the_final_error_twice(
    case: str, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т33, Т53: две проверки по одной устаревшей копии записи (`error_counted=false`)."""
    from kaspisa.worker.confirm import _verify_one

    client = FakeKaspiClient()
    client.stock_count = 5
    p = await _sent(rig, redis_client, redis_prefix, client=client)
    await execute(rig, "UPDATE product SET current_price=100 WHERE id=:i", i=p.product_id)
    await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(30))
    stale = await _stale_copy(p)
    assert stale.error_counted is False
    if case == "error":
        p.client.verify_results = [not_applied(), not_applied()]
        p.clock.now = at(600)
    else:
        p.client.verify_results = [anomalies("S1"), anomalies("S1")]
        p.clock.now = at(30)
    await _verify_one(p.sctx, stale)
    await _verify_one(p.sctx, stale)
    state = await product_state(rig, p.product_id)
    if case == "error":
        assert state["streak"] == 1
        return
    assert state["tracked"] is False
    assert await notices(rig, p.product_id, "product_store_anomalies") == [(True, False)]
    rows = await journal(rig, p.shop.shop_id)
    assert [r[2] for r in rows].count("store_anomalies") == 1
    assert (await _write_row(rig, p))[:2] == ("confirmed", None)


async def test_row_already_counted_before_the_upgrade_is_not_counted_again(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Запись, учтённая прежним кодом при отправке (`error_counted=true`), серию не растит."""
    p = await _sent(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE price_write SET error_counted=true, next_verify_at=:n", n=at(30))
    p.client.verify_results = [not_applied()]
    await _verify(p, 600)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, True)
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("expired", None, True)


async def test_stale_copy_of_a_row_closed_by_another_worker_is_dropped(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Строку уже закрыли (проверок больше нет): устаревшая проверка ничего не пишет."""
    from kaspisa.worker.confirm import _verify_one

    p = await _sent(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(30))
    stale = await _stale_copy(p)
    await execute(rig, "UPDATE price_write SET status='confirmed', next_verify_at=NULL")
    p.client.verify_results = [not_applied()]
    p.clock.now = at(600)
    await _verify_one(p.sctx, stale)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, True)
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("confirmed", None, False)


# --- Т34: замена строки ---


async def test_replaced_row_is_not_touched_by_an_outdated_final_check(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    from kaspisa.worker.confirm import _verify_one

    p = await _sent(rig, redis_client, redis_prefix)
    stale = await _stale_copy(p)
    await execute(
        rig,
        "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
        "new_price, reason, result) VALUES (:t, :s, :p, :c, 94, 90, 'undercut_first', "
        "'unconfirmed')",
        t=p.shop.tenant_id,
        s=p.shop.shop_id,
        p=p.product_id,
        c=at(500),
    )
    await execute(
        rig,
        "UPDATE price_write SET price_change_id=(SELECT max(id) FROM price_change), "
        "status='receipt', next_verify_at=:n, error_counted=false, deadline_reported=false",
        n=at(650),
    )
    row_before = await _write_row(rig, p)
    journal_before = await journal(rig, p.shop.shop_id)
    assert row_before[3] != stale.price_change_id
    p.client.verify_results = [not_applied()]
    p.clock.now = at(600)
    await _verify_one(p.sctx, stale)
    assert await _write_row(rig, p) == row_before
    assert await journal(rig, p.shop.shop_id) == journal_before
    state = await product_state(rig, p.product_id)
    assert state["streak"] == 0


# --- Т37: сбой последней проверки ---


async def test_failed_final_check_is_not_an_error_and_retries_in_30_seconds(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await _sent(rig, redis_client, redis_prefix)
    await _set_streak(rig, p.product_id, 1)
    await execute(
        rig, "UPDATE price_write SET deadline_reported=true, next_verify_at=:n", n=at(600)
    )
    p.client.verify_results = [KaspiTransportError("verify_price", "timeout")]
    await _verify(p, 600)
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("receipt", at(630), False)
    assert (await product_state(rig, p.product_id))["streak"] == 1
    p.client.verify_results = [anomalies()]
    await _verify(p, 630)
    assert (await product_state(rig, p.product_id))["streak"] == 0
    assert [r[3:] for r in await journal(rig, p.shop.shop_id)] == [("applied", "late_applied")]


async def test_failed_check_before_900_leads_to_expired_unchecked_without_an_error(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await _sent(rig, redis_client, redis_prefix)
    await _set_streak(rig, p.product_id, 1)
    await execute(
        rig, "UPDATE price_write SET deadline_reported=true, next_verify_at=:n", n=at(870)
    )
    p.client.verify_results = [KaspiTransportError("verify_price", "timeout")]
    await _verify(p, 870)
    assert (await _write_row(rig, p))[:2] == ("receipt", at(900))
    await _verify(p, 900)
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("expired", None, False)
    state = await product_state(rig, p.product_id)
    assert state["streak"] == 1
    assert [r[4] for r in await journal(rig, p.shop.shop_id)] == ["expired_unchecked"]
    # сбойные проверки итога не выясняют (ADR 0056)
    assert await fetch(rig, "SELECT resolved_at FROM price_change") == [(None,)]


# --- Т38: простой у нескольких товаров ---


async def test_idle_expiry_of_several_products_neither_counts_nor_halts(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix, products=3)
    await hold_lease(rig, p.shop, "w1", at(100_000))
    ids = p.shop.product_ids
    for product_id in ids:
        await _set_streak(rig, product_id, 2)
    await add_open_writes(rig, p.shop, ids, {}, sent_at=NOW, next_verify_at=at(30))
    await _verify(p, 900)
    assert [r[4] for r in await journal(rig, p.shop.shop_id)] == ["expired_unchecked"] * 3
    for product_id in ids:
        state = await product_state(rig, product_id)
        assert (state["streak"], state["tracked"]) == (2, True)
        assert await notices(rig, product_id) == []
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
    assert p.client.verified == []


# --- Т8: выключение товара ---


async def test_third_final_error_untracks_the_product_once(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    from kaspisa.worker.confirm import untrack_write_errors

    p = await prepare(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE product SET current_price=100 WHERE id=:i", i=p.product_id)
    await _set_streak(rig, p.product_id, 2)
    await record(p.database, p.shop, p.product_id, 10)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, False)
    assert await notices(rig, p.product_id) == [(True, False)]
    assert await journal(rig, p.shop.shop_id) == [(100, 100, "write_errors", "no_change", None)]
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
    async with p.database.tenant(p.shop.tenant_id) as scope:
        product = await scope.products.get_for_update(p.product_id)
        assert product is not None
        assert await untrack_write_errors(scope, product, at(20)) is False
        await scope.commit()
    assert await notices(rig, p.product_id) == [(True, False)]
    assert len(await journal(rig, p.shop.shop_id)) == 1


async def test_untracking_without_a_known_price_writes_no_journal_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix)
    await _set_streak(rig, p.product_id, 2)
    await record(p.database, p.shop, p.product_id, 10)
    assert (await product_state(rig, p.product_id))["tracked"] is False
    assert await notices(rig, p.product_id) == [(True, False)]
    assert await journal(rig, p.shop.shop_id) == []


# --- Т9: другие товары работают дальше ---


@pytest.mark.parametrize("reason", ["write_errors", "store_anomalies"])
async def test_other_products_keep_working_after_one_is_untracked(
    reason: str, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т51: товар выключен ошибками записи или аномалией складов, остальные работают."""
    if reason == "write_errors":
        p = await prepare(rig, redis_client, redis_prefix, products=2)
        first = p.shop.product_ids[0]
        await _set_streak(rig, first, 2)
        await record(p.database, p.shop, first, 10)
    else:
        client = FakeKaspiClient()
        client.stock_count = 5
        p = await _sent(rig, redis_client, redis_prefix, products=2, client=client)
        first = p.product_id
        p.client.verify_results = [anomalies("S1")]
        await _verify(p, 30)
    (second,) = (i for i in p.shop.product_ids if i != first)
    assert (await product_state(rig, first))["tracked"] is False
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
    await execute(
        rig, "UPDATE shop SET claimed_by=NULL, claimed_until=NULL WHERE id=:i", i=p.shop.shop_id
    )
    p.clock.now = at(40)
    assert await run_one_slice(p.ctx, p.database, at(40))
    rows = await fetch(rig, "SELECT id, decision_write, last_checked_at FROM product ORDER BY id")
    by_id = {row[0]: row for row in rows}
    assert by_id[second][1] == "sent"
    assert by_id[first][1:] == (None, None)


# --- Т11, Т12, Т32: ошибки записи у товаров магазин не останавливают ---


async def test_errors_of_one_product_untrack_it_without_halting(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т11."""
    p = await prepare(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE product SET current_price=100 WHERE id=:i", i=p.product_id)
    for seconds in (10, 20, 30):
        await record(p.database, p.shop, p.product_id, seconds)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, False)
    assert await notices(rig, p.product_id) == [(True, False)]
    await record(p.database, p.shop, p.product_id, 40)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, False)
    assert await notices(rig, p.product_id) == [(True, False)]
    rows = await journal(rig, p.shop.shop_id)
    assert [r[2] for r in rows] == ["write_errors"]
    assert await halt_state(rig, p.shop.shop_id) == (None, None)


@pytest.mark.parametrize("count", [3, 5])
async def test_errors_of_different_products_do_not_halt_the_shop(
    count: int, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т12."""
    p = await prepare(rig, redis_client, redis_prefix, products=count)
    for index, product_id in enumerate(p.shop.product_ids):
        await record(p.database, p.shop, product_id, 10 * (index + 1))
    assert await halt_state(rig, p.shop.shop_id) == (None, None)
    for product_id in p.shop.product_ids:
        state = await product_state(rig, product_id)
        assert (state["streak"], state["tracked"]) == (1, True)
        assert await notices(rig, product_id) == []


async def test_single_product_cannot_halt_the_shop_by_reenabling(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т32."""
    p = await prepare(rig, redis_client, redis_prefix)
    for round_index in range(2):
        for step in range(3):
            await record(p.database, p.shop, p.product_id, 100 * round_index + 10 * (step + 1))
        assert (await product_state(rig, p.product_id))["tracked"] is False
        await execute(rig, "UPDATE product SET tracked=true WHERE id=:i", i=p.product_id)
    await record(p.database, p.shop, p.product_id, 500)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (1, True)
    assert await halt_state(rig, p.shop.shop_id) == (None, None)


async def test_reenabled_product_endures_three_new_errors(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т27."""
    p = await prepare(rig, redis_client, redis_prefix)
    await _set_streak(rig, p.product_id, 2)
    await record(p.database, p.shop, p.product_id, 10)
    await execute(rig, "UPDATE product SET tracked=true WHERE id=:i", i=p.product_id)
    await record(p.database, p.shop, p.product_id, 20)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (1, True)


# --- Т14: параллельные итоговые ошибки ---


async def test_parallel_final_errors_of_five_products_without_deadlock(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    p = await prepare(rig, redis_client, redis_prefix, products=5)
    database = rig.new_database()
    await asyncio.gather(
        *(record(database, p.shop, product_id, 10) for product_id in p.shop.product_ids)
    )
    assert await halt_state(rig, p.shop.shop_id) == (None, None)
    for product_id in p.shop.product_ids:
        state = await product_state(rig, product_id)
        assert (state["streak"], state["tracked"]) == (1, True)


# --- Т39: замена записи до итоговой проверки ---


async def test_replacement_before_the_final_check_is_not_an_error(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    from kaspisa.worker.confirm import _verify_one

    p = await _sent(rig, redis_client, redis_prefix)
    await _set_streak(rig, p.product_id, 1)
    old = await _stale_copy(p)
    p.clock.now = at(610)
    assert (await p.write(90)).outcome.value == "sent"
    _, _, counted, change_id = await _write_row(rig, p)
    assert change_id != old.price_change_id
    assert counted is False
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (1, True)
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
    row_before = await _write_row(rig, p)
    journal_before = await journal(rig, p.shop.shop_id)
    p.client.verify_results = [not_applied()]
    p.clock.now = at(620)
    await _verify_one(p.sctx, old)
    assert await _write_row(rig, p) == row_before
    assert await journal(rig, p.shop.shop_id) == journal_before
    assert (await product_state(rig, p.product_id))["streak"] == 1


# --- серия товара и остальные побочные действия в одной транзакции ---


async def test_applied_write_with_stock_reset_zeroes_the_series_and_untracks(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    client = FakeKaspiClient()
    client.stock_count = 5
    p = await _sent(rig, redis_client, redis_prefix, client=client)
    await _set_streak(rig, p.product_id, 2)
    p.client.verify_results = [stock_reset()]
    await _verify(p, 30)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (0, False)
    assert await notices(rig, p.product_id) == []


@pytest.mark.parametrize(("before", "after"), [(1, 1), (2, 2)])
async def test_final_error_with_stock_reset_keeps_the_reset_as_the_only_reason(
    before: int, after: int, rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т40 (Н15): товар выключен сбросом, ошибка не засчитана, пометок ошибок нет."""
    client = FakeKaspiClient()
    client.stock_count = 5
    p = await _sent(rig, redis_client, redis_prefix, client=client)
    await execute(rig, "UPDATE product SET current_price=100 WHERE id=:i", i=p.product_id)
    await _until_deadline(p)
    await _set_streak(rig, p.product_id, before)
    p.client.verify_results = [stock_reset(applied=False, mismatches={CITY_ID: (94, 95)})]
    await _verify(p, 600)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (after, False)
    reset = await fetch(
        rig,
        "SELECT stock_reset_at, stock_reset_points FROM product WHERE id=:i",
        i=p.product_id,
    )
    assert reset == [(at(600), "S1")]
    assert await notices(rig, p.product_id) == []
    assert await notices(rig, p.product_id, "product_store_anomalies") == []
    assert await journal(rig, p.shop.shop_id) == [
        (100, 94, "undercut_first", "unconfirmed", "not_confirmed; stock_reset:S1")
    ]
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
    assert (await _write_row(rig, p))[2] is True


@pytest.mark.parametrize("verdict_extra", [(), ("S2",)])
async def test_stock_reset_with_other_anomaly_untracks_by_the_reset_only(
    verdict_extra: tuple[str, ...], rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т41 (Н15): третий товар со сбросом остатка; магазин не останавливается."""
    client = FakeKaspiClient()
    client.stock_count = 5
    p = await _sent(rig, redis_client, redis_prefix, products=3, client=client)
    c = p.product_id
    a, b = (i for i in p.shop.product_ids if i != c)
    await record(p.database, p.shop, a, 10)
    await record(p.database, p.shop, b, 20)
    await _until_deadline(p)
    p.client.verify_results = [
        stock_reset(applied=False, mismatches={CITY_ID: (94, 95)}, extra=verdict_extra)
    ]
    await _verify(p, 600)
    assert await halt_state(rig, p.shop.shop_id) == (None, None)
    state = await product_state(rig, c)
    assert (state["streak"], state["tracked"]) == (0, False)
    points = await fetch(rig, "SELECT stock_reset_points FROM product WHERE id=:i", i=c)
    assert points == [("S1",)]
    assert await notices(rig, c) == []
    assert await notices(rig, c, "product_store_anomalies") == []
    for other in (a, b):
        state = await product_state(rig, other)
        assert (state["streak"], state["tracked"]) == (1, True)


async def test_final_error_of_a_product_untracked_by_the_owner_is_not_counted(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т55 (Н18): ошибка у выключенного владельцем товара серию не меняет."""
    p = await _sent(rig, redis_client, redis_prefix)
    await execute(rig, "UPDATE product SET current_price=100 WHERE id=:i", i=p.product_id)
    await _set_streak(rig, p.product_id, 2)
    await execute(rig, "UPDATE product SET tracked=false WHERE id=:i", i=p.product_id)
    await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(600))
    p.client.verify_results = [not_applied()]
    await _verify(p, 600)
    state = await product_state(rig, p.product_id)
    assert (state["streak"], state["tracked"]) == (2, False)
    assert await notices(rig, p.product_id) == []
    rows = await journal(rig, p.shop.shop_id)
    assert "write_errors" not in [r[2] for r in rows]
    status, next_at, counted, _ = await _write_row(rig, p)
    assert (status, next_at, counted) == ("expired", None, True)
    assert (await halt_state(rig, p.shop.shop_id))[0] is None
