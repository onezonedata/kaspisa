"""Этап 30, добор тестов: повторы при возвратах, Telegram без настройки, дубли Г12 при сбое.

Закрывает пробелы сверки с файлом этапа: два возврата в состояние внутри часа (дрожание не
стирается пропуском), настройка Telegram после погашенных событий и фактическое поведение
Г12 при сбое Telegram по одному из магазинов.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx
from api_notices_testing import (
    cycle,
    daily,
    decide,
    digest,
    enable_all,
    notice,
    observe,
    seed,
    set_shop,
    setup,
    telegram,
    texts,
    tracked,
    write_change,
)
from api_notify_testing import T, clock_of, save_telegram, sent_messages, shop_of, url_of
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
from kaspisa.db import NotificationKind

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
MINUTE = 60.0


async def test_out_of_bounds_two_returns_inside_an_hour_stay_silent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Г9: сообщение в T0, возвраты в T0+10 и T0+20 минут молчат, возврат после часа приходит."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    with telegram() as mock:
        await decide(deps, tenant, product, "out_of_bounds", current_price=8500)
        await cycle(deps)
        assert len(sent_messages(mock)) == 1
        for _ in range(2):  # два выхода и два возврата внутри часа
            await decide(deps, tenant, product, "undercut_first")
            await cycle(deps)
            clock_of(deps).advance(10 * MINUTE)
            await decide(deps, tenant, product, "out_of_bounds", current_price=8500)
            await cycle(deps)
            await cycle(deps)
        assert len(sent_messages(mock)) == 1
        await decide(deps, tenant, product, "undercut_first")
        await cycle(deps)
        clock_of(deps).advance(61 * MINUTE)
        await decide(deps, tenant, product, "out_of_bounds", current_price=8500)
        await cycle(deps)
        assert len(sent_messages(mock)) == 2


async def test_digest_kind_two_returns_inside_an_hour_stay_silent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Вид сводки (Г8): два возврата внутри часа не дают повтора; после часа сообщение есть."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    with telegram() as mock:
        await decide(deps, tenant, product, "own_offer_missing")
        await observe(deps)
        await digest(deps, 301)
        assert len(texts(mock)) == 1
        for _ in range(2):
            await decide(deps, tenant, product, "undercut_first")
            await observe(deps)
            clock_of(deps).advance(10 * MINUTE)
            await decide(deps, tenant, product, "own_offer_missing")
            await observe(deps)
            await digest(deps, 301)
        assert len(texts(mock)) == 1
        await decide(deps, tenant, product, "undercut_first")
        await observe(deps)
        clock_of(deps).advance(61 * MINUTE)
        await decide(deps, tenant, product, "own_offer_missing")
        await observe(deps)
        await digest(deps, 301)
        assert len(texts(mock)) == 2


@pytest.mark.parametrize("reason", ["own_offer_missing", "bounds_missing", "competitors_unseen"])
async def test_mode_switched_to_dry_run_before_digest_silences_decision_states(
    deps: ApiDeps, raw_engine: AsyncEngine, reason: str
) -> None:
    """Г8, Г10, Г11: вход замечен в «Работает», до сводки бот переведён в «Проверку» - молчание."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, decision_reason=reason)
    await observe(deps)
    await set_shop(raw_engine, shop, bot_mode="dry_run")
    with telegram() as mock:
        await digest(deps, 11 * MINUTE)  # у Г10 выдержка 10 минут уже прошла
        assert texts(mock) == []
    row = await notice(raw_engine, tenant, product, NotificationKind(reason))
    assert row is not None
    assert row["handled"] is True


async def test_not_first_place_after_jitter_is_still_one_entry(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Г7: места 2, 3, 2 с паузами больше часа - одна пометка: это одно состояние, не вход.

    В Т55 повтор глушит дрожание; здесь паузы его снимают, и молчать должна сама логика входа.
    """
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, place=2)
    with telegram() as mock:
        await digest(deps, 301)
        assert len(texts(mock)) == 1
        for place in (3, 2):
            clock_of(deps).advance(61 * MINUTE)
            await write_change(deps, tenant, product, place=place)
            await digest(deps, 301)
        assert len(texts(mock)) == 1
        clock_of(deps).advance(61 * MINUTE)
        await write_change(deps, tenant, product, place=1)  # выход
        await digest(deps, 301)
        clock_of(deps).advance(61 * MINUTE)
        await write_change(deps, tenant, product, place=2)  # новый вход
        await digest(deps, 301)
        assert len(texts(mock)) == 2


async def test_events_dropped_without_telegram_do_not_come_after_setup(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Г9 и сводка у арендатора без Telegram гасятся; после настройки несколько проходов - 0."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    outside = await tracked(raw_engine, tenant, shop, sku="out")
    missing = await tracked(raw_engine, tenant, shop, sku="own")
    async with deps.database.tenant(tenant) as scope:
        await scope.telegram.delete()
        await scope.commit()
    await decide(deps, tenant, outside, "out_of_bounds", current_price=8500)
    await decide(deps, tenant, missing, "own_offer_missing")
    await write_change(deps, tenant, missing, reason="no_competitors_raised_to_max")
    with telegram() as mock:
        await cycle(deps)
        await digest(deps, 301)
        assert sent_messages(mock) == []
    await save_telegram(deps, tenant)
    with telegram() as mock:
        for _ in range(4):
            await cycle(deps, 301)
            await digest(deps, 301)
        assert sent_messages(mock) == []


async def test_daily_summary_failure_for_one_shop_repeats_messages_of_the_other(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Г12, П38: сбой Telegram по второму магазину - повтор шлёт сообщение первого ещё раз.

    Фактическое поведение: день разбирается целиком, отметка `daily_on` одна на арендатора.
    Сводка (в отличие от Г12) пишет отметки по магазинам и дублей не даёт.
    """
    clock_of(deps).now = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    tenant, _ = await setup(deps, raw_engine)
    await shop_of(deps, raw_engine, tenant, "40002", bot_mode="live")
    await enable_all(deps, tenant)
    await seed(deps)
    mock = respx.mock(assert_all_called=False)
    route = mock.post(url_of(T))
    route.side_effect = [
        httpx.Response(200),
        httpx.Response(500),
        httpx.Response(200),
        httpx.Response(200),
    ]
    with mock:
        clock_of(deps).now = datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
        await daily(deps)
        await daily(deps, 30)
        sent = texts(mock)
        statuses = [call.response.status_code for call in route.calls]
    assert statuses == [200, 500, 200, 200]
    assert len(sent) == 4
    assert sent[0] == sent[2]  # магазин, которому уже ушло, получил сообщение второй раз
    assert sent[1] == sent[3]
    assert sent[0] != sent[1]
