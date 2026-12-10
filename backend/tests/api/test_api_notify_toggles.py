"""Т7-Т15, Т51-Т57 этапа 28: переключатели уведомлений при отправке (ADR 0044)."""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx
from api_notify_testing import (
    GITHUB,
    T2,
    Sent,
    T,
    clock_of,
    halt,
    notifier_of,
    owner,
    sent_messages,
    shop_of,
    url_of,
)
from api_testing import (
    SERVICE_PASSWORD,
    api_cipher,
    api_database_url,
    deps,
    make_api,
    raw_engine,
    read_shop,
    redis_client,
    redis_prefix,
    seed_product,
    signed_in,
    signed_in_member,
    sql_exec,
    sql_scalar,
    tenant_of,
)
from api_toggle_testing import at, choose, database_at, stock_reset_product
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from alembic import command
from kaspisa.api import ApiDeps
from kaspisa.api import telegram as tg
from kaspisa.api.notifications import notify_halts, notify_new_version, notify_stock_resets
from kaspisa.api.passwords import hash_password
from kaspisa.api.telegram import (
    Notifier,
    text_halted,
    text_new_device,
    text_new_version,
    text_settings_changed,
    text_settings_deleted,
    text_stock_reset,
    text_test,
)
from kaspisa.api.version import ReleaseCheck
from kaspisa.db import (
    NOTIFICATIONS_OFF_BY_DEFAULT,
    NotificationKind,
    TenantId,
    create_database,
)
from kaspisa.security import Secret

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

LOGIN = "/api/auth/login"
CRED = {"email": "a@example.com", "password": SERVICE_PASSWORD}
K = NotificationKind


# --- А1-А5: действие и его событие журнала ---

Action = Callable[[ApiDeps, AsyncEngine, httpx.AsyncClient, TenantId, uuid.UUID], Awaitable[None]]


async def _do_login(
    deps: ApiDeps, raw: AsyncEngine, client: httpx.AsyncClient, tenant: TenantId, shop: uuid.UUID
) -> None:
    fresh = make_api(deps, ip="10.1.2.3")  # без cookie устройства: устройство новое
    response = await fresh.post(LOGIN, json=CRED, headers={"User-Agent": "Test-UA"})
    assert response.status_code == 200


async def _do_lower_min(
    deps: ApiDeps, raw: AsyncEngine, client: httpx.AsyncClient, tenant: TenantId, shop: uuid.UUID
) -> None:
    pid = await seed_product(raw, tenant, shop, min_price=15000, max_price=30000)
    await sql_exec(raw, "UPDATE product SET min_price_anchor = 15000 WHERE id = :i", i=pid)
    response = await client.patch(f"/api/shops/{shop}/products/{pid}", json={"min_price": 11000})
    assert response.status_code == 200


async def _do_live(
    deps: ApiDeps, raw: AsyncEngine, client: httpx.AsyncClient, tenant: TenantId, shop: uuid.UUID
) -> None:
    response = await client.patch(f"/api/shops/{shop}/settings", json={"bot_mode": "live"})
    assert response.status_code == 200


async def _do_add_user(
    deps: ApiDeps, raw: AsyncEngine, client: httpx.AsyncClient, tenant: TenantId, shop: uuid.UUID
) -> None:
    response = await client.post("/api/users", json={"email": "new@example.com"})
    assert response.status_code == 201


async def _do_remove_user(
    deps: ApiDeps, raw: AsyncEngine, client: httpx.AsyncClient, tenant: TenantId, shop: uuid.UUID
) -> None:
    _, member = await signed_in_member(deps, "a@example.com")
    response = await client.delete(f"/api/users/{member}")
    assert response.status_code == 204


ACTIONS: dict[NotificationKind, tuple[Action, str]] = {
    K.NEW_DEVICE: (_do_login, "login"),
    K.MIN_PRICE_LOWERED: (_do_lower_min, "bounds_changed"),
    K.BOT_LIVE: (_do_live, "bot_mode_changed"),
    K.USER_ADDED: (_do_add_user, "user_added"),
    K.USER_REMOVED: (_do_remove_user, "user_removed"),
}


async def _count_events(raw: AsyncEngine, kind: str) -> int:
    found = await sql_scalar(raw, "SELECT count(*) FROM owner_event WHERE kind = :k", k=kind)
    assert isinstance(found, int)
    return found


@pytest.mark.parametrize("kind", list(ACTIONS), ids=[k.value for k in ACTIONS])
@pytest.mark.parametrize("enabled", [True, False], ids=["on", "off"])
async def test_group_a_notification_follows_choice(
    deps: ApiDeps, raw_engine: AsyncEngine, kind: NotificationKind, enabled: bool
) -> None:
    """Т7: включено - одно сообщение; выключено - действие и событие журнала есть, запроса нет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    shop = await shop_of(deps, raw_engine, tenant, bot_mode="off", city_id="710000000")
    if not enabled:
        await choose(deps, tenant, kind, False, at(deps, 0))
    action, event_kind = ACTIONS[kind]
    before = await _count_events(raw_engine, event_kind)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        await action(deps, raw_engine, client, tenant, shop)
        await notifier_of(deps).drain()
        assert route.call_count == (1 if enabled else 0)
    assert await _count_events(raw_engine, event_kind) == before + 1


ADD_BODY = {"login": "added-login-3c9b@shop.kz", "password": "ADDED-PASS-3c9b"}
NOT_YOU = "Если это были не вы, нажмите «Выйти на всех устройствах» и смените пароль."


@pytest.mark.parametrize("removal", [False, True], ids=["added", "removed"])
@pytest.mark.parametrize("enabled", [True, False], ids=["on", "off"])
async def test_shop_added_removed_follows_choice(
    deps: ApiDeps, raw_engine: AsyncEngine, removal: bool, enabled: bool
) -> None:
    """Т77 (А7): включено - одно сообщение; выключено - запрос и событие есть, Telegram нет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    shop = await shop_of(deps, raw_engine, tenant) if removal else None
    if not enabled:
        await choose(deps, tenant, K.SHOP_ADDED_REMOVED, False, at(deps, 0))
    event_kind = "shop_removed" if removal else "shop_added"
    before = await _count_events(raw_engine, event_kind)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        if removal:
            response = await client.delete(f"/api/shops/{shop}")
            assert response.status_code == 204
            expected = tg.text_shop_removed("30001")
        else:
            response = await client.post("/api/shops", json=ADD_BODY)
            assert response.status_code == 201
            expected = tg.text_shop_added()
        await notifier_of(deps).drain()
        assert sent_messages(mock) == ([Sent(T, "42", expected)] if enabled else [])
    assert await _count_events(raw_engine, event_kind) == before + 1


def test_shop_texts_are_exact() -> None:
    """Т78: тексты сообщений о магазине посимвольно."""
    assert tg.text_shop_added() == f"kaspisa: в учётную запись добавлен магазин. {NOT_YOU}"
    assert tg.text_shop_removed("30001") == (
        f"kaspisa: магазин 30001 удалён из учётной записи. {NOT_YOU}"
    )
    assert tg.text_shop_removed(None) == (
        f"kaspisa: магазин без номера удалён из учётной записи. {NOT_YOU}"
    )


async def test_shop_added_follows_own_tenant_choice(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т84: выбор и чат другого арендатора не читаются и не меняются."""
    client_a, tenant_a = await owner(deps, raw_engine)
    client_b, tenant_b = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    await choose(deps, tenant_b, K.SHOP_ADDED_REMOVED, False, at(deps, 0))
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        assert (await client_a.post("/api/shops", json=ADD_BODY)).status_code == 201
        assert (await client_b.post("/api/shops", json=ADD_BODY)).status_code == 201
        await notifier_of(deps).drain()
        assert sent_messages(mock) == [Sent(T, "42", tg.text_shop_added())]
    rows = await sql_scalar(
        raw_engine,
        "SELECT count(*) FROM notification_setting WHERE tenant_id = :t",
        t=tenant_a,
    )
    assert rows == 0
    other = await sql_scalar(
        raw_engine,
        "SELECT enabled FROM notification_setting WHERE tenant_id = :t AND kind = :k",
        t=tenant_b,
        k="shop_added_removed",
    )
    assert other is False


async def test_shop_added_is_on_for_existing_installation_without_secrets(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т85: у существующей установки без строки вид включён; в запросе в Telegram нет доступов."""
    client, tenant = await owner(deps, raw_engine)
    for kind in K:
        if kind is not K.SHOP_ADDED_REMOVED:
            await choose(deps, tenant, kind, False, at(deps, 0))
    got = (await client.get("/api/notifications/settings")).json()["settings"]
    assert got.pop("shop_added_removed") is True
    assert set(got.values()) == {False}
    assert len(got) == len(K) - 1
    body = {"login": "secret-login-77@shop.kz", "password": "SECRET-PASS-77"}
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        assert (await client.post("/api/shops", json=body)).status_code == 201
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
        assert [m.text for m in messages] == [tg.text_shop_added()]
        raw_requests = b"".join(call.request.content for call in mock.calls)
    assert b"secret-login-77" not in raw_requests
    assert b"SECRET-PASS-77" not in raw_requests


def test_disabled_list_texts() -> None:
    """Т92: текст списка выключенных посимвольно; для девяти видов - все названия, короче 4096."""
    assert tg.text_disabled_list([K.NEW_DEVICE, K.BOT_HALTED]) == (
        "kaspisa: настройки Telegram сохранены. Сейчас выключены уведомления: "
        "«Вход с нового устройства», «Бот остановлен». "
        f"Включить их можно на странице «Уведомления». {NOT_YOU}"
    )
    nine = list(K)[:9]  # виды этапа 28
    full = tg.text_disabled_list(nine)
    names = ", ".join(f"«{tg._KIND_TITLES[kind]}»" for kind in nine)
    assert names in full
    assert "«Добавлен или удалён магазин»" in full
    assert len(full) < 4096


# --- Б1 ---


async def test_halt_follows_choice_per_tenant(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т8: у арендатора А выключено, у Б включено: сообщение только Б, у А отметка стоит."""
    _, tenant_a = await owner(deps, raw_engine)
    _, tenant_b = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    shop_a = await shop_of(deps, raw_engine, tenant_a, "30001")
    shop_b = await shop_of(deps, raw_engine, tenant_b, "30002")
    await choose(deps, tenant_a, K.BOT_HALTED, False, at(deps, 0))
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        await halt(deps, tenant_a, shop_a, "login_errors", at(deps, 5))
        await halt(deps, tenant_b, shop_b, "login_errors", at(deps, 5))
        await notify_halts(deps)
        assert sent_messages(mock) == [Sent(T2, "99", text_halted("30002", "login_errors"))]
    row = await read_shop(raw_engine, shop_a)
    assert row["halt_notified_at"] == row["halted_at"] == at(deps, 5)


async def test_halt_enabled_sends(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т8: включено (нет строки) - сообщение ушло."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await halt(deps, tenant, shop, "login_errors", at(deps, 5))
        await notify_halts(deps)
        assert sent_messages(mock) == [Sent(T, "42", text_halted("30001", "login_errors"))]


async def test_halt_does_not_accumulate_and_new_halt_is_sent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т9, Т14: выключить - остановка - проход - включить - проход: 0; новая остановка приходит."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 0))
        await halt(deps, tenant, shop, "login_errors", at(deps, 5))
        await notify_halts(deps)
        await choose(deps, tenant, K.BOT_HALTED, True, at(deps, 10))
        await notify_halts(deps)
        assert sent_messages(mock) == []

        async with deps.database.tenant(tenant) as scope:
            await scope.shops.clear_halt(shop)
            await scope.commit()
        await halt(deps, tenant, shop, "write_errors", at(deps, 60))
        await notify_halts(deps)
        assert sent_messages(mock) == [Sent(T, "42", text_halted("30001", "write_errors"))]


async def test_halt_enabled_before_pass_does_not_send_old_halt(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т52: включение раньше прохода: старая остановка не приходит, новая приходит."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 0))
        await halt(deps, tenant, shop, "login_errors", at(deps, 5))
        await choose(deps, tenant, K.BOT_HALTED, True, at(deps, 10))
        await notify_halts(deps)
        assert sent_messages(mock) == []
        row = await read_shop(raw_engine, shop)
        assert row["halt_notified_at"] == row["halted_at"]

        async with deps.database.tenant(tenant) as scope:
            await scope.shops.clear_halt(shop)
            await scope.commit()
        await halt(deps, tenant, shop, "login_errors", at(deps, 300))
        await notify_halts(deps)
        assert len(sent_messages(mock)) == 1


async def test_halt_undelivered_then_disabled_is_marked(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т15: сбой Telegram (retry, отметки нет) -> выключить -> проход ставит отметку -> 0 после."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(500)
        await halt(deps, tenant, shop, "login_errors", at(deps, 5))
        await notify_halts(deps)
        assert route.call_count == 1
        assert (await read_shop(raw_engine, shop))["halt_notified_at"] is None

        await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 100))
        await notify_halts(deps)
        row = await read_shop(raw_engine, shop)
        assert row["halt_notified_at"] == row["halted_at"]

        await choose(deps, tenant, K.BOT_HALTED, True, at(deps, 110))
        route.respond(200)
        await notify_halts(deps)
        assert route.call_count == 1


async def test_halt_undelivered_before_disable_is_dropped_after_enable(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т56: недоставленное до выключения не приходит после включения (Н7)."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(500)
        await halt(deps, tenant, shop, "login_errors", at(deps, -60))
        await notify_halts(deps)
        assert route.call_count == 1
        assert (await read_shop(raw_engine, shop))["halt_notified_at"] is None

        await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 0))
        await choose(deps, tenant, K.BOT_HALTED, True, at(deps, 10))
        route.respond(200)
        await notify_halts(deps)
        assert route.call_count == 1
        row = await read_shop(raw_engine, shop)
        assert row["halt_notified_at"] == row["halted_at"]


# --- В1 ---


async def test_stock_reset_follows_choice_per_tenant(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т10: три сброса у А (выключено) и один у Б (включено): сообщение только Б."""
    _, tenant_a = await owner(deps, raw_engine)
    _, tenant_b = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    shop_a = await shop_of(deps, raw_engine, tenant_a, "30001")
    shop_b = await shop_of(deps, raw_engine, tenant_b, "30002")
    await choose(deps, tenant_a, K.STOCK_RESET, False, at(deps, 0))
    products = [
        await stock_reset_product(deps, raw_engine, tenant_a, shop_a, at(deps, 5 + i))
        for i in range(3)
    ]
    await stock_reset_product(deps, raw_engine, tenant_b, shop_b, at(deps, 5), title="Б")
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        for _ in range(3):
            await notify_stock_resets(deps)
        assert sent_messages(mock) == [Sent(T2, "99", text_stock_reset("Б", ("PP1",)))]
        for pid in products:
            left = await sql_scalar(
                raw_engine, "SELECT stock_reset_at FROM product WHERE id = :i", i=pid
            )
            assert left is None
        await choose(deps, tenant_a, K.STOCK_RESET, True, at(deps, 100))
        await notify_stock_resets(deps)
        assert len(sent_messages(mock)) == 1


async def test_stock_reset_enabled_sends(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т10: включено - сообщение на товар."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    await stock_reset_product(deps, raw_engine, tenant, shop, at(deps, 5))
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await notify_stock_resets(deps)
        assert sent_messages(mock) == [Sent(T, "42", text_stock_reset("Чехол", ("PP1",)))]


async def test_stock_reset_enabled_before_pass_keeps_new_reset(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т53: старые сбросы гасятся без сообщений, сброс после включения приходит."""
    _, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    await choose(deps, tenant, K.STOCK_RESET, False, at(deps, 0))
    await stock_reset_product(deps, raw_engine, tenant, shop, at(deps, 5), title="X")
    await stock_reset_product(deps, raw_engine, tenant, shop, at(deps, 6), title="Y")
    await choose(deps, tenant, K.STOCK_RESET, True, at(deps, 10))
    await stock_reset_product(deps, raw_engine, tenant, shop, at(deps, 20), title="Z")
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await notify_stock_resets(deps)
        await notify_stock_resets(deps)
        assert sent_messages(mock) == []
        await notify_stock_resets(deps)
        assert sent_messages(mock) == [Sent(T, "42", text_stock_reset("Z", ("PP1",)))]


# --- Б5 ---


def _checked(deps: ApiDeps) -> tuple[ApiDeps, list[float]]:
    now = [0.0]
    check = ReleaseCheck("o/r", "1.1.0", clock=lambda: now[0])
    return dataclasses.replace(deps, release_check=check), now


def _release(deps: ApiDeps, tag: str, seconds: float | None) -> dict[str, Any]:
    body: dict[str, Any] = {"tag_name": tag}
    if seconds is not None:
        body["published_at"] = at(deps, seconds).isoformat().replace("+00:00", "Z")
    return body


async def _notified_version(raw: AsyncEngine, tenant: TenantId) -> str | None:
    found = await sql_scalar(
        raw, "SELECT notified_version FROM telegram_settings WHERE tenant_id = :t", t=tenant
    )
    return found if isinstance(found, str) else None


async def test_new_version_follows_choice(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т11: выключено - запроса нет, версия отмечена; после включения старая не приходит."""
    _, tenant = await owner(deps, raw_engine)
    custom, now = _checked(deps)
    await choose(deps, tenant, K.NEW_VERSION, False, at(deps, 0))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        github = mock.get(GITHUB).respond(json=_release(deps, "v1.2.0", 300))
        await notify_new_version(custom)
        assert route.call_count == 0
        assert await _notified_version(raw_engine, tenant) == "1.2.0"

        await choose(deps, tenant, K.NEW_VERSION, True, at(deps, 600))
        await notify_new_version(custom)
        assert route.call_count == 0

        now[0] += 86_400
        github.respond(json=_release(deps, "v1.3.0", 900))
        await notify_new_version(custom)
        url = "https://github.com/o/r/releases/tag/v1.3.0"
        assert sent_messages(mock) == [Sent(T, "42", text_new_version("1.1.0", "1.3.0", url))]


async def test_new_version_published_while_disabled_is_dropped(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т54: выпуск при выключенном виде, включение раньше прохода: сообщений 0."""
    _, tenant = await owner(deps, raw_engine)
    custom, now = _checked(deps)
    await choose(deps, tenant, K.NEW_VERSION, False, at(deps, 0))
    await choose(deps, tenant, K.NEW_VERSION, True, at(deps, 1800))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        github = mock.get(GITHUB).respond(json=_release(deps, "v1.2.0", 300))
        await notify_new_version(custom)
        assert route.call_count == 0
        assert await _notified_version(raw_engine, tenant) == "1.2.0"

        now[0] += 86_400
        github.respond(json=_release(deps, "v1.3.0", 3600))
        await notify_new_version(custom)
        assert route.call_count == 1


async def test_new_version_without_published_date_is_sent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т55: у выпуска нет даты публикации - версия считается новой (Н14)."""
    _, tenant = await owner(deps, raw_engine)
    custom, _ = _checked(deps)
    await choose(deps, tenant, K.NEW_VERSION, True, at(deps, 1800))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        mock.get(GITHUB).respond(json=_release(deps, "v1.2.0", None))
        await notify_new_version(custom)
        assert route.call_count == 1


# --- А6 ---


async def test_telegram_settings_notices_ignore_choice(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т12, Т67: при всех восьми выключенных А6 и проверочное сообщение уходят, выбор цел."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    for kind in NotificationKind:
        await choose(deps, tenant, kind, False, at(deps, 0))
    shop = await shop_of(deps, raw_engine, tenant)
    halted_at = clock_of(deps).now - timedelta(seconds=60)
    await halt(deps, tenant, shop, "login_errors", halted_at)
    url = "/api/notifications/telegram"

    async def rows() -> list[tuple[Any, ...]]:
        async with raw_engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT kind, enabled, changed_at FROM notification_setting "
                    "WHERE tenant_id = :t ORDER BY kind"
                ),
                {"t": tenant},
            )
            return [tuple(row) for row in result]

    before = await rows()
    assert len(before) == len(NotificationKind)
    assert {(enabled, changed) for _, enabled, changed in before} == {(False, at(deps, 0))}
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        assert (await client.post(f"{url}/test")).status_code == 204
        assert sent_messages(mock) == [Sent(T, "42", text_test())]
        listing = tg.text_disabled_list(list(NotificationKind))
        statuses = [(await client.put(url, json={"chat_id": "43"})).status_code]
        assert await rows() == before
        await notifier_of(deps).drain()
        # порядок двух фоновых сообщений одного шага не задан
        assert set(sent_messages(mock)[1:]) == {
            Sent(T, "42", text_settings_changed()),
            Sent(T, "43", listing),
        }
        assert len(sent_messages(mock)) == 3
        statuses.append((await client.put(url, json={"token": T2, "chat_id": "43"})).status_code)
        assert await rows() == before
        await notifier_of(deps).drain()
        assert set(sent_messages(mock)[3:]) == {
            Sent(T, "43", text_settings_changed()),
            Sent(T2, "43", listing),
        }
        assert len(sent_messages(mock)) == 5
        await notify_halts(deps)
        statuses.append((await client.delete(url)).status_code)
        await notifier_of(deps).drain()
        assert statuses == [200, 200, 204]
        assert await rows() == before
        assert sent_messages(mock)[5:] == [Sent(T2, "43", text_settings_deleted())]
        assert len(sent_messages(mock)) == 6
    kinds = "SELECT count(*) FROM owner_event WHERE kind = 'notifications_changed'"
    assert await sql_scalar(raw_engine, kinds) == 0
    assert (await read_shop(raw_engine, shop))["halt_notified_at"] == halted_at


# --- deliver ---


async def test_deliver_disabled_and_no_settings(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т13: выключенный вид - "disabled" без запроса; нет настроек Telegram - "no_settings"."""
    _, tenant = await owner(deps, raw_engine)
    await signed_in(deps, "b@example.com")
    bare = TenantId(await tenant_of(raw_engine, "b@example.com"))
    await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 0))
    await choose(deps, bare, K.BOT_HALTED, False, at(deps, 0))
    notifier = notifier_of(deps)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        assert await notifier.deliver(tenant, K.BOT_HALTED, "x") == "disabled"
        assert await notifier.deliver(bare, K.BOT_HALTED, "x") == "no_settings"
        assert route.call_count == 0
        assert await notifier.deliver(tenant, K.NEW_VERSION, "x") == "sent"
        assert route.call_count == 1


@pytest.mark.parametrize(
    ("row", "occurred", "expected"),
    [
        ((True, 10), 5, "disabled"),
        ((True, 10), 10, "disabled"),
        ((True, 10), 11, "sent"),
        ((True, 10), None, "sent"),
        (None, 5, "sent"),
        ((False, 10), 11, "disabled"),
    ],
    ids=["before", "equal", "after", "no_time", "no_row", "off_after"],
)
async def test_deliver_time_rule(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    row: tuple[bool, int] | None,
    occurred: int | None,
    expected: str,
) -> None:
    """Т51: правило «выключено / не позже включения не отправляется»."""
    _, tenant = await owner(deps, raw_engine)
    if row is not None:
        await choose(deps, tenant, K.BOT_HALTED, row[0], at(deps, row[1]))
    when = None if occurred is None else at(deps, occurred)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        outcome = await notifier_of(deps).deliver(tenant, K.BOT_HALTED, "x", occurred_at=when)
        assert outcome == expected
        assert route.call_count == (1 if expected == "sent" else 0)


# --- после миграции ---


async def test_notifications_work_right_after_migration(
    deps: ApiDeps, api_cipher: Any, raw_engine: AsyncEngine
) -> None:
    """Т57: база на 0013 со строкой настроек Telegram, затем 0014: А1 и Б1 приходят."""
    async with database_at("0013") as (url, config):
        database = create_database(url, cipher=api_cipher)
        notifier = Notifier(database)
        old = dataclasses.replace(deps, database=database, notifier=notifier)
        engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        try:
            async with database.system() as system:
                created = await system.create_tenant(name="a")
                await system.commit()
            tenant = TenantId(created.id)
            async with database.tenant(tenant) as scope:
                user = await scope.users.add(
                    email="a@example.com", password_hash=hash_password(SERVICE_PASSWORD)
                )
                user.is_admin = True
                await scope.telegram.save(chat_id="42", token=Secret(T))
                await scope.commit()
            # строка магазина - прямым запросом: модель знает столбцы поздних миграций
            shop = uuid.uuid4()
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO shop (id, tenant_id, merchant_uid, login_enc, password_enc, "
                        "session_enc, connection_state, connection_version) "
                        "VALUES (:id, :t, '30001', :b, :b, :b, 'connected', 1)"
                    ),
                    {"id": shop, "t": tenant, "b": b"x"},
                )
            await asyncio.to_thread(command.upgrade, config, "head")

            with respx.mock(assert_all_called=False) as mock:
                mock.post(url_of(T)).respond(200)
                api = make_api(old, ip="10.1.2.3")
                response = await api.post(LOGIN, json=CRED, headers={"User-Agent": "Test-UA"})
                assert response.status_code == 200
                await notifier.drain()
                await halt(old, tenant, shop, "login_errors", clock_of(old).now)
                await notify_halts(old)
                assert sent_messages(mock) == [
                    Sent(T, "42", text_new_device("10.1.2.3", "Test-UA")),
                    Sent(T, "42", text_halted("30001", "login_errors")),
                ]
                # Все восемь включены, и каждый вид реально отправляется.
                shown = await api.get("/api/notifications/settings")
                defaults = {
                    k.value: k not in NOTIFICATIONS_OFF_BY_DEFAULT for k in NotificationKind
                }
                assert shown.json() == {"settings": defaults}
                for kind in NotificationKind:
                    # виды, выключенные по умолчанию, без строки выбора не отправляются
                    expected = "disabled" if kind in NOTIFICATIONS_OFF_BY_DEFAULT else "sent"
                    assert await notifier.deliver(tenant, kind, "x") == expected
                on = len(NotificationKind) - len(NOTIFICATIONS_OFF_BY_DEFAULT)
                assert len(sent_messages(mock)) == 2 + on
        finally:
            await notifier.aclose()
            await database.dispose()
            await engine.dispose()
