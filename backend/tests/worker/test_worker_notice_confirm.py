"""Т51, Т52 этапа 30: события записи и В3, когда итог строки ставит настоящее подтверждение.

Итог ставит `verify_open_writes` обработчика, а не тест: так поздно применённая запись проходит
ту же ветку, что и на живом магазине (ADR 0049, П27).
"""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
import respx
from redis.asyncio import Redis
from worker_testing import (
    NOW,
    Rig,
    execute,
    fetch,
    not_applied,
    redis_client,
    redis_prefix,
    rig,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, hold_lease, prepare

from kaspisa.api import ApiDeps, notice_steps
from kaspisa.api.telegram import Notifier
from kaspisa.db import NotificationKind
from kaspisa.pricing import Decision, Offer, Reason
from kaspisa.security import Secret

TOKEN = "123456789:" + "A" * 35
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
NOT_FIRST = "бот борется не за первое место"
UNCONFIRMED = "итог записи цены неизвестен: Kaspi не подтвердил цену 94 тенге"


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


def _place_two() -> Decision:
    """Решение с пометкой события записи: бот борется за второе место (Г7)."""
    return Decision(
        new_price=94,
        reason=Reason.UNDERCUT_FIRST,
        target_price=94,
        competitor=Offer(merchant_id="other", price=95),
        place=2,
    )


class Stand:
    """Цикл уведомлений API поверх базы стенда обработчика; часы общие с обработчиком."""

    def __init__(self, p: Prepared, deps: ApiDeps, mock: respx.MockRouter) -> None:
        self.p = p
        self.deps = deps
        self.mock = mock

    async def digest(self, seconds: int) -> list[str]:
        """Часы на `seconds` с после отправки записи и один проход сводки; все тексты Telegram."""
        self.p.clock.now = at(seconds)
        await notice_steps.notify_digest(self.deps)
        return [
            json.loads(call.request.content)["text"]
            for call in self.mock.calls
            if call.request.url.host == "api.telegram.org"
        ]


@pytest.fixture
async def stand_factory(redis_client: Redis) -> AsyncIterator[Any]:
    notifiers: list[Notifier] = []

    async def make(p: Prepared, mock: respx.MockRouter) -> Stand:
        notifier = Notifier(p.database)
        notifiers.append(notifier)
        unused: Any = None
        deps = ApiDeps(
            database=p.database,
            redis=redis_client,
            client=unused,
            login_lock=unused,
            sync_lock=unused,
            state=unused,
            limiter=unused,
            price_read_lock=unused,
            clock=p.clock,
            notifier=notifier,
        )
        async with p.database.tenant(p.shop.tenant_id) as scope:
            await scope.telegram.save(chat_id="42", token=Secret(TOKEN))
            await scope.notification_settings.set(
                NotificationKind.WRITE_UNCONFIRMED, True, NOW - timedelta(days=1)
            )
            await scope.commit()
        await notice_steps.seed_notices(deps)  # посев до записи: сообщения идут о новом
        return Stand(p, deps, mock)

    try:
        yield make
    finally:
        for notifier in notifiers:
            await notifier.aclose()


def _telegram() -> respx.MockRouter:
    mock = respx.mock(assert_all_called=False)
    mock.post(URL).respond(200)
    return mock


async def _sent(p: Prepared, decision: Decision | None = None) -> None:
    result = await p.write(94, decision=decision)
    assert result.outcome.value == "sent"
    await hold_lease(p.rig, p.shop, "w1", at(100_000))


async def _verify(p: Prepared, seconds: int) -> None:
    from kaspisa.worker.confirm import verify_open_writes

    p.clock.now = at(seconds)
    await verify_open_writes(p.sctx)


async def _until_deadline(p: Prepared) -> None:
    """Проверки 30, 60, ..., 300 с: запись не применилась, срок отмечен, итог `unconfirmed`."""
    p.client.verify_results = [not_applied() for _ in range(10)]
    for t in range(30, 301, 30):
        await _verify(p, t)


async def _journal(p: Prepared) -> list[tuple[Any, ...]]:
    return await fetch(
        p.rig,
        "SELECT result, error, notify_pending FROM price_change WHERE shop_id = :i ORDER BY id",
        i=p.shop.shop_id,
    )


async def test_late_applied_write_gives_mark_and_no_unconfirmed(
    rig: Rig, redis_client: Redis, redis_prefix: str, stand_factory: Any
) -> None:
    """Т51: на 300 с итог не подтверждён - сводки молчат; применена поздно - пометка Г, без В3."""
    p = await prepare(rig, redis_client, redis_prefix)
    mock = _telegram()
    with mock:
        stand: Stand = await stand_factory(p, mock)
        await _sent(p, _place_two())
        await _until_deadline(p)
        assert await _journal(p) == [("unconfirmed", "not_confirmed", True)]
        assert await stand.digest(310) == []
        assert await stand.digest(620) == []  # запрет открыт: итог не окончательный
        assert await _journal(p) == [("unconfirmed", "not_confirmed", True)]
        await _verify(p, 700)  # проверка опоздала: запись применена поздно
        assert await _journal(p) == [("applied", "late_applied", True)]
        sent = await stand.digest(925)
    assert len(sent) == 1
    assert NOT_FIRST in sent[0]
    assert "итог записи цены неизвестен" not in sent[0]
    assert (await _journal(p))[0][2] is False


async def test_final_unconfirmed_after_last_check_gives_one_mark(
    rig: Rig, redis_client: Redis, redis_prefix: str, stand_factory: Any
) -> None:
    """Т52: последняя проверка на 600 с цену не подтвердила - В3 один раз."""
    p = await prepare(rig, redis_client, redis_prefix)
    mock = _telegram()
    with mock:
        stand: Stand = await stand_factory(p, mock)
        await _sent(p)
        await _until_deadline(p)
        p.client.verify_results = [not_applied()]
        await _verify(p, 600)
        assert await stand.digest(610) != []
        sent = await stand.digest(920)
    assert len(sent) == 1
    assert UNCONFIRMED in sent[0]
    assert (await _journal(p)) == [("unconfirmed", "not_confirmed", False)]


async def test_write_not_checked_for_900_seconds_gives_one_mark(
    rig: Rig, redis_client: Redis, redis_prefix: str, stand_factory: Any
) -> None:
    """Т52: проверки не было до 900 с (простой обработчика) - `expired_unchecked`, В3 один раз."""
    p = await prepare(rig, redis_client, redis_prefix)
    mock = _telegram()
    with mock:
        stand: Stand = await stand_factory(p, mock)
        await _sent(p)
        await execute(rig, "UPDATE price_write SET next_verify_at=:n", n=at(30))
        assert await stand.digest(600) == []  # запрет ещё открыт
        await _verify(p, 900)
        assert (await _journal(p)) == [("unconfirmed", "expired_unchecked", True)]
        sent = await stand.digest(1210)
        again = await stand.digest(1520)
    assert len(sent) == 1
    assert UNCONFIRMED in sent[0]
    assert again == sent
