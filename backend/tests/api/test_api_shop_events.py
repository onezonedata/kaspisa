"""Т31-Т38, Т62 этапа 28: настройки магазина и доступы Kaspi в журнале действий (ADR 0044)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
import respx
from api_notify_testing import T2, T, owner, sent_messages, shop_of
from api_testing import (
    KASPI_LOGIN,
    SERVICE_PASSWORD,
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    read_shop,
    redis_client,
    redis_prefix,
    seed_price_write,
    seed_product,
    seed_shop,
    signed_in,
    signed_in_member,
    sql_scalar,
    tenant_of,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.telegram import text_shop_added, text_shop_removed
from kaspisa.db import TenantId

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

NEW_LOGIN = "new-login-5d2e@shop.kz"
NEW_PASSWORD = "NEW-KASPI-PASS-5d2e"  # noqa: S105 (выдуманный пароль теста)
ADD_BODY = {"login": "added-login-3c9b@shop.kz", "password": "ADDED-PASS-3c9b"}


async def shop_events(raw: AsyncEngine, kind: str | None = None) -> list[dict[str, Any]]:
    """События магазина (все, кроме входов), по порядку записи."""
    where = "kind = :k" if kind else "kind <> 'login'"
    async with raw.connect() as conn:
        result = await conn.execute(
            text(f"SELECT * FROM owner_event WHERE {where} ORDER BY id"),
            {"k": kind} if kind else {},
        )
        return [dict(row._mapping) for row in result]


def pairs(event: dict[str, Any]) -> list[tuple[str, str | None, str | None]]:
    return [(c["field"], c["old"], c["new"]) for c in event["changes"]]


async def settings_shop(deps: ApiDeps, raw: AsyncEngine) -> tuple[Any, TenantId, uuid.UUID]:
    client, tenant = await owner(deps, raw)
    shop = await shop_of(
        deps,
        raw,
        tenant,
        bot_mode="off",
        city_id="710000000",
        strategy="below",
        min_reached="next_place",
        default_step=1,
    )
    return client, tenant, shop


# --- Т31 ---


@pytest.mark.parametrize(
    ("field", "value", "old", "new"),
    [
        ("strategy", "match", "below", "match"),
        ("min_reached", "min_price", "next_place", "min_price"),
        ("city_id", "750000000", "710000000", "750000000"),
        ("default_step", 5, "1", "5"),
    ],
)
async def test_each_field_gives_event(
    deps: ApiDeps, raw_engine: AsyncEngine, field: str, value: Any, old: str, new: str
) -> None:
    """Т31: изменение поля даёт событие с одним элементом; адрес, автор и магазин заданы."""
    client, _, shop = await settings_shop(deps, raw_engine)
    response = await client.patch(f"/api/shops/{shop}/settings", json={field: value})
    assert response.status_code == 200
    events = await shop_events(raw_engine)
    assert [e["kind"] for e in events] == ["shop_settings_changed"]
    event = events[0]
    assert pairs(event) == [(field, old, new)]
    assert event["shop_id"] == shop
    assert event["user_email"] == "a@example.com"
    assert event["ip"] == "127.0.0.1"
    assert (event["old_value"], event["new_value"]) == (None, None)


async def test_city_cleared_gives_null(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т31: сброс города записывается как `null`."""
    client, _, shop = await settings_shop(deps, raw_engine)
    response = await client.patch(f"/api/shops/{shop}/settings", json={"city_id": None})
    assert response.status_code == 200
    assert pairs((await shop_events(raw_engine))[0]) == [("city_id", "710000000", None)]


# --- Т32, Т33 ---


async def test_four_fields_one_event_in_fixed_order(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т32: четыре поля одним запросом - одно событие, элементы в порядке списка."""
    client, _, shop = await settings_shop(deps, raw_engine)
    response = await client.patch(
        f"/api/shops/{shop}/settings",
        json={
            "default_step": 7,
            "city_id": "750000000",
            "min_reached": "recommended",
            "strategy": "match",
        },
    )
    assert response.status_code == 200
    events = await shop_events(raw_engine)
    assert len(events) == 1
    assert pairs(events[0]) == [
        ("strategy", "below", "match"),
        ("min_reached", "next_place", "recommended"),
        ("city_id", "710000000", "750000000"),
        ("default_step", "1", "7"),
    ]


async def test_unchanged_values_give_no_event(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т33: прежние значения - события нет; в смешанном запросе только изменённое поле."""
    client, _, shop = await settings_shop(deps, raw_engine)
    same = await client.patch(
        f"/api/shops/{shop}/settings", json={"strategy": "below", "default_step": 1}
    )
    assert same.status_code == 200
    assert await shop_events(raw_engine) == []
    mixed = await client.patch(
        f"/api/shops/{shop}/settings", json={"strategy": "below", "default_step": 3}
    )
    assert mixed.status_code == 200
    events = await shop_events(raw_engine)
    assert len(events) == 1
    assert pairs(events[0]) == [("default_step", "1", "3")]


# --- Т34 ---


async def test_bot_mode_and_strategy_give_two_events(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т34: режим и стратегия вместе - два события; `bot_mode` в `changes` не встречается."""
    client, _, shop = await settings_shop(deps, raw_engine)
    with respx.mock(assert_all_called=False):
        response = await client.patch(
            f"/api/shops/{shop}/settings", json={"bot_mode": "dry_run", "strategy": "match"}
        )
    assert response.status_code == 200
    events = await shop_events(raw_engine)
    assert sorted(e["kind"] for e in events) == ["bot_mode_changed", "shop_settings_changed"]
    changed = next(e for e in events if e["kind"] == "shop_settings_changed")
    assert pairs(changed) == [("strategy", "below", "match")]
    mode = next(e for e in events if e["kind"] == "bot_mode_changed")
    assert mode["changes"] is None


async def test_only_bot_mode_gives_only_mode_event(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т34: один `bot_mode` - только `bot_mode_changed`."""
    client, _, shop = await settings_shop(deps, raw_engine)
    response = await client.patch(f"/api/shops/{shop}/settings", json={"bot_mode": "dry_run"})
    assert response.status_code == 200
    assert [e["kind"] for e in await shop_events(raw_engine)] == ["bot_mode_changed"]


# --- Т35 ---


async def test_rejected_request_gives_no_events(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т35: 422 (режим не `off` и пустой город) и неверное значение - событий нет."""
    client, _, shop = await settings_shop(deps, raw_engine)
    no_city = await client.patch(
        f"/api/shops/{shop}/settings",
        json={"bot_mode": "dry_run", "city_id": None, "strategy": "match"},
    )
    assert no_city.status_code == 422
    bad = await client.patch(f"/api/shops/{shop}/settings", json={"strategy": "nope"})
    assert bad.status_code == 422
    assert await shop_events(raw_engine) == []
    strategy = await sql_scalar(raw_engine, "SELECT strategy FROM shop WHERE id = :i", i=shop)
    assert strategy == "below"


# --- Т36 ---


async def test_credentials_event_has_no_values(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т36: смена доступов - событие без значений; логины и пароли нигде не видны."""
    client, _, shop = await settings_shop(deps, raw_engine)
    response = await client.put(
        f"/api/shops/{shop}/credentials", json={"login": NEW_LOGIN, "password": NEW_PASSWORD}
    )
    assert response.status_code == 200
    events = await shop_events(raw_engine)
    assert [e["kind"] for e in events] == ["shop_credentials_changed"]
    event = events[0]
    assert event["shop_id"] == shop
    assert (event["old_value"], event["new_value"], event["changes"]) == (None, None, None)
    async with raw_engine.connect() as conn:
        dump = "\n".join(
            (await conn.execute(text("SELECT row_to_json(e)::text FROM owner_event e"))).scalars()
        )
    listing = (await client.get("/api/events")).text
    for secret in (NEW_LOGIN, NEW_PASSWORD, KASPI_LOGIN, SERVICE_PASSWORD):
        assert secret not in dump
        assert secret not in listing


async def test_rejected_credentials_give_no_event(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т36: отклонённая смена (409 `price_write_open`) события не даёт."""
    client, tenant, shop = await settings_shop(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop)
    await seed_price_write(
        raw_engine,
        tenant,
        shop,
        product,
        status="sending",
        sent_at=deps.clock() - timedelta(seconds=30),
    )
    response = await client.put(
        f"/api/shops/{shop}/credentials", json={"login": NEW_LOGIN, "password": NEW_PASSWORD}
    )
    assert (response.status_code, response.json()["code"]) == (409, "price_write_open")
    assert await shop_events(raw_engine) == []


# --- Т37 ---


async def test_telegram_messages_only_for_shop_add_and_remove(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т37, Т79: настройки и доступы Kaspi не шлют в Telegram; удаление и добавление - по одному."""
    client, _, shop = await settings_shop(deps, raw_engine)
    assert deps.notifier is not None
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url=f"https://api.telegram.org/bot{T}/sendMessage").respond(200)
        patched = await client.patch(f"/api/shops/{shop}/settings", json={"strategy": "match"})
        changed = await client.put(
            f"/api/shops/{shop}/credentials", json={"login": NEW_LOGIN, "password": NEW_PASSWORD}
        )
        await deps.notifier.drain()
        assert sent_messages(mock) == []
        removed = await client.delete(f"/api/shops/{shop}")
        added = await client.post("/api/shops", json=ADD_BODY)
        await deps.notifier.drain()
        assert [m.text for m in sent_messages(mock)] == [
            text_shop_removed("30001"),
            text_shop_added(),
        ]
    assert (patched.status_code, changed.status_code) == (200, 200)
    assert (removed.status_code, added.status_code) == (204, 201)


# --- Т38 ---


async def test_events_api_has_changes_and_is_tenant_scoped(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т38: `GET /api/events` отдаёт `changes`; у прежних видов `null`; чужие события не видны."""
    client, _, shop = await settings_shop(deps, raw_engine)
    other = await signed_in(deps, "b@example.com", ip="10.0.0.2")
    other_tenant = TenantId(await tenant_of(raw_engine, "b@example.com"))
    other_shop = await shop_of(deps, raw_engine, other_tenant, "30009", city_id="710000000")
    assert (
        await other.patch(f"/api/shops/{other_shop}/settings", json={"default_step": 9})
    ).status_code == 200
    assert (
        await client.patch(f"/api/shops/{shop}/settings", json={"default_step": 4})
    ).status_code == 200
    events = (await client.get("/api/events")).json()
    by_kind = {e["kind"]: e for e in events}
    assert by_kind["login"]["changes"] is None
    assert by_kind["shop_settings_changed"]["changes"] == [
        {"field": "default_step", "old": "1", "new": "4"}
    ]
    assert [e["kind"] for e in events].count("shop_settings_changed") == 1
    assert all(e["shop_id"] in (None, str(shop)) for e in events)


# --- Т62 ---


async def test_foreign_shop_id_is_404_and_writes_nothing(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т62: чужой `shop_id` - 404, событий нет ни у кого, настройки чужого магазина целы."""
    client, _, _ = await settings_shop(deps, raw_engine)
    other_client = await signed_in(deps, "b@example.com", ip="10.0.0.2")
    other_tenant = TenantId(await tenant_of(raw_engine, "b@example.com"))
    foreign = await shop_of(
        deps, raw_engine, other_tenant, "30009", city_id="710000000", default_step=2
    )
    before = await read_shop(raw_engine, foreign)
    patched = await client.patch(
        f"/api/shops/{foreign}/settings", json={"default_step": 8, "strategy": "match"}
    )
    put = await client.put(
        f"/api/shops/{foreign}/credentials", json={"login": NEW_LOGIN, "password": NEW_PASSWORD}
    )
    assert (patched.status_code, put.status_code) == (404, 404)
    assert await shop_events(raw_engine) == []
    after = await read_shop(raw_engine, foreign)
    for column in ("default_step", "strategy", "login_enc", "password_enc", "session_enc"):
        assert after[column] == before[column]
    assert after["default_step"] == 2
    assert (await other_client.get("/api/events")).json() == []
    assert {e["kind"] for e in (await client.get("/api/events")).json()} <= {"login"}


async def test_own_events_carry_own_shop_only_when_two_tenants_change_settings(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т38, Т62: события настроек у каждого арендатора со своим магазином, чужим не видны."""
    client, tenant_a, shop_a = await settings_shop(deps, raw_engine)
    other = await signed_in(deps, "b@example.com", ip="10.0.0.2")
    tenant_b = TenantId(await tenant_of(raw_engine, "b@example.com"))
    shop_b = await shop_of(deps, raw_engine, tenant_b, "30009", city_id="710000000")
    assert (
        await client.patch(f"/api/shops/{shop_a}/settings", json={"strategy": "match"})
    ).status_code == 200
    assert (
        await other.put(
            f"/api/shops/{shop_b}/credentials", json={"login": NEW_LOGIN, "password": NEW_PASSWORD}
        )
    ).status_code == 200
    rows = await shop_events(raw_engine)
    assert {(e["tenant_id"], e["kind"], e["shop_id"]) for e in rows} == {
        (tenant_a, "shop_settings_changed", shop_a),
        (tenant_b, "shop_credentials_changed", shop_b),
    }
    mine = [e["kind"] for e in (await client.get("/api/events")).json()]
    theirs = [e["kind"] for e in (await other.get("/api/events")).json()]
    assert "shop_credentials_changed" not in mine
    assert "shop_settings_changed" not in theirs


# --- Т70-Т74: добавление и удаление магазина (ADR 0045) ---

SHOP_KINDS = ("shop_added", "shop_removed")


async def shop_kind_events(raw: AsyncEngine) -> list[dict[str, Any]]:
    async with raw.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT * FROM owner_event WHERE kind IN ('shop_added', 'shop_removed') ORDER BY id"
            )
        )
        return [dict(row._mapping) for row in result]


def assert_bare(event: dict[str, Any], *, old_value: str | None = None) -> None:
    assert event["old_value"] == old_value
    assert (event["new_value"], event["sku"], event["changes"]) == (None, None, None)


@pytest.mark.parametrize("admin", [True, False], ids=["admin", "member"])
async def test_add_shop_writes_shop_added(
    deps: ApiDeps, raw_engine: AsyncEngine, admin: bool
) -> None:
    """Т70: `POST /api/shops` пишет ровно одно событие `shop_added` автора."""
    if admin:
        client = await signed_in(deps, ip="10.0.0.1")
        email = "a@example.com"
    else:
        await signed_in(deps)
        email = "staff@example.com"
        client, _ = await signed_in_member(deps, "a@example.com", email, ip="10.0.0.1")
    response = await client.post("/api/shops", json=ADD_BODY)
    assert response.status_code == 201
    events = await shop_events(raw_engine)
    assert [e["kind"] for e in events if e["kind"] != "login"] == ["shop_added"]
    event = next(e for e in events if e["kind"] == "shop_added")
    assert str(event["shop_id"]) == response.json()["id"]
    assert event["user_email"] == email
    assert str(event["ip"]) == "10.0.0.1"
    assert_bare(event)


@pytest.mark.parametrize("connected", [True, False], ids=["connected", "not_connected"])
async def test_delete_shop_writes_shop_removed(
    deps: ApiDeps, raw_engine: AsyncEngine, connected: bool
) -> None:
    """Т71: `DELETE /api/shops/{id}` пишет `shop_removed` с номером магазина; событие остаётся."""
    client = await signed_in(deps, ip="10.0.0.1")
    tenant = await tenant_of(raw_engine, "a@example.com")
    shop = await (
        shop_of(deps, raw_engine, TenantId(tenant), "30001")
        if connected
        else seed_shop(deps, raw_engine, tenant)
    )
    assert (await client.delete(f"/api/shops/{shop}")).status_code == 204
    assert await sql_scalar(raw_engine, "SELECT count(*) FROM shop WHERE id = :i", i=shop) == 0
    events = await shop_kind_events(raw_engine)
    assert [e["kind"] for e in events] == ["shop_removed"]
    assert events[0]["shop_id"] == shop
    assert events[0]["user_email"] == "a@example.com"
    assert str(events[0]["ip"]) == "10.0.0.1"
    assert_bare(events[0], old_value="30001" if connected else None)
    listed = [e for e in (await client.get("/api/events")).json() if e["kind"] == "shop_removed"]
    assert [e["shop_id"] for e in listed] == [str(shop)]


async def test_rejected_shop_requests_write_no_events(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т72, Т83: отклонённые запросы не дают ни событий, ни сообщений в Telegram."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant, "30001")
    other, other_tenant = await owner(
        deps, raw_engine, "b@example.com", ip="10.0.0.2", token=T2, chat_id="99"
    )
    foreign = await shop_of(deps, raw_engine, other_tenant, "30009")
    staff, _ = await signed_in_member(deps, "a@example.com")
    product = await seed_product(raw_engine, tenant, shop)
    await seed_price_write(
        raw_engine,
        tenant,
        shop,
        product,
        status="sending",
        sent_at=deps.clock() - timedelta(seconds=30),
    )

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url=f"https://api.telegram.org/bot{T}/sendMessage").respond(200)
        mock.post(url=f"https://api.telegram.org/bot{T2}/sendMessage").respond(200)
        limit = await client.post("/api/shops", json=ADD_BODY)
        invalid = await other.post(
            "/api/shops", json={"login": "", "password": ADD_BODY["password"]}
        )
        missing = await client.delete(f"/api/shops/{foreign}")
        open_write = await client.delete(f"/api/shops/{shop}")
        not_admin = await staff.delete(f"/api/shops/{shop}")
        assert deps.notifier is not None
        await deps.notifier.drain()
        assert sent_messages(mock) == []
    assert (limit.status_code, limit.json()["code"]) == (409, "shop_limit_reached")
    assert (invalid.status_code, missing.status_code) == (422, 404)
    assert (open_write.status_code, open_write.json()["code"]) == (409, "price_write_open")
    assert (not_admin.status_code, not_admin.json()["code"]) == (403, "admin_required")
    assert await shop_kind_events(raw_engine) == []
    assert await sql_scalar(raw_engine, "SELECT count(*) FROM shop") == 2


async def test_shop_events_are_tenant_scoped(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т74: события добавления и удаления видны только своему арендатору."""
    client = await signed_in(deps)
    tenant_a = await tenant_of(raw_engine, "a@example.com")
    other = await signed_in(deps, "b@example.com", ip="10.0.0.2")
    tenant_b = await tenant_of(raw_engine, "b@example.com")
    first = await client.post("/api/shops", json=ADD_BODY)
    assert (await client.delete(f"/api/shops/{first.json()['id']}")).status_code == 204
    added = await other.post("/api/shops", json=ADD_BODY)
    assert added.status_code == 201

    mine = [e for e in (await client.get("/api/events")).json() if e["kind"] in SHOP_KINDS]
    theirs = [e for e in (await other.get("/api/events")).json() if e["kind"] in SHOP_KINDS]
    assert sorted(e["kind"] for e in mine) == ["shop_added", "shop_removed"]
    assert [(e["kind"], e["shop_id"]) for e in theirs] == [("shop_added", added.json()["id"])]
    rows = await shop_kind_events(raw_engine)
    assert {(e["kind"], e["tenant_id"]) for e in rows} == {
        ("shop_added", tenant_a),
        ("shop_removed", tenant_a),
        ("shop_added", tenant_b),
    }
