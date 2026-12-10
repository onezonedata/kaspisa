"""Т37-Т44, Т86 этапа 30: Г9 «Текущая цена вне границ» отдельным сообщением (ADR 0049)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from api_notices_testing import (
    choose_at,
    cycle,
    decide,
    enable_all,
    notice,
    observe,
    seed,
    setup,
    skip,
    telegram,
    texts,
    tracked,
)
from api_notify_testing import T, clock_of, sent_messages, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    sql_exec,
)
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.notice_steps import notify_out_of_bounds
from kaspisa.api.notices import DIGEST_STATE_KINDS
from kaspisa.api.telegram import text_out_of_bounds
from kaspisa.db import NotificationKind, SkipReason, TenantId

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
HOUR = 3600
BELOW = "out_of_bounds"


async def _outside(
    deps: ApiDeps,
    raw: AsyncEngine,
    tenant: TenantId,
    shop: uuid.UUID,
    price: int = 8500,
    *,
    title: str = "Чехол",
    sku: str = "1001",
) -> int:
    """Отслеживаемый товар с решением «цена вне границ» (границы 9000-14000)."""
    return await tracked(
        raw, tenant, shop, decision_reason=BELOW, current_price=price, title=title, sku=sku
    )


# --- Т37-Т39 ---


@pytest.mark.parametrize("mode", ["live", "dry_run"])
async def test_out_of_bounds_is_a_separate_message_in_both_modes(
    deps: ApiDeps, raw_engine: AsyncEngine, mode: str
) -> None:
    """Т37, Т38: сообщение с названием, артикулом, ценой, границей и действием."""
    tenant, shop = await setup(deps, raw_engine, bot_mode=mode)
    await seed(deps)
    await _outside(deps, raw_engine, tenant, shop)
    with telegram() as mock:
        await cycle(deps)
        assert texts(mock) == [
            "kaspisa: магазин 12345, товар «Чехол» (артикул 1001): текущая цена 8500 тенге "
            "ниже минимальной 9000 тенге. Бот такую цену не меняет. Исправьте цену в кабинете "
            "Kaspi или измените границы цены товара в kaspisa."
        ]
        await cycle(deps)
        assert len(sent_messages(mock)) == 1


async def test_out_of_bounds_works_for_off_mode_product_entered_in_dry_run(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Д2: режим не проверяется, кроме «Выключен», где новых входов не бывает."""
    tenant, shop = await setup(deps, raw_engine, bot_mode="off")
    await seed(deps)
    await _outside(deps, raw_engine, tenant, shop)
    with telegram() as mock:
        await cycle(deps)
        assert len(sent_messages(mock)) == 1


def test_text_below_and_above() -> None:
    """Т39: «ниже минимальной» при 8500 < 9000, «выше рекомендованной» при 15000 > 14000."""
    below = text_out_of_bounds("12345", "Чехол", "1001", 8500, 9000, 14000)
    assert "текущая цена 8500 тенге ниже минимальной 9000 тенге" in below
    above = text_out_of_bounds("12345", "Чехол", "1001", 15000, 9000, 14000)
    assert "текущая цена 15000 тенге выше рекомендованной 14000 тенге" in above
    assert "kaspisa: магазин 12345, товар «Чехол» (артикул 1001): " in above
    assert above.endswith("измените границы цены товара в kaspisa.")


def test_text_cleans_and_cuts_title() -> None:
    """Название очищается от переводов строк и обрезается до 60 символов."""
    message = text_out_of_bounds("1", "A\nB" + "x" * 100, "s", 1, 2, 3)
    assert "\n" not in message
    assert "«A B" + "x" * 56 + "…»" in message
    assert "без номера" in text_out_of_bounds(None, "t", "s", 1, 2, 3)


# --- Т40 ---


async def test_out_of_bounds_not_repeated_within_hour(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т40: пока вне границ - один раз; вышел и вернулся через 10 минут - нет; через 61 - есть."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop)
    with telegram() as mock:
        await decide(deps, tenant, pid, BELOW, current_price=8500)
        await cycle(deps)
        assert len(sent_messages(mock)) == 1
        await cycle(deps, 600)
        await cycle(deps, 1800)
        assert len(sent_messages(mock)) == 1
        await decide(deps, tenant, pid, "undercut_first")
        await cycle(deps)
        await cycle(deps, 600)
        await decide(deps, tenant, pid, BELOW, current_price=8500)  # вернулся через ~10 минут
        await cycle(deps)
        await cycle(deps)
        assert len(sent_messages(mock)) == 1
        row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
        assert row is not None
        assert (row["active"], row["handled"]) == (True, True)
        await decide(deps, tenant, pid, "undercut_first")
        await cycle(deps)
        await cycle(deps, HOUR)
        await decide(deps, tenant, pid, BELOW, current_price=8500)  # прошло больше часа
        await cycle(deps)
        assert len(sent_messages(mock)) == 2


# --- Т41 ---


async def test_three_products_one_message_per_pass(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т41: три товара вошли одновременно - по одному сообщению за проход, три прохода."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    for number in range(3):
        await _outside(deps, raw_engine, tenant, shop, title=f"Товар {number}", sku=str(number))
    with telegram() as mock:
        for expected in (1, 2, 3, 3):
            await cycle(deps)
            assert len(sent_messages(mock)) == expected
        sent = texts(mock)
    # по `seen_at`, затем по `id`
    assert [f"Товар {n}" in sent[n] for n in range(3)] == [True] * 3


# --- Т42 ---


async def test_disabled_kind_sends_nothing_and_marks_handled(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т42: Г9 выключен - запроса нет, строка `handled = true`."""
    tenant, shop = await setup(deps, raw_engine)
    await choose_at(
        deps, tenant, K.PRICE_OUT_OF_BOUNDS, False, clock_of(deps).now - timedelta(days=1)
    )
    await seed(deps)
    pid = await _outside(deps, raw_engine, tenant, shop)
    with telegram() as mock:
        await cycle(deps)
        await cycle(deps)
        assert sent_messages(mock) == []
    row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
    assert row is not None
    assert (row["active"], row["handled"]) == (True, True)


async def test_kind_disabled_between_entry_and_send_marks_handled(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """П22: вид выключили между наблюдением и отправкой - гасится без сообщения."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    pid = await _outside(deps, raw_engine, tenant, shop)
    await observe(deps)
    await choose_at(deps, tenant, K.PRICE_OUT_OF_BOUNDS, False, clock_of(deps).now)
    with telegram() as mock:
        await notify_out_of_bounds(deps)
        assert sent_messages(mock) == []
    row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
    assert row is not None
    assert row["handled"] is True


# --- Т43 ---


async def test_telegram_failure_keeps_row_and_next_pass_sends(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т43: сбой Telegram - строка остаётся, следующий проход отправляет."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await _outside(deps, raw_engine, tenant, shop)
    with telegram() as mock:
        route = mock.post(url_of(T)).mock(side_effect=[httpx.Response(500), httpx.Response(200)])
        await cycle(deps)
        assert route.call_count == 1
        row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
        assert row is not None
        assert (row["active"], row["handled"], row["sent_at"]) == (True, False, None)
        await cycle(deps)
        assert route.call_count == 2
        row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
        assert row is not None
        assert row["handled"] is True
        assert row["sent_at"] is not None


async def test_unsent_row_older_than_a_day_is_silenced(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т43: строка старше 24 часов гасится без сообщения."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await _outside(deps, raw_engine, tenant, shop)
    await observe(deps)
    await sql_exec(
        raw_engine,
        "UPDATE product_notice SET seen_at = :s WHERE product_id = :p",
        s=clock_of(deps).now - timedelta(hours=25),
        p=pid,
    )
    with telegram() as mock:
        await notify_out_of_bounds(deps)
        assert sent_messages(mock) == []
    row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
    assert row is not None
    assert (row["handled"], row["sent_at"]) == (True, None)


async def test_no_telegram_settings_silences_row(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """П5: Telegram не настроен - строка гасится, после настройки старое не приходит."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await _outside(deps, raw_engine, tenant, shop)
    async with deps.database.tenant(tenant) as scope:
        await scope.telegram.delete()
        await scope.commit()
    with telegram() as mock:
        await cycle(deps)
        assert sent_messages(mock) == []
    row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
    assert row is not None
    assert row["handled"] is True


# --- Т44 ---


def test_out_of_bounds_is_not_a_digest_kind() -> None:
    """Т44 (часть 2): Г9 не входит в виды сводки; полный тест текста сводки - часть 3."""
    assert K.PRICE_OUT_OF_BOUNDS not in DIGEST_STATE_KINDS
    assert set(DIGEST_STATE_KINDS) == {
        K.WRITE_REFUSED,
        K.PRODUCT_MISSING,
        K.CHECK_FAILING,
        K.OWN_OFFER_MISSING,
        K.BOUNDS_MISSING,
        K.COMPETITORS_UNSEEN,
    }


# --- Т86 ---


async def test_waiting_row_does_not_hold_the_queue(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т86: ждущая строка А не держит очередь: сообщение о Б уходит, об А - после проверки."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    first = await _outside(deps, raw_engine, tenant, shop, title="Товар А", sku="a")
    with telegram() as mock:
        await observe(deps)  # А вошёл; отправки ещё не было
        await skip(deps, tenant, first, SkipReason.KASPI_ERROR)
        second = await _outside(deps, raw_engine, tenant, shop, 15000, title="Товар Б", sku="b")
        await cycle(deps)  # Б вошёл; ждущая А не мешает
        assert len(sent_messages(mock)) == 1
        assert "«Товар Б»" in texts(mock)[0]
        assert "выше рекомендованной 14000" in texts(mock)[0]
        waiting = await notice(raw_engine, tenant, first, K.PRICE_OUT_OF_BOUNDS)
        assert waiting is not None
        assert (waiting["active"], waiting["handled"]) == (True, False)
        await cycle(deps)
        assert len(sent_messages(mock)) == 1
        await decide(deps, tenant, first, BELOW, current_price=8500)
        await cycle(deps)
        assert len(sent_messages(mock)) == 2
        assert "«Товар А»" in texts(mock)[1]
        again = await notice(raw_engine, tenant, second, K.PRICE_OUT_OF_BOUNDS)
        assert again is not None
        assert again["handled"] is True
