"""Т16-Т28, Т30, Т58-Т61, Т65 этапа 28: API выбора уведомлений (ADR 0044)."""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from api_notify_testing import (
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
    confirm_password,
    deps,
    make_api,
    raw_engine,
    redis_client,
    redis_prefix,
    signed_in,
    signed_in_member,
    sql_exec,
    sql_scalar,
    tenant_of,
)
from api_toggle_testing import at, choose
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.deps import SESSION_COOKIE
from kaspisa.api.notifications import notify_halts
from kaspisa.api.telegram import (
    text_disabled_list,
    text_notifications_disabled,
    text_settings_changed,
    text_settings_deleted,
)
from kaspisa.db import NO_SHOP, NOTIFICATIONS_OFF_BY_DEFAULT, NotificationKind, TenantId
from kaspisa.security import KeyRing, Secret, SecretCipher, SecretContext, SecretField

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
PATH = "/api/notifications/settings"
TG = "/api/notifications/telegram"
GROUP_A = [
    K.NEW_DEVICE,
    K.MIN_PRICE_LOWERED,
    K.BOT_LIVE,
    K.USER_ADDED,
    K.USER_REMOVED,
    K.SHOP_ADDED_REMOVED,
]


NINE = list(K)[:9]  # виды этапа 28; остальные добавил этап 30
DEFAULTS = {k.value: k not in NOTIFICATIONS_OFF_BY_DEFAULT for k in K}


def body(**values: bool) -> dict[str, dict[str, bool]]:
    return {"settings": values}


async def stored(raw: AsyncEngine, tenant: TenantId) -> dict[str, tuple[bool, datetime]]:
    async with raw.connect() as conn:
        result = await conn.execute(
            text("SELECT kind, enabled, changed_at FROM notification_setting WHERE tenant_id = :t"),
            {"t": tenant},
        )
        return {row.kind: (row.enabled, row.changed_at) for row in result}


async def journal(raw: AsyncEngine, kind: str = "notifications_changed") -> list[dict[str, Any]]:
    async with raw.connect() as conn:
        result = await conn.execute(
            text("SELECT * FROM owner_event WHERE kind = :k ORDER BY id"), {"k": kind}
        )
        return [dict(row._mapping) for row in result]


def effect_once(
    action: Callable[[], Awaitable[None]],
) -> Callable[[httpx.Request], Awaitable[httpx.Response]]:
    """Подмена Telegram: при первой отправке выполняет `action` (другая сессия), отвечает 200."""
    done: list[bool] = []

    async def effect(request: httpx.Request) -> httpx.Response:
        if not done:
            done.append(True)
            await action()
        return httpx.Response(200)

    return effect


def titles(*kinds: NotificationKind) -> str:
    return text_notifications_disabled(list(kinds))


# --- Т16-Т18 ---


async def test_get_defaults_and_member_access_and_isolation(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т16, Т81: девять видов, все true, А6 нет; доступно обычному; чужого выбора нет."""
    _, tenant = await owner(deps, raw_engine)
    _, other = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    member, _ = await signed_in_member(deps, "a@example.com")
    await choose(deps, other, K.BOT_HALTED, False, clock_of(deps).now)
    response = await member.get(PATH)
    assert response.status_code == 200
    assert response.json() == {"settings": DEFAULTS}
    assert len(response.json()["settings"]) == 28
    assert response.json()["settings"]["shop_added_removed"] is True
    assert "telegram_settings_changed" not in response.text
    await choose(deps, tenant, K.STOCK_RESET, False, clock_of(deps).now)
    assert (await member.get(PATH)).json()["settings"]["stock_reset"] is False
    assert (await member.get(PATH)).json()["settings"]["bot_halted"] is True


async def test_put_requires_admin(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т17: обычный пользователь - 403 `admin_required`, выбор не изменился."""
    _, tenant = await owner(deps, raw_engine)
    member, _ = await signed_in_member(deps, "a@example.com")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await member.put(PATH, json=body(bot_halted=False))
    assert (response.status_code, response.json()["code"]) == (403, "admin_required")
    assert route.call_count == 0
    assert await stored(raw_engine, tenant) == {}


async def test_requires_session(deps: ApiDeps) -> None:
    """Т18: без сессии GET и PUT - 401."""
    anonymous = make_api(deps)
    assert (await anonymous.get(PATH)).status_code == 401
    assert (await anonymous.put(PATH, json=body(bot_halted=False))).status_code == 401


# --- Т19-Т24 ---


async def test_disable_group_b_v_without_password_sends_one_message(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т19: Б1, Б5, В1 выключаются без пароля; в чат ровно одно сообщение с тремя названиями."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(
            PATH, json=body(bot_halted=False, new_version=False, stock_reset=False)
        )
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert response.json()["settings"]["bot_halted"] is False
    assert response.json()["settings"]["new_device"] is True
    assert [(m.token, m.chat_id) for m in messages] == [(T, "42")]
    assert messages[0].text == titles(K.BOT_HALTED, K.NEW_VERSION, K.STOCK_RESET)
    assert set(await stored(raw_engine, tenant)) == {"bot_halted", "new_version", "stock_reset"}
    assert (await client.get(PATH)).json() == response.json()


@pytest.mark.parametrize("kind", GROUP_A, ids=[k.value for k in GROUP_A])
async def test_disable_group_a_needs_password(
    deps: ApiDeps, raw_engine: AsyncEngine, kind: NotificationKind
) -> None:
    """Т20: без окна пароля - 403 `password_required`; ни строк, ни события, ни сообщения."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json={"settings": {kind.value: False}})
        assert (response.status_code, response.json()["code"]) == (403, "password_required")
        assert sent_messages(mock) == []
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []


async def test_wrong_password_does_not_open_the_window(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т20: неверный пароль не подтверждает окно - выключение А1 по-прежнему 403."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        wrong = await client.post("/api/auth/confirm-password", json={"password": "wrong-pass-1"})
        assert (wrong.status_code, wrong.json()["code"]) == (403, "password_invalid")
        response = await client.put(PATH, json=body(new_device=False))
        assert (response.status_code, response.json()["code"]) == (403, "password_required")
        assert route.call_count == 0
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []


async def test_mixed_request_without_password_is_rejected_whole(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т21: А2 и Б1 без пароля - 403, Б1 остался включённым, сообщения нет."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(min_price_lowered=False, bot_halted=False))
        assert response.status_code == 403
        assert sent_messages(mock) == []
    assert await stored(raw_engine, tenant) == {}


async def test_disable_with_password_sends_one_message_naming_all(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т22: А1 и А3 после подтверждения пароля - одно сообщение с обоими названиями."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(new_device=False, bot_live=False))
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert [m.text for m in messages] == [titles(K.NEW_DEVICE, K.BOT_LIVE)]
    assert set(await stored(raw_engine, tenant)) == {"new_device", "bot_live"}


async def test_disable_all_nine_still_sends_message(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т22, Т82: все девять одним запросом - сообщение уходит и называет все девять."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json={"settings": {k.value: False for k in NINE}})
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert [m.text for m in messages] == [titles(*NINE)]
    assert all(not enabled for enabled, _ in (await stored(raw_engine, tenant)).values())
    assert len(await stored(raw_engine, tenant)) == 9
    assert messages[0].text.index("«Добавлен или удалён магазин»") > messages[0].text.index(
        "«Удалён пользователь»"
    )
    assert messages[0].text.index("«Добавлен или удалён магазин»") < messages[0].text.index(
        "«Бот остановлен»"
    )


async def test_enable_needs_no_password_and_sends_nothing(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т23: включение А1 без пароля - 200, сообщения нет."""
    client, tenant = await owner(deps, raw_engine)
    await choose(deps, tenant, K.NEW_DEVICE, False, clock_of(deps).now)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(new_device=True))
        assert response.status_code == 200
        assert route.call_count == 0
    assert response.json()["settings"]["new_device"] is True
    assert (await stored(raw_engine, tenant))["new_device"][0] is True


async def test_false_for_already_disabled_is_not_a_change(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т24: `false` для выключенного А1 без пароля не считается; сообщение называет только Б1."""
    client, tenant = await owner(deps, raw_engine)
    await choose(deps, tenant, K.NEW_DEVICE, False, clock_of(deps).now)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(new_device=False, bot_halted=False))
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert [m.text for m in messages] == [titles(K.BOT_HALTED)]


# --- Т25, Т26 ---


@pytest.mark.parametrize(
    "payload",
    [
        {"settings": {"telegram_settings_changed": False}},
        {"settings": {"unknown_kind": False}},
        {"settings": {"bot_halted": "no"}},
        {"settings": {"bot_halted": 0}},
        {"settings": {}},
        {"settings": {"bot_halted": False}, "extra": 1},
        {},
    ],
)
async def test_invalid_body_is_422(
    deps: ApiDeps, raw_engine: AsyncEngine, payload: dict[str, Any]
) -> None:
    """Т25: А6, неизвестный код, не bool, пустой settings, лишнее поле - 422; ничего не записано."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=payload)
        assert (response.status_code, response.json()["code"]) == (422, "validation_error")
        assert route.call_count == 0
    assert await stored(raw_engine, tenant) == {}


async def test_rejected_a6_body_leaves_telegram_notice_working(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т25: после 422 на коде А6 сообщение о смене настроек Telegram всё равно приходит."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        rejected = await client.put(PATH, json={"settings": {"telegram_settings_changed": False}})
        assert rejected.status_code == 422
        assert sent_messages(mock) == []
        saved = await client.put(TG, json={"chat_id": "43"})
        assert saved.status_code == 200
        await notifier_of(deps).drain()
        assert sent_messages(mock) == [Sent(T, "42", text_settings_changed())]
    assert (await client.get(PATH)).json() == {"settings": DEFAULTS}
    assert await stored(raw_engine, tenant) == {}


async def test_telegram_not_configured(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т26, Т66: без настроек Telegram PUT - 409 (и выключение, и включение), GET - сохранённое."""
    client = await signed_in(deps)
    got = await client.get(PATH)
    assert got.status_code == 200
    assert got.json() == {"settings": DEFAULTS}
    tenant = TenantId(await tenant_of(raw_engine, "a@example.com"))
    when = at(deps, -300)
    await choose(deps, tenant, K.BOT_HALTED, False, when)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        for payload in (body(bot_halted=True), body(new_version=False)):
            response = await client.put(PATH, json=payload)
            assert (response.status_code, response.json()["code"]) == (
                409,
                "telegram_not_configured",
            )
        assert route.call_count == 0
    assert await stored(raw_engine, tenant) == {"bot_halted": (False, when)}
    assert await journal(raw_engine) == []
    expected = dict(DEFAULTS)
    expected["bot_halted"] = False
    assert (await client.get(PATH)).json() == {"settings": expected}


# --- Т27 ---

FAILURES: list[tuple[Any, int, str]] = [
    (500, 502, "telegram_unavailable"),
    (httpx.ReadTimeout("x"), 502, "telegram_unavailable"),
    (401, 409, "telegram_token_invalid"),
    (400, 409, "telegram_chat_invalid"),
]


@pytest.mark.parametrize("kind", [K.NEW_DEVICE, K.BOT_HALTED], ids=["group_a", "group_b"])
@pytest.mark.parametrize(("outcome", "status", "code"), FAILURES)
async def test_telegram_failure_blocks_disabling(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    kind: NotificationKind,
    outcome: Any,
    status: int,
    code: str,
) -> None:
    """Т27: сбой Telegram - ошибка, выбор не изменён, события нет, токена в ответе нет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T))
        if isinstance(outcome, Exception):
            route.mock(side_effect=outcome)
        else:
            route.respond(outcome)
        response = await client.put(PATH, json={"settings": {kind.value: False}})
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert T not in response.text
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []


async def test_unreadable_token_blocks_disabling(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т27: нечитаемый токен - 409 `telegram_token_unreadable`, выбор не изменён."""
    client, tenant = await owner(deps, raw_engine)
    foreign = SecretCipher(KeyRing(9, {9: os.urandom(32)})).encrypt(
        Secret(T), SecretContext(tenant, NO_SHOP, SecretField.TELEGRAM_TOKEN)
    )
    await sql_exec(
        raw_engine,
        "UPDATE telegram_settings SET token_enc = :b WHERE tenant_id = :t",
        b=foreign,
        t=tenant,
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(bot_halted=False))
        assert route.call_count == 0
    assert (response.status_code, response.json()["code"]) == (409, "telegram_token_unreadable")
    assert await stored(raw_engine, tenant) == {}


async def test_enabling_works_when_telegram_is_down(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т27: включение при недоступном Telegram - 200."""
    client, tenant = await owner(deps, raw_engine)
    await choose(deps, tenant, K.BOT_HALTED, False, clock_of(deps).now)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(500)
        response = await client.put(PATH, json=body(bot_halted=True))
    assert response.status_code == 200
    assert (await stored(raw_engine, tenant))["bot_halted"][0] is True


# --- Т28 ---


async def test_journal_event_is_single_and_has_no_secrets(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т28: одно событие на сохранение со всеми видами; без изменений события нет; без секретов."""
    chat = "-100777888999"
    client, tenant = await owner(deps, raw_engine, "a@example.com", ip="10.4.5.6", chat_id=chat)
    await confirm_password(client)
    await choose(deps, tenant, K.USER_ADDED, False, clock_of(deps).now)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        first = await client.put(
            PATH, json=body(new_device=False, bot_halted=False, user_added=True)
        )
        assert first.status_code == 200
        again = await client.put(PATH, json=body(new_device=False, bot_halted=False))
        assert again.status_code == 200
        assert len(sent_messages(mock)) == 1
    events = await journal(raw_engine)
    assert len(events) == 1
    event = events[0]
    assert event["user_email"] == "a@example.com"
    assert event["ip"] == "10.4.5.6"
    assert event["shop_id"] is None
    assert (event["old_value"], event["new_value"]) == (None, None)
    assert {(c["field"], c["old"], c["new"]) for c in event["changes"]} == {
        ("new_device", "on", "off"),
        ("bot_halted", "on", "off"),
        ("user_added", "off", "on"),
    }
    assert len(event["changes"]) == 3
    async with raw_engine.connect() as conn:
        dump = "\n".join(
            (await conn.execute(text("SELECT row_to_json(e)::text FROM owner_event e"))).scalars()
        )
    listing = (await client.get("/api/events")).text
    for secret in (T, chat):
        assert secret not in dump
        assert secret not in listing
    assert SERVICE_PASSWORD not in dump


# --- Т30 ---


async def test_password_window_expires(
    deps: ApiDeps, raw_engine: AsyncEngine, redis_client: Any, redis_prefix: str
) -> None:
    """Т30: окно пароля истекло - выключение А1 снова 403."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    digest = hashlib.sha256(token.encode()).hexdigest()
    await redis_client.delete(f"{redis_prefix}:api:pw_ok:{digest}")
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json=body(new_device=False))
    assert (response.status_code, response.json()["code"]) == (403, "password_required")
    assert await stored(raw_engine, tenant) == {}


# --- Т58, Т59, Т65: гонки ---


async def test_identical_race_changes_nothing_twice(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т58: пока уходит сообщение, другая сессия выключила А1; второй запрос ничего не пишет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other_time = clock_of(deps).now - timedelta(seconds=30)

    async def other_session() -> None:
        await choose(deps, tenant, K.NEW_DEVICE, False, other_time)

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(other_session))
        response = await client.put(PATH, json=body(new_device=False))
    assert response.status_code == 200
    assert response.json()["settings"]["new_device"] is False
    assert (await stored(raw_engine, tenant))["new_device"] == (False, other_time)
    assert await journal(raw_engine) == []


async def test_conflict_when_other_session_enables_during_send(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т59: А1 включили во время отправки о Б1 - 409, ничего не записано."""
    client, tenant = await owner(deps, raw_engine)
    when = clock_of(deps).now - timedelta(seconds=30)
    await choose(deps, tenant, K.NEW_DEVICE, False, when)

    async def other_session() -> None:
        await choose(deps, tenant, K.NEW_DEVICE, True, when + timedelta(seconds=10))

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(other_session))
        response = await client.put(PATH, json=body(new_device=False, bot_halted=False))
        assert len(sent_messages(mock)) == 1
        assert sent_messages(mock)[0].text == titles(K.BOT_HALTED)
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    saved = await stored(raw_engine, tenant)
    assert saved["new_device"][0] is True
    assert "bot_halted" not in saved
    assert await journal(raw_engine) == []


async def test_put_races_with_telegram_delete(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т65: DELETE /telegram во время отправки - PUT получает 409, выключенного Б1 нет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    deleter = make_api(deps)
    deleter.cookies.set(SESSION_COOKIE, client.cookies[SESSION_COOKIE])

    async def delete_telegram() -> None:
        assert (await deleter.delete(TG)).status_code == 204

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(delete_telegram))
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
    assert (response.status_code, response.json()["code"]) == (409, "telegram_not_configured")
    assert "bot_halted" not in await stored(raw_engine, tenant)
    assert await journal(raw_engine) == []


async def test_put_waits_for_owner_lock_and_sees_deleted_telegram(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т65: пока другая транзакция держит блокировку арендатора, PUT ждёт; потом - 409."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        async with deps.database.tenant(tenant) as holder:
            await holder.shops.lock_owner()
            task = asyncio.create_task(client.put(PATH, json=body(bot_halted=False)))
            done, _ = await asyncio.wait({task}, timeout=0.7)
            assert not done
            await holder.telegram.delete()
            await holder.commit()
        response = await asyncio.wait_for(task, 15)
    assert (response.status_code, response.json()["code"]) == (409, "telegram_not_configured")
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []


# --- Т110-Т117: смена цели Telegram между сообщением о выключении и записью (ADR 0047) ---


def flat(messages: list[Sent]) -> list[tuple[str, str, str]]:
    """Запросы в Telegram без учёта порядка."""
    return sorted((m.token, m.chat_id, m.text) for m in messages)


def second_session(deps: ApiDeps, client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Второй клиент с той же cookie сессии."""
    other = make_api(deps)
    other.cookies.set(SESSION_COOKIE, client.cookies[SESSION_COOKIE])
    return other


async def test_target_change_during_send_conflicts_then_retry_notifies_new_chat(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т110: настройки Telegram сменились во время отправки - 409; повтор пишет в новый чат."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)

    async def change_target() -> None:
        saved = await other.put(TG, json={"token": T2, "chat_id": "43"})
        assert saved.status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(change_target))
        mock.post(url_of(T2)).respond(200)
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
        assert await stored(raw_engine, tenant) == {}
        assert await journal(raw_engine) == []
        assert flat(sent_messages(mock)) == sorted(
            [
                (T, "42", titles(K.BOT_HALTED)),
                (T, "42", text_settings_changed()),
            ]
        )
        retry = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        assert retry.status_code == 200
        assert retry.json()["settings"]["bot_halted"] is False
        assert len(sent_messages(mock)) == 3
        assert sent_messages(mock)[-1] == Sent(T2, "43", titles(K.BOT_HALTED))
    assert set(await stored(raw_engine, tenant)) == {"bot_halted"}
    assert len(await journal(raw_engine)) == 1


async def test_chat_change_during_send_conflicts(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т111: сменился только chat id (токена в теле нет) - тоже 409."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)

    async def change_chat() -> None:
        assert (await other.put(TG, json={"chat_id": "43"})).status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(change_chat))
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []
    assert flat(messages) == sorted(
        [(T, "42", titles(K.BOT_HALTED)), (T, "42", text_settings_changed())]
    )
    assert not [m for m in messages if m.chat_id == "43"]


async def test_delete_and_reconfigure_during_send_conflicts(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т112: Telegram отключён и настроен заново на другую цель - 409 `notify_settings_conflict`."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)

    async def delete_and_save() -> None:
        assert (await other.delete(TG)).status_code == 204
        assert (await other.put(TG, json={"token": T2, "chat_id": "43"})).status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(delete_and_save))
        mock.post(url_of(T2)).respond(200)
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []
    assert flat(messages) == sorted(
        [(T, "42", titles(K.BOT_HALTED)), (T, "42", text_settings_deleted())]
    )


async def test_telegram_save_waits_for_owner_lock(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т113: сохранение настроек Telegram ждёт блокировку арендатора и видит записанный выбор."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        async with deps.database.tenant(tenant) as holder:
            await holder.shops.lock_owner()
            task = asyncio.create_task(client.put(TG, json={"token": T2, "chat_id": "43"}))
            done, _ = await asyncio.wait({task}, timeout=0.7)
            assert not done
            await holder.notification_settings.set(K.BOT_HALTED, False, clock_of(deps).now)
            await holder.commit()
        response = await asyncio.wait_for(task, 15)
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert response.status_code == 200
    assert response.json() == {"token_set": True, "chat_id": "43"}
    assert flat(messages) == sorted(
        [(T, "42", text_settings_changed()), (T2, "43", text_disabled_list([K.BOT_HALTED]))]
    )


async def test_same_target_saved_during_send_keeps_write(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т114: прежние значения сохранены заново (новый блок шифра) - цель та же, запись проходит."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)

    async def save_same() -> None:
        assert (await other.put(TG, json={"token": T, "chat_id": "42"})).status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(save_same))
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert response.status_code == 200
    assert response.json()["settings"]["bot_halted"] is False
    assert set(await stored(raw_engine, tenant)) == {"bot_halted"}
    assert len(await journal(raw_engine)) == 1
    assert flat(messages) == sorted(
        [(T, "42", titles(K.BOT_HALTED)), (T, "42", text_settings_changed())]
    )


async def test_enabling_ignores_target_change(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т115: запрос из одних включений цель не сравнивает - проходит при сменённой цели."""
    client, tenant = await owner(deps, raw_engine)
    clock = clock_of(deps)
    await choose(deps, tenant, K.BOT_HALTED, False, clock.now - timedelta(seconds=30))
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        async with deps.database.tenant(tenant) as holder:
            await holder.shops.lock_owner()
            task = asyncio.create_task(client.put(PATH, json=body(bot_halted=True)))
            done, _ = await asyncio.wait({task}, timeout=0.7)
            assert not done
            await holder.telegram.save(chat_id="43", token=Secret(T2))
            await holder.commit()
        response = await asyncio.wait_for(task, 15)
        await notifier_of(deps).drain()
        assert sent_messages(mock) == []
    assert response.status_code == 200
    assert response.json()["settings"]["bot_halted"] is True
    assert (await stored(raw_engine, tenant))["bot_halted"] == (True, clock.now)
    events = await journal(raw_engine)
    assert [e["changes"] for e in events] == [[{"field": "bot_halted", "old": "off", "new": "on"}]]


async def test_mixed_request_conflicts_whole_on_target_change(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т116: смешанный запрос отклоняется целиком; список в новый чат - по прежним строкам."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)
    earlier = clock_of(deps).now - timedelta(seconds=30)
    await choose(deps, tenant, K.NEW_DEVICE, False, earlier)

    async def change_target() -> None:
        assert (await other.put(TG, json={"token": T2, "chat_id": "43"})).status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(change_target))
        mock.post(url_of(T2)).respond(200)
        response = await client.put(PATH, json=body(new_device=True, bot_halted=False))
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    saved = await stored(raw_engine, tenant)
    assert saved == {"new_device": (False, earlier)}
    assert await journal(raw_engine) == []
    assert flat(messages) == sorted(
        [
            (T, "42", titles(K.BOT_HALTED)),
            (T, "42", text_settings_changed()),
            (T2, "43", text_disabled_list([K.NEW_DEVICE])),
        ]
    )


async def test_token_unreadable_during_send_conflicts(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т117: токен перестал читаться между сообщением и записью - 409 `notify_settings_conflict`."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    foreign = SecretCipher(KeyRing(9, {9: os.urandom(32)})).encrypt(
        Secret(T), SecretContext(tenant, NO_SHOP, SecretField.TELEGRAM_TOKEN)
    )

    async def break_token() -> None:
        await sql_exec(
            raw_engine,
            "UPDATE telegram_settings SET token_enc = :b WHERE tenant_id = :t",
            b=foreign,
            t=tenant,
        )

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(break_token))
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []
    assert messages == [Sent(T, "42", titles(K.BOT_HALTED))]
    assert T not in response.text


async def test_token_only_change_during_send_conflicts(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т118: сменился только токен при том же chat id - 409, выбор не записан."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    other = second_session(deps, client)

    async def change_token() -> None:
        assert (await other.put(TG, json={"token": T2, "chat_id": "42"})).status_code == 200

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).mock(side_effect=effect_once(change_token))
        mock.post(url_of(T2)).respond(200)
        response = await client.put(PATH, json=body(bot_halted=False))
        await notifier_of(deps).drain()
    assert (response.status_code, response.json()["code"]) == (409, "notify_settings_conflict")
    assert await stored(raw_engine, tenant) == {}
    assert await journal(raw_engine) == []


async def test_events_of_choice_are_tenant_scoped(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т16, Т38: событие `notifications_changed` видно только своему арендатору."""
    client, tenant = await owner(deps, raw_engine)
    other_client, other = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        assert (await client.put(PATH, json=body(bot_halted=False))).status_code == 200
    mine = [
        e for e in (await client.get("/api/events")).json() if e["kind"] == "notifications_changed"
    ]
    assert [e["changes"] for e in mine] == [[{"field": "bot_halted", "old": "on", "new": "off"}]]
    theirs = (await other_client.get("/api/events")).json()
    assert "notifications_changed" not in {e["kind"] for e in theirs}
    assert (await other_client.get(PATH)).json() == {"settings": DEFAULTS}
    assert await stored(raw_engine, other) == {}
    assert set(await stored(raw_engine, tenant)) == {"bot_halted"}


# --- Т60, Т61 ---


async def test_delete_telegram_keeps_choice(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т60: DELETE не трогает выбор и границу; выключенное остаётся выключенным после настройки."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    _, other = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    clock = clock_of(deps)
    base = clock.now.replace(microsecond=0)
    clock.now = base
    when = base - timedelta(minutes=5)
    await choose(deps, other, K.BOT_HALTED, False, when)
    await choose(deps, tenant, K.NEW_DEVICE, False, when)
    await choose(deps, tenant, K.BOT_HALTED, False, when)
    shop = await shop_of(deps, raw_engine, tenant, "30001")
    shop2 = await shop_of(deps, raw_engine, tenant, "30002")
    shop3 = await shop_of(deps, raw_engine, tenant, "30003")
    await halt(deps, tenant, shop, "login_errors", base - timedelta(seconds=60))
    expected = dict(DEFAULTS)
    expected["new_device"] = False
    expected["bot_halted"] = False

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        assert (await client.delete(TG)).status_code == 204
        await notifier_of(deps).drain()
        assert await stored(raw_engine, tenant) == {
            "new_device": (False, when),
            "bot_halted": (False, when),
        }
        assert await stored(raw_engine, other) == {"bot_halted": (False, when)}
        assert await journal(raw_engine) == []
        assert sent_messages(mock) == [Sent(T, "42", text_settings_deleted())]
        assert (await client.get(PATH)).json() == {"settings": expected}

        clock.advance(60)
        saved = await client.put(TG, json={"token": T, "chat_id": "42"})
        assert saved.status_code == 200
        await notifier_of(deps).drain()
        # Т87: новая настройка - одно сообщение со списком выключенных, «настройки изменены» нет.
        listing = Sent(T, "42", text_disabled_list([K.NEW_DEVICE, K.BOT_HALTED]))
        assert sent_messages(mock) == [Sent(T, "42", text_settings_deleted()), listing]
        assert (await client.get(PATH)).json() == {"settings": expected}
        # А1 выключен: вход с нового устройства проходит без сообщения.
        fresh = make_api(deps, ip="10.1.2.3")
        login = await fresh.post(
            "/api/auth/login",
            json={"email": "a@example.com", "password": SERVICE_PASSWORD},
            headers={"User-Agent": "Test-UA"},
        )
        assert login.status_code == 200
        await notifier_of(deps).drain()
        assert not any("нового устройства" in m.text for m in sent_messages(mock)[2:])
        await notify_halts(deps)
        assert [m for m in sent_messages(mock)[2:] if "остановлен" in m.text] == []

        # Включение через PUT ставит границу: старое не приходит, новое приходит.
        clock.now = base + timedelta(seconds=180)
        assert (await client.put(PATH, json=body(bot_halted=True))).status_code == 200
        assert (await stored(raw_engine, tenant))["bot_halted"] == (True, clock.now)
        clock.now = base + timedelta(seconds=300)
        await halt(deps, tenant, shop2, "login_errors", base + timedelta(seconds=150))
        await notify_halts(deps)
        assert [m for m in sent_messages(mock)[2:] if "остановлен" in m.text] == []
        await halt(deps, tenant, shop3, "login_errors", base + timedelta(seconds=240))
        await notify_halts(deps)
        stopped = [m for m in sent_messages(mock)[2:] if "остановлен" in m.text]
        assert len(stopped) == 1
        assert "30003" in stopped[0].text


async def test_delete_telegram_without_disabled_kinds_writes_no_event(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т60: DELETE без выключенных видов события не пишет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        assert (await client.delete(TG)).status_code == 204
        await notifier_of(deps).drain()
    assert await journal(raw_engine) == []
    assert await stored(raw_engine, tenant) == {}


async def test_changed_at_changes_only_on_transition(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т61: `changed_at` меняется только при переходе значения."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant)
    clock = clock_of(deps)
    base = clock.now.replace(microsecond=0)
    clock.now = base
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        assert (await client.put(PATH, json=body(bot_halted=False))).status_code == 200
        assert (await stored(raw_engine, tenant))["bot_halted"] == (False, base)
        clock.advance(60)
        assert (await client.put(PATH, json=body(bot_halted=False))).status_code == 200
        assert (await stored(raw_engine, tenant))["bot_halted"] == (False, base)
        clock.advance(60)
        enabled_at = base + timedelta(seconds=120)
        assert (await client.put(PATH, json=body(bot_halted=True))).status_code == 200
        assert (await stored(raw_engine, tenant))["bot_halted"] == (True, enabled_at)
        clock.advance(60)
        assert (await client.put(PATH, json=body(bot_halted=True))).status_code == 200
        assert (await stored(raw_engine, tenant))["bot_halted"] == (True, enabled_at)
        before = len(sent_messages(mock))
        await halt(deps, tenant, shop, "login_errors", base + timedelta(seconds=150))
        await notify_halts(deps)
        assert len(sent_messages(mock)) == before + 1
    assert len(await journal(raw_engine)) == 2


async def test_owner_isolation_of_stored_choice(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т16, Т60: PUT арендатора А не создаёт строк у Б."""
    client, tenant = await owner(deps, raw_engine)
    _, other = await owner(deps, raw_engine, "b@example.com", token=T2, chat_id="99")
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        await client.put(PATH, json=body(bot_halted=False))
    assert await stored(raw_engine, other) == {}
    assert set(await stored(raw_engine, tenant)) == {"bot_halted"}
    count = await sql_scalar(raw_engine, "SELECT count(*) FROM notification_setting")
    assert count == 1


# --- Т88-Т91: список выключенных при сохранении настроек Telegram (ADR 0046) ---


async def test_no_list_without_disabled_kinds(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т88: выключенных нет (строки нет или `enabled = true`) - списка нет."""
    client = await signed_in(deps)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        first = await client.put(TG, json={"token": T, "chat_id": "42"})
        await notifier_of(deps).drain()
        assert first.status_code == 200
        assert sent_messages(mock) == []
    tenant = TenantId(await tenant_of(raw_engine, "a@example.com"))
    await confirm_password(client)
    await choose(deps, tenant, K.BOT_HALTED, True, at(deps, 0))
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        second = await client.put(TG, json={"chat_id": "43"})
        await notifier_of(deps).drain()
        assert second.status_code == 200
        assert sent_messages(mock) == [Sent(T, "42", text_settings_changed())]


@pytest.mark.parametrize(
    "outcome", [500, 401, 400, httpx.ReadTimeout("x")], ids=["500", "401", "400", "timeout"]
)
async def test_list_failure_keeps_settings(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
    outcome: Any,
) -> None:
    """Т89: сбой Telegram - ответ 200, настройки сохранены, выбор и журнал целы, повтора нет."""
    client = await signed_in(deps)
    tenant = TenantId(await tenant_of(raw_engine, "a@example.com"))
    when = at(deps, 0)
    await choose(deps, tenant, K.BOT_HALTED, False, when)
    caplog.set_level("DEBUG")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T))
        if isinstance(outcome, Exception):
            route.mock(side_effect=outcome)
        else:
            route.respond(outcome)
        response = await client.put(TG, json={"token": T, "chat_id": "42"})
        await notifier_of(deps).drain()
        assert route.call_count == 1
    assert response.status_code == 200
    assert (await client.get(TG)).json() == {"token_set": True, "chat_id": "42"}
    assert await stored(raw_engine, tenant) == {"bot_halted": (False, when)}
    assert await journal(raw_engine) == []
    assert T not in caplog.text
    assert T not in response.text


async def test_unreadable_new_target_sends_nothing(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т89: сохранённый токен не читается, меняется один chat id - 200, запросов нет."""
    client, tenant = await owner(deps, raw_engine, confirmed=True)
    when = at(deps, 0)
    await choose(deps, tenant, K.BOT_HALTED, False, when)
    foreign = SecretCipher(KeyRing(9, {9: os.urandom(32)})).encrypt(
        Secret(T), SecretContext(tenant, NO_SHOP, SecretField.TELEGRAM_TOKEN)
    )
    await sql_exec(
        raw_engine,
        "UPDATE telegram_settings SET token_enc = :b WHERE tenant_id = :t",
        b=foreign,
        t=tenant,
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(TG, json={"chat_id": "43"})
        await notifier_of(deps).drain()
        assert route.call_count == 0
    assert response.status_code == 200
    assert (await client.get(TG)).json() == {"token_set": True, "chat_id": "43"}
    assert await stored(raw_engine, tenant) == {"bot_halted": (False, when)}
    assert await journal(raw_engine) == []


async def test_rejected_put_sends_no_list(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т90: 403 `password_required`, 422, 403 `admin_required`, 401 - сообщений нет."""
    client, tenant = await owner(deps, raw_engine)
    await choose(deps, tenant, K.BOT_HALTED, False, at(deps, 0))
    member, _ = await signed_in_member(deps, "a@example.com")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        no_window = await client.put(TG, json={"chat_id": "43"})
        invalid = await client.put(TG, json={"chat_id": "abc"})
        not_admin = await member.put(TG, json={"chat_id": "43"})
        anonymous = await make_api(deps).put(TG, json={"chat_id": "43"})
        await notifier_of(deps).drain()
        assert route.call_count == 0
    assert (no_window.status_code, no_window.json()["code"]) == (403, "password_required")
    assert invalid.status_code == 422
    assert (not_admin.status_code, not_admin.json()["code"]) == (403, "admin_required")
    assert anonymous.status_code == 401
    assert (await client.get(TG)).json() == {"token_set": True, "chat_id": "42"}


async def test_list_names_only_own_tenant_kinds(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т91: в списке только виды своего арендатора; неизвестный код не учитывается."""
    _, tenant_a = await owner(deps, raw_engine)
    await choose(deps, tenant_a, K.BOT_HALTED, False, at(deps, 0))
    client_b = await signed_in(deps, "b@example.com")
    tenant_b = TenantId(await tenant_of(raw_engine, "b@example.com"))
    await choose(deps, tenant_b, K.STOCK_RESET, False, at(deps, 0))
    await sql_exec(
        raw_engine,
        "INSERT INTO notification_setting (tenant_id, kind, enabled, changed_at) "
        "VALUES (:t, 'unknown_kind', false, :w)",
        t=tenant_b,
        w=at(deps, 0),
    )
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        mock.post(url_of(T2)).respond(200)
        response = await client_b.put(TG, json={"token": T2, "chat_id": "99"})
        await notifier_of(deps).drain()
        messages = sent_messages(mock)
    assert response.status_code == 200
    assert messages == [Sent(T2, "99", text_disabled_list([K.STOCK_RESET]))]
    assert "Товар выключен: Kaspi сбросил остаток" in messages[0].text
    assert "Бот остановлен" not in messages[0].text
    assert "unknown_kind" not in messages[0].text
