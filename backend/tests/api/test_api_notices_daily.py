"""Т68-Т70, Т84 этапа 30: дневная сводка Г12 в 21:00 по времени Астаны (ADR 0049)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import respx
from api_notices_testing import (
    choose_at,
    daily,
    enable_all,
    seed,
    setup,
    state_row,
    telegram,
    texts,
    tracked,
    write_change,
)
from api_notify_testing import T, clock_of, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
)
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api import notices as rules
from kaspisa.db import NotificationKind, PriceChangeResult

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind


def _utc(day: int, hour: int, minute: int = 0, second: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def test_astana_time_is_a_constant_offset_of_five_hours() -> None:
    """Т68: время Астаны - постоянное смещение UTC+5, а не системная база поясов."""
    assert rules.ASTANA_TZ.utcoffset(None) == timedelta(hours=5)


async def test_daily_summary_arrives_at_21_astana_once_a_day(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т68: 15:59 UTC - нет; 16:00 - одно сообщение за 08.12; 16:30 - нет; завтра - снова."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, _ = await setup(deps, raw_engine, uid="12345")
    await enable_all(deps, tenant)
    await seed(deps)
    clock = clock_of(deps)
    with telegram() as mock:
        clock.now = _utc(8, 15, 59)
        await daily(deps)
        assert texts(mock) == []
        clock.now = _utc(8, 16, 0)
        await daily(deps)
        sent = texts(mock)
        assert len(sent) == 1
        assert sent[0].splitlines()[0] == "kaspisa: магазин 12345, сводка за 08.12."
        clock.now = _utc(8, 16, 30)
        await daily(deps)
        assert len(texts(mock)) == 1
        clock.now = _utc(9, 16, 0)
        await daily(deps)
        sent = texts(mock)
    assert len(sent) == 2
    assert "сводка за 09.12." in sent[1]


async def test_daily_summary_counts(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т69: изменено цен (в том числе по бонусам), товаров, Г1-Г7 и Г8-Г11 с Г9; нули опущены."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, shop = await setup(deps, raw_engine, uid="12345")
    await enable_all(deps, tenant)
    await seed(deps)
    first = await tracked(raw_engine, tenant, shop)
    second = await tracked(raw_engine, tenant, shop)
    third = await tracked(raw_engine, tenant, shop)
    fourth = await tracked(raw_engine, tenant, shop)
    morning = _utc(8, 5, 0)
    for _ in range(2):
        await write_change(deps, tenant, first, reason="no_competitors_raised_to_max", at=morning)
    await write_change(deps, tenant, second, reason="no_competitors_raised_to_max", at=morning)
    await write_change(deps, tenant, third, place=2, at=morning)
    await write_change(deps, tenant, fourth, reason="bonus_step_down", at=morning)
    await write_change(deps, tenant, fourth, result=PriceChangeResult.FAILED, at=morning)
    await write_change(deps, tenant, fourth, result=PriceChangeResult.DRY_RUN, at=morning)
    for _ in range(2):
        await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await tracked(raw_engine, tenant, shop, decision_reason="out_of_bounds", current_price=8500)
    await tracked(raw_engine, tenant, shop, decision_reason="bounds_missing")
    await tracked(raw_engine, tenant, shop, decision_reason="competitors_unseen")
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 16, 0)
        await daily(deps)
        sent = texts(mock)
    assert sent == [
        "kaspisa: магазин 12345, сводка за 08.12.\n"
        "Изменено цен: 5 (товаров: 4).\n"
        "Рекомендованная цена — конкурентов нет: 2 товара\n"
        "Бот борется не за первое место: 1 товар\n"
        "Сейчас: своего магазина нет в карточке — 2; цена вне границ — 1; "
        "не заданы границы цены — 1; конкуренты не прочитаны — 1"
    ]


async def test_daily_summary_without_events_keeps_only_changed_line(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т69: нулевые строки опущены, строка «Изменено цен» есть всегда."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, shop = await setup(deps, raw_engine, uid="12345")
    await enable_all(deps, tenant)
    await seed(deps)
    await tracked(raw_engine, tenant, shop)
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 16, 0)
        await daily(deps)
        sent = texts(mock)
    assert sent == ["kaspisa: магазин 12345, сводка за 08.12.\nИзменено цен: 0 (товаров: 0)."]


async def test_daily_summary_is_off_by_default(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т70: Г12 выключен по умолчанию - сообщения нет."""
    clock_of(deps).now = _utc(8, 15, 0)
    await setup(deps, raw_engine)
    await seed(deps)
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 16, 0)
        await daily(deps)
        assert texts(mock) == []


async def test_daily_summary_enabled_after_21_waits_for_next_day(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т70: включён в 21:30 - сегодня нет, завтра есть."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, _ = await setup(deps, raw_engine)
    await seed(deps)
    await choose_at(deps, tenant, K.DAILY_SUMMARY, True, _utc(8, 16, 30))
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 16, 35)
        await daily(deps)
        assert texts(mock) == []
        clock_of(deps).now = _utc(9, 16, 0)
        await daily(deps)
        assert len(texts(mock)) == 1


async def test_daily_summary_is_silent_in_dry_run(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т70: в режиме «Проверка без записи» Г12 не приходит."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, _ = await setup(deps, raw_engine, bot_mode="dry_run")
    await enable_all(deps, tenant)
    await seed(deps)
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 16, 0)
        await daily(deps)
        assert texts(mock) == []


async def test_daily_summary_late_in_the_day_covers_the_astana_day(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т84: API не работал в 21:00 - в 23:59 Астаны сводка за 08.12 с периодом с 19:00 UTC."""
    clock_of(deps).now = _utc(8, 18, 58, 30)
    tenant, shop = await setup(deps, raw_engine, uid="12345")
    await enable_all(deps, tenant)
    await seed(deps)  # 18:59:00
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, at=_utc(7, 18, 59, 59))  # до местной полуночи
    await write_change(deps, tenant, product, at=_utc(7, 19, 0))  # ровно в местную полночь
    with telegram() as mock:
        await daily(deps)
        sent = texts(mock)
    assert sent == ["kaspisa: магазин 12345, сводка за 08.12.\nИзменено цен: 1 (товаров: 1)."]


async def test_daily_summary_is_not_sent_for_a_missed_day(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т84: первый проход в 19:00 UTC (00:00 Астаны) сводки за 08.12 не даёт и не досылает."""
    clock_of(deps).now = _utc(8, 18, 0)
    tenant, _ = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    with telegram() as mock:
        clock_of(deps).now = _utc(8, 19, 0)
        await daily(deps)
        assert texts(mock) == []
        state = await state_row(raw_engine, tenant)
        assert state is not None
        assert state["daily_on"] is None
        clock_of(deps).now = _utc(9, 16, 0)
        await daily(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert "сводка за 09.12." in sent[0]


async def test_daily_summary_failure_is_retried(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Н18: сбой Telegram - день не помечен разобранным, следующий проход повторяет."""
    clock_of(deps).now = _utc(8, 15, 0)
    tenant, _ = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    assert await state_row(raw_engine, tenant) is not None
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).side_effect = [httpx.Response(500), httpx.Response(200)]
    with mock:
        clock_of(deps).now = _utc(8, 16, 0)
        await daily(deps)
        state = await state_row(raw_engine, tenant)
        assert state is not None
        assert state["daily_on"] is None
        await daily(deps, 30)
        state = await state_row(raw_engine, tenant)
        assert state is not None
        assert state["daily_on"] is not None
        assert len(texts(mock)) == 2
