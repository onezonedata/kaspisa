"""`Notifier.deliver_text` этапа 30: отправка текста без вида (выбор уже учтён по пометкам)."""

from __future__ import annotations

import httpx
import pytest
import respx
from api_notices_testing import setup, telegram, texts
from api_notify_testing import T, notifier_of, url_of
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
from kaspisa.db import NotificationKind

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]


async def test_deliver_text_sends_even_if_every_kind_is_off(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Выбор видов `deliver_text` не читает: решение уже принято по пометкам сводки."""
    tenant, _ = await setup(deps, raw_engine)
    async with deps.database.tenant(tenant) as scope:
        for kind in NotificationKind:
            await scope.notification_settings.set(kind, False, deps.clock())
        await scope.commit()
    with telegram() as mock:
        assert await notifier_of(deps).deliver_text(tenant, "kaspisa: проверка") == "sent"
        assert texts(mock) == ["kaspisa: проверка"]


async def test_deliver_text_without_settings_is_no_settings(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    tenant, _ = await setup(deps, raw_engine)
    await sql_exec(raw_engine, "DELETE FROM telegram_settings WHERE tenant_id = :t", t=tenant)
    with telegram() as mock:
        assert await notifier_of(deps).deliver_text(tenant, "x") == "no_settings"
        assert texts(mock) == []


@pytest.mark.parametrize(
    ("status", "outcome"), [(500, "retry"), (400, "final"), (401, "final"), (403, "final")]
)
async def test_deliver_text_outcomes_follow_telegram_status(
    deps: ApiDeps, raw_engine: AsyncEngine, status: int, outcome: str
) -> None:
    tenant, _ = await setup(deps, raw_engine)
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).respond(status)
    with mock:
        assert await notifier_of(deps).deliver_text(tenant, "x") == outcome


async def test_deliver_text_network_failure_is_retry(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    tenant, _ = await setup(deps, raw_engine)
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).side_effect = httpx.ConnectError("нет сети")
    with mock:
        assert await notifier_of(deps).deliver_text(tenant, "x") == "retry"
