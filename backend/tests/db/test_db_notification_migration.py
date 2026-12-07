"""Т1, Т2 этапа 28: миграция 0013 -> 0014 на данных и откат (ADR 0044)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from db_testing import (
    alembic_config,
    create_test_database_sync,
    drop_test_database_sync,
    new_test_db_name,
    sqlalchemy_url,
)
from db_worker_seed import insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command

_NEW_KINDS = (
    "shop_settings_changed",
    "shop_credentials_changed",
    "notifications_changed",
    "shop_added",
    "shop_removed",
)


@contextmanager
def _database_at_0013() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0013")
        yield url, config
    finally:
        drop_test_database_sync(name)


def _run(url: str, work: Callable[[AsyncConnection], Awaitable[Any]]) -> Any:
    async def go() -> Any:
        engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        try:
            async with engine.begin() as conn:
                return await work(conn)
        finally:
            await engine.dispose()

    return asyncio.run(go())


async def _seed(conn: AsyncConnection) -> uuid.UUID:
    tenant = await insert_tenant(conn)
    user = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO app_user (id, tenant_id, email, password_hash, is_admin) "
            "VALUES (:u, :t, 'a@example.com', 'h', true)"
        ),
        {"u": user, "t": tenant},
    )
    await conn.execute(
        text(
            "INSERT INTO telegram_settings (tenant_id, token_enc, chat_id) VALUES (:t, 'x', '42')"
        ),
        {"t": tenant},
    )
    for kind in ("login", "user_added"):
        await conn.execute(
            text(
                "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip) "
                "VALUES (:t, :u, 'a@example.com', :k, '1.1.1.1')"
            ),
            {"t": tenant, "u": user, "k": kind},
        )
    return tenant


async def _count(conn: AsyncConnection, table: str) -> int:
    # имя таблицы задаёт тест, не пользователь
    return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def _tables(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {row[0] for row in rows}


async def _event_columns(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = 'owner_event'")
    )
    return {row[0] for row in rows}


async def _insert_kind(conn: AsyncConnection, tenant: uuid.UUID, kind: str) -> None:
    await conn.execute(
        text(
            "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip) "
            "SELECT :t, id, email, :k, '2.2.2.2' FROM app_user WHERE tenant_id = :t"
        ),
        {"t": tenant, "k": kind},
    )


def test_upgrade_keeps_old_data_and_creates_empty_selection() -> None:
    """Т1: выбор пуст, прежние события целы, у них changes IS NULL."""
    with _database_at_0013() as (url, config):
        tenant = _run(url, _seed)
        command.upgrade(config, "0014")

        async def state(conn: AsyncConnection) -> Any:
            selected = list(await conn.execute(text("SELECT kind FROM notification_setting")))
            rows = await conn.execute(
                text("SELECT kind, changes IS NULL FROM owner_event ORDER BY id")
            )
            events = list(rows)
            telegram = await _count(conn, "telegram_settings")
            for kind in _NEW_KINDS:
                await _insert_kind(conn, tenant, kind)
            return selected, events, telegram

        selected, events, telegram = _run(url, state)
        assert selected == []
        assert events == [("login", True), ("user_added", True)]
        assert telegram == 1


def test_downgrade_drops_new_kinds_column_and_table(capfd: pytest.CaptureFixture[str]) -> None:
    """Т2: откат удаляет события пяти видов, столбец и таблицу; прежний CHECK возвращён."""
    with _database_at_0013() as (url, config):
        tenant = _run(url, _seed)
        command.upgrade(config, "0014")

        async def add_new(conn: AsyncConnection) -> None:
            for kind in _NEW_KINDS:
                await _insert_kind(conn, tenant, kind)

        _run(url, add_new)
        capfd.readouterr()
        command.downgrade(config, "0013")
        err = capfd.readouterr().err
        assert "будет удалено строк owner_event: 5" in err
        assert "a@example.com" not in err
        assert "2.2.2.2" not in err

        async def state(conn: AsyncConnection) -> Any:
            rows = await conn.execute(text("SELECT kind FROM owner_event ORDER BY id"))
            kinds = [row[0] for row in rows]
            return kinds, await _tables(conn), await _event_columns(conn)

        kinds, tables, columns = _run(url, state)
        assert kinds == ["login", "user_added"]
        assert "notification_setting" not in tables
        assert "changes" not in columns

        async def reject_new(conn: AsyncConnection) -> None:
            await _insert_kind(conn, tenant, "login")
            for kind in ("notifications_changed", "shop_added"):
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await _insert_kind(conn, tenant, kind)

        _run(url, reject_new)
        command.upgrade(config, "0014")
