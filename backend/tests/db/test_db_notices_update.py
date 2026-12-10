"""Т82 этапа 30: обновление с `0015` и первый проход цикла уведомлений не дают сообщений.

Сквозной сценарий по образцу `test_db_notification_migration.py`: база на ревизии `0015` с
товарами и магазином во всех состояниях, затем `alembic upgrade head` и 12 минут проходов
цикла по 30 с. Обработчик не запускается: проверяемый порядок - «миграция, API раньше
обработчика» (ADR 0049).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import respx
from db_testing import (
    alembic_config,
    create_test_database_sync,
    drop_test_database_sync,
    new_test_db_name,
    sqlalchemy_url,
)
from db_worker_seed import insert_shop, insert_tenant
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command
from kaspisa.api import ApiDeps
from kaspisa.api.notice_steps import notice_pass
from kaspisa.api.notices import Warmup
from kaspisa.api.telegram import Notifier
from kaspisa.db import NotificationKind, TenantId, create_database
from kaspisa.security import KeyRing, Secret, SecretCipher

START = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)  # вне 16:00 UTC: Г12 не наступает
TOKEN = "123456789:" + "A" * 35
NEW_KINDS = list(NotificationKind)[9:]


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@contextmanager
def _database_at_0015() -> Iterator[tuple[str, Any]]:
    name = new_test_db_name() + "_m"
    create_test_database_sync(name)
    try:
        url = sqlalchemy_url(name)
        config = alembic_config(url)
        command.upgrade(config, "0015")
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


async def _product(
    conn: AsyncConnection, tenant: uuid.UUID, shop: uuid.UUID, **columns: Any
) -> int:
    """Отслеживаемый товар с границами 9000-14000; `columns` - столбцы наблюдения."""
    values: dict[str, Any] = {"min_price": 9000, "max_price": 14000, "current_price": 10000}
    values.update(columns)
    values.setdefault("title", "Товар")
    names = ["tenant_id", "shop_id", "sku", "master_sku", "step", "tracked", *values]
    fixed = [":tenant_id", ":shop_id", ":sku", "'m'", "1", "true"]
    marks = [*fixed, *(f":{n}" for n in values)]
    row = await conn.execute(
        text(f"INSERT INTO product ({', '.join(names)}) VALUES ({', '.join(marks)}) RETURNING id"),
        {"tenant_id": tenant, "shop_id": shop, "sku": f"sku-{uuid.uuid4().hex[:8]}", **values},
    )
    return int(row.scalar_one())


async def _seed(conn: AsyncConnection) -> tuple[uuid.UUID, uuid.UUID, list[int]]:
    tenant = await insert_tenant(conn)
    shop = await insert_shop(
        conn,
        tenant,
        state="reauth_required",  # Б2
        catalog_synced_at=START - timedelta(days=3),  # Б4
        catalog_retry_at=START + timedelta(hours=1),
    )
    await conn.execute(
        text("UPDATE shop SET connection_changed_at = :c WHERE id = :i"),
        {"c": START - timedelta(minutes=20), "i": shop},
    )
    hour_ago = START - timedelta(hours=1)
    products = [
        await _product(conn, tenant, shop, refusal_reason="permanent:preorder"),  # В2
        await _product(conn, tenant, shop, skip_reason="listing_missing", skipped_at=START),  # В4
        await _product(conn, tenant, shop, skip_reason="kaspi_error", skipped_at=hour_ago),  # В5
        await _product(conn, tenant, shop, decision_reason="own_offer_missing"),  # Г8
        await _product(conn, tenant, shop, decision_reason="out_of_bounds", current_price=8500),
        await _product(conn, tenant, shop, decision_reason="bounds_missing"),  # Г10
        await _product(conn, tenant, shop, decision_reason="competitors_unseen"),  # Г11
        await _product(conn, tenant, shop, decision_reason="undercut_first", decision_place=2),
    ]
    reasons = [
        "no_competitors_raised_to_max",
        "all_below_min_recommended",
        "min_reached_recommended",
        "dropped_to_min",
        "undercut_first",
    ]
    for reason in reasons:
        await conn.execute(
            text(
                "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
                "new_price, reason, result, capped_at_max, target_price) VALUES "
                "(:t, :s, :p, :c, 10000, 9000, :r, 'applied', true, 9000)"
            ),
            {
                "t": tenant,
                "s": shop,
                "p": products[-1],
                "c": START - timedelta(hours=2),
                "r": reason,
            },
        )
    await conn.execute(
        text(
            "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
            "new_price, reason, result) VALUES (:t, :s, :p, :c, 10000, 9000, 'undercut_first', "
            "'unconfirmed')"
        ),
        {"t": tenant, "s": shop, "p": products[0], "c": START - timedelta(hours=2)},
    )
    return tenant, shop, products


async def _scenario(url: str, tenant: uuid.UUID, shop: uuid.UUID) -> int:
    """Все 19 видов включены; 12 минут проходов цикла; число запросов в Telegram.

    Возвращает число запросов за эти 12 минут (до нового товара-контроля)."""
    cipher = SecretCipher(KeyRing(1, {1: os.urandom(32)}))
    database = create_database(url, cipher=cipher)
    notifier = Notifier(database)
    clock = _Clock(START)
    unused: Any = None
    deps = ApiDeps(
        database=database,
        redis=unused,
        client=unused,
        login_lock=unused,
        sync_lock=unused,
        state=unused,
        limiter=unused,
        price_read_lock=unused,
        clock=clock,
        notifier=notifier,
    )
    try:
        async with database.tenant(TenantId(tenant)) as scope:
            await scope.telegram.save(chat_id="42", token=Secret(TOKEN))
            for kind in NEW_KINDS:
                await scope.notification_settings.set(kind, True, START - timedelta(days=30))
            await scope.commit()
        warmup = Warmup()
        mock = respx.mock(assert_all_called=False)
        mock.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage").respond(200)
        with mock:
            for _ in range(24):
                await notice_pass(deps, warmup)
                clock.now += timedelta(seconds=30)
            quiet = len([c for c in mock.calls if c.request.url.host == "api.telegram.org"])
            # положительный контроль: после посева новый вход в состояние даёт ровно одно сообщение
            engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
            try:
                async with engine.begin() as conn:
                    await _product(
                        conn,
                        tenant,
                        shop,
                        title="Новый товар",
                        skip_reason="listing_missing",
                        skipped_at=clock.now,
                        skip_since=clock.now,
                    )
            finally:
                await engine.dispose()
            for _ in range(24):  # 12 минут: окно сводки в 5 минут пройдено дважды
                await notice_pass(deps, warmup)
                clock.now += timedelta(seconds=30)
            sent = [c for c in mock.calls if c.request.url.host == "api.telegram.org"]
            assert len(sent) - quiet == 1
            assert "Новый товар" in sent[-1].request.content.decode()
            return quiet
    finally:
        await notifier.aclose()
        await database.dispose()


def test_update_from_0015_and_first_cycle_pass_send_nothing() -> None:
    """Т82: после `0015 -> head` и 12 минут цикла - ноль запросов, состояния сообщены."""
    with _database_at_0015() as (url, config):
        tenant, shop, products = _run(url, _seed)
        command.upgrade(config, "head")
        calls = asyncio.run(_scenario(url, tenant, shop))
        assert calls == 0

        async def state(conn: AsyncConnection) -> Any:
            created = (
                await conn.execute(
                    text("SELECT count(*) FROM notification_state WHERE tenant_id = :t"),
                    {"t": tenant},
                )
            ).scalar_one()
            notices = list(
                await conn.execute(
                    text(
                        "SELECT product_id, kind, handled FROM product_notice WHERE tenant_id = :t"
                    ),
                    {"t": tenant},
                )
            )
            keys = (
                await conn.execute(
                    text(
                        "SELECT reauth_notified_at IS NOT NULL, catalog_notified_at IS NOT NULL "
                        "FROM shop WHERE id = :i"
                    ),
                    {"i": shop},
                )
            ).one()
            return created, notices, tuple(keys)

        created, notices, keys = _run(url, state)
        assert created == 1
        assert keys == (True, True)
        assert {row.product_id for row in notices} >= set(products[:7])  # все состояния отмечены
        assert notices
        assert all(row.handled for row in notices)
        assert (products[7], "not_first_place") in {(r.product_id, r.kind) for r in notices}
