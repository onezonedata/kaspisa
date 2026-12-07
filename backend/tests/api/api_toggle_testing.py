"""Помощники тестов переключателей уведомлений (этап 28): выбор через репозиторий, моменты."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from alembic.config import Config
from api_notify_testing import clock_of
from api_testing import ALEMBIC_INI, _admin, _url, seed_product
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from kaspisa.api import ApiDeps
from kaspisa.db import NotificationKind, TenantId
from kaspisa.worker.confirm import untrack_stock_reset


def at(deps: ApiDeps, seconds: float) -> datetime:
    """Момент «10:00:00 + seconds» этого теста: два часа назад по часам API, без долей секунды.

    Остановки и сбросы старше 24 часов уведомление не присылает, поэтому моменты привязаны
    к часам API, а не к календарной дате.
    """
    zero = clock_of(deps).now.replace(microsecond=0) - timedelta(hours=2)
    return zero + timedelta(seconds=seconds)


async def choose(
    deps: ApiDeps, tenant: TenantId, kind: NotificationKind, enabled: bool, when: datetime
) -> None:
    """Выбор уведомления, как его оставил бы API в момент `when`."""
    async with deps.database.tenant(tenant) as scope:
        await scope.notification_settings.set(kind, enabled, when)
        await scope.commit()


async def stock_reset_product(
    deps: ApiDeps,
    raw: AsyncEngine,
    tenant: TenantId,
    shop: uuid.UUID,
    when: datetime,
    *,
    title: str = "Чехол",
) -> int:
    """Товар, выключенный обработчиком из-за сброса остатка в момент `when`."""
    pid = await seed_product(raw, tenant, shop, title=title, tracked=True)
    async with deps.database.tenant(tenant) as scope:
        assert await untrack_stock_reset(scope, pid, ("PP1",), when)
        await scope.commit()
    return pid


@asynccontextmanager
async def database_at(revision: str) -> AsyncIterator[tuple[str, Config]]:
    """Отдельная база, доведённая миграциями до `revision`; в конце удаляется."""
    name = f"kaspisa_test_{uuid.uuid4().hex[:8]}"
    await _admin(f'CREATE DATABASE "{name}"')
    try:
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("sqlalchemy.url", _url(name))
        await asyncio.to_thread(command.upgrade, config, revision)
        yield _url(name), config
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
