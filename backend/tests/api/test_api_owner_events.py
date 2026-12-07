"""ADR 0024, Т24: события входа и чтение журнала действий владельца."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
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
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

FIELDS = {
    "id",
    "kind",
    "ip",
    "shop_id",
    "sku",
    "old_value",
    "new_value",
    "changes",
    "created_at",
    "user_email",
}


async def test_register_and_login_write_login_events(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    client = await signed_in(deps, ip="10.1.2.3")
    other = make_api(deps, ip="10.9.9.9")
    wrong = await other.post(
        "/api/auth/login", json={"email": "a@example.com", "password": "not-the-password-1"}
    )
    assert wrong.status_code == 401  # неудачный вход события не пишет
    ok = await other.post(
        "/api/auth/login", json={"email": "a@example.com", "password": SERVICE_PASSWORD}
    )
    assert ok.status_code == 200

    events = (await client.get("/api/events")).json()
    assert [(e["kind"], e["ip"]) for e in events] == [("login", "10.9.9.9"), ("login", "10.1.2.3")]
    for event in events:
        assert set(event) == FIELDS
        assert event["created_at"]
        assert (event["shop_id"], event["sku"], event["old_value"], event["new_value"]) == (
            None,
            None,
            None,
            None,
        )


async def test_events_are_tenant_scoped_newest_first_and_capped(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    client_a = await signed_in(deps, "a@example.com")
    client_b = await signed_in(deps, "b@example.com")
    tenant_a = await tenant_of(raw_engine, "a@example.com")
    await sql_exec(
        raw_engine,
        "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip, created_at) "
        "SELECT :t, (SELECT id FROM app_user WHERE tenant_id = :t), "
        "(SELECT email FROM app_user WHERE tenant_id = :t), 'login', 'ip-' || n, "
        "now() + n * interval '1 second' FROM generate_series(1, 205) AS n",
        t=tenant_a,
    )
    events_a = (await client_a.get("/api/events")).json()
    events_b = (await client_b.get("/api/events")).json()
    assert len(events_a) == 200
    assert events_a[0]["ip"] == "ip-205"
    assert [e["id"] for e in events_a] == sorted((e["id"] for e in events_a), reverse=True)
    # Второй пользователь создан через слой данных (ADR 0027): события входа у него нет,
    # чужих событий тоже.
    assert events_b == []
    anonymous = make_api(deps)
    assert (await anonymous.get("/api/events")).status_code == 401


async def test_user_events_carry_author_email_and_outlive_the_user(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т27: `user_added` и `user_removed` в выдаче; авторство события живёт дольше пользователя."""
    admin = await signed_in(deps, "admin@example.com")
    await confirm_password(admin)
    added = await admin.post("/api/users", json={"email": "new@example.com"})
    assert added.status_code == 201
    token = added.json()["reset_token"]
    staff = make_api(deps, ip="10.4.4.4")
    reset = await staff.post(
        "/api/auth/password-reset", json={"token": token, "new_password": SERVICE_PASSWORD}
    )
    assert reset.status_code == 204
    login = await staff.post(
        "/api/auth/login", json={"email": "new@example.com", "password": SERVICE_PASSWORD}
    )
    assert login.status_code == 200
    staff_id = login.json()["id"]
    assert (await admin.delete(f"/api/users/{staff_id}")).status_code == 204

    events = (await admin.get("/api/events")).json()

    by_kind = {(e["kind"], e["user_email"]): e for e in events}
    assert set(by_kind) == {
        ("login", "admin@example.com"),
        ("user_added", "admin@example.com"),
        ("user_removed", "admin@example.com"),
        ("login", "new@example.com"),
    }
    assert by_kind[("user_added", "admin@example.com")]["new_value"] == "new@example.com"
    assert by_kind[("user_removed", "admin@example.com")]["old_value"] == "new@example.com"
    assert all(set(e) == FIELDS for e in events)


# --- Т93-Т98: фильтр по виду и подгрузка (ADR 0046) ---

T0 = datetime(2020, 1, 1, 10, 0, 0, tzinfo=UTC)


async def add_event(
    raw: AsyncEngine, tenant: uuid.UUID, kind: str, created_at: datetime, ip: str = "10.0.0.1"
) -> int:
    """Событие напрямую в базу, с заданным временем; возвращает `id`."""
    found = await sql_scalar(
        raw,
        "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip, created_at) "
        "SELECT :t, u.id, u.email, CAST(:k AS text), :ip, CAST(:c AS timestamptz) "
        "FROM app_user u WHERE u.tenant_id = :t LIMIT 1 RETURNING id",
        t=tenant,
        k=kind,
        ip=ip,
        c=created_at,
    )
    assert isinstance(found, int)
    return found


async def seed_many(raw: AsyncEngine, tenant: uuid.UUID) -> int:
    """Одно событие доступов в `T0` и 205 событий настроек позже; возвращает `id` первого."""
    credentials = await add_event(raw, tenant, "shop_credentials_changed", T0)
    await sql_exec(
        raw,
        "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip, created_at) "
        "SELECT :t, (SELECT id FROM app_user WHERE tenant_id = :t), "
        "(SELECT email FROM app_user WHERE tenant_id = :t), 'shop_settings_changed', 'ip', "
        "CAST(:c AS timestamptz) + n * interval '1 second' FROM generate_series(1, 205) AS n",
        t=tenant,
        c=T0,
    )
    return credentials


async def page(client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
    response = await client.get(f"/api/events?{query}")
    assert response.status_code == 200, response.text
    result: list[dict[str, Any]] = response.json()
    return result


async def count_events(raw: AsyncEngine, tenant: uuid.UUID) -> int:
    found = await sql_scalar(raw, "SELECT count(*) FROM owner_event WHERE tenant_id = :t", t=tenant)
    assert isinstance(found, int)
    return found


async def test_kind_filter_reaches_events_pushed_out_of_200(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т93: событие вытеснено за 200 строк - фильтр по виду его находит."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw_engine, "a@example.com")
    credentials = await seed_many(raw_engine, tenant)
    plain = await page(client, "")
    assert len(plain) == 200
    assert "shop_credentials_changed" not in {e["kind"] for e in plain}
    found = await page(client, "kind=shop_credentials_changed")
    assert [e["id"] for e in found] == [credentials]
    settings = await page(client, "kind=shop_settings_changed&limit=50")
    assert len(settings) == 50
    assert {e["kind"] for e in settings} == {"shop_settings_changed"}
    assert settings[0]["created_at"].startswith("2020-01-01T10:03:25")  # T0 + 205 секунд


async def test_pages_cover_the_whole_journal(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т94: страницы по 50 не пересекаются и вместе дают весь журнал арендатора."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw_engine, "a@example.com")
    credentials = await seed_many(raw_engine, tenant)
    total = await count_events(raw_engine, tenant)
    sizes: list[int] = []
    seen: list[dict[str, Any]] = []
    query = "limit=50"
    while True:
        events = await page(client, query)
        sizes.append(len(events))
        if not events:
            break
        seen.extend(events)
        query = f"limit=50&before={events[-1]['id']}"
    expected = [50] * (total // 50) + ([total % 50] if total % 50 else []) + [0]
    assert sizes == expected
    ids = [e["id"] for e in seen]
    assert len(set(ids)) == total == len(ids)
    stored = await sql_scalar(
        raw_engine,
        "SELECT array_agg(id) FROM owner_event WHERE tenant_id = :t",
        t=tenant,
    )
    assert set(ids) == set(stored)
    keys = [(e["created_at"], e["id"]) for e in seen]
    assert keys == sorted(keys, reverse=True)
    assert credentials in ids


async def test_equal_created_at_is_paged_without_gaps(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т95: пять событий с одним временем и шестое с большим `id` - ни пропусков, ни повторов."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw_engine, "a@example.com")
    await sql_exec(raw_engine, "DELETE FROM owner_event WHERE tenant_id = :t", t=tenant)
    noon = datetime(2020, 1, 1, 10, 0, 0, tzinfo=UTC)
    i1, i2, i3, i4, i5 = [await add_event(raw_engine, tenant, "login", noon) for _ in range(5)]
    i6 = await add_event(raw_engine, tenant, "login", noon - timedelta(seconds=1))
    assert i1 < i2 < i3 < i4 < i5 < i6

    async def ids(query: str) -> list[int]:
        return [e["id"] for e in await page(client, query)]

    assert await ids("limit=2") == [i5, i4]
    assert await ids(f"limit=2&before={i4}") == [i3, i2]
    assert await ids(f"limit=2&before={i2}") == [i1, i6]
    assert await ids(f"limit=2&before={i6}") == []


async def test_cursor_and_kind_are_tenant_scoped(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т96: чужой курсор и чужие события не видны; чужой курсор отвечает как несуществующий."""
    client_a = await signed_in(deps, "a@example.com")
    client_b = await signed_in(deps, "b@example.com")
    tenant_a = await tenant_of(raw_engine, "a@example.com")
    tenant_b = await tenant_of(raw_engine, "b@example.com")
    await sql_exec(raw_engine, "DELETE FROM owner_event")
    t = datetime(2020, 1, 1, 10, 0, 0, tzinfo=UTC)
    a1 = await add_event(raw_engine, tenant_a, "shop_credentials_changed", t)
    a2 = await add_event(raw_engine, tenant_a, "login", t + timedelta(seconds=1))
    b1 = await add_event(raw_engine, tenant_b, "login", t - timedelta(hours=1))
    b2 = await add_event(raw_engine, tenant_b, "login", t + timedelta(hours=1))
    assert await page(client_b, f"before={a2}") == []
    assert await page(client_b, "kind=shop_credentials_changed") == []
    assert [e["id"] for e in await page(client_b, f"before={b2}")] == [b1]
    assert await page(client_a, "before=999999999999") == []
    mine = await page(client_a, "")
    assert [e["id"] for e in mine] == [a2, a1]


@pytest.mark.parametrize(
    "query",
    [
        "kind=unknown",
        "kind=",
        "kind=LOGIN",
        "limit=0",
        "limit=201",
        "limit=abc",
        "before=0",
        "before=-1",
        "before=abc",
        "before=9223372036854775808",
    ],
)
async def test_invalid_query_is_422(deps: ApiDeps, query: str) -> None:
    """Т97: неизвестный вид, пустой вид, границы и не числа - 422 `validation_error`."""
    client = await signed_in(deps)
    response = await client.get(f"/api/events?{query}")
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


async def test_filter_requires_session_and_allows_members(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т97, П32: без сессии - 401; обычный пользователь читает журнал."""
    await signed_in(deps)
    assert (await make_api(deps).get("/api/events?kind=login&limit=1")).status_code == 401
    member, _ = await signed_in_member(deps, "a@example.com")
    assert (await member.get("/api/events?kind=login&limit=1")).status_code == 200


async def test_kind_filter_pages_through_all_matches(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т98: фильтр и подгрузка вместе - 100, 100, 5 событий одного вида, `id` различны."""
    client = await signed_in(deps)
    tenant = await tenant_of(raw_engine, "a@example.com")
    await seed_many(raw_engine, tenant)
    first = await page(client, "kind=shop_settings_changed&limit=100")
    second = await page(client, f"kind=shop_settings_changed&limit=100&before={first[-1]['id']}")
    third = await page(client, f"kind=shop_settings_changed&limit=100&before={second[-1]['id']}")
    assert [len(first), len(second), len(third)] == [100, 100, 5]
    everything = first + second + third
    assert {e["kind"] for e in everything} == {"shop_settings_changed"}
    assert len({e["id"] for e in everything}) == 205
