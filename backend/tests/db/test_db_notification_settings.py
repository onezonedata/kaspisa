"""Т3-Т5 этапа 28: выбор уведомлений и поле `changes` журнала (ADR 0044)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from db_seed import TwoTenants
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from kaspisa.db import Database, OwnerEventKind
from kaspisa.db.models import NotificationKind

T0 = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)


async def test_set_get_all_and_upsert(database: Database, two_tenants: TwoTenants) -> None:
    """Т3: set, повторный set того же вида, get и all."""
    a = two_tenants.a.tenant_id
    async with database.tenant(a) as scope:
        assert await scope.notification_settings.get(NotificationKind.BOT_HALTED) is None
        assert await scope.notification_settings.all() == {}
        await scope.notification_settings.set(NotificationKind.BOT_HALTED, False, T0)
        await scope.notification_settings.set(NotificationKind.NEW_VERSION, False, T0)
        await scope.commit()
    later = T0 + timedelta(minutes=5)
    async with database.tenant(a) as scope:
        await scope.notification_settings.set(NotificationKind.BOT_HALTED, True, later)
        await scope.commit()
    async with database.tenant(a) as scope:
        row = await scope.notification_settings.get(NotificationKind.BOT_HALTED)
        assert row is not None
        assert (row.enabled, row.changed_at) == (True, later)
        everything = await scope.notification_settings.all()
        assert set(everything) == {NotificationKind.BOT_HALTED, NotificationKind.NEW_VERSION}
        assert everything[NotificationKind.NEW_VERSION].enabled is False
        assert everything[NotificationKind.NEW_VERSION].changed_at == T0


async def test_tenant_does_not_see_other_rows(database: Database, two_tenants: TwoTenants) -> None:
    """Т3: арендатор Б не видит строк арендатора А и не затирает их."""
    a, b = two_tenants.a.tenant_id, two_tenants.b.tenant_id
    async with database.tenant(a) as scope:
        await scope.notification_settings.set(NotificationKind.NEW_DEVICE, False, T0)
        await scope.commit()
    async with database.tenant(b) as scope:
        assert await scope.notification_settings.get(NotificationKind.NEW_DEVICE) is None
        assert await scope.notification_settings.all() == {}
        await scope.notification_settings.set(NotificationKind.NEW_DEVICE, True, T0)
        await scope.commit()
    async with database.tenant(a) as scope:
        row = await scope.notification_settings.get(NotificationKind.NEW_DEVICE)
        assert row is not None
        assert row.enabled is False


async def test_tenant_delete_cascades_and_tenant_id_is_immutable(
    database: Database, two_tenants: TwoTenants, connection: AsyncConnection
) -> None:
    """Т3: удаление арендатора удаляет строки; смена tenant_id отвергается триггером."""
    a, b = two_tenants.a.tenant_id, two_tenants.b.tenant_id
    async with database.tenant(a) as scope:
        await scope.notification_settings.set(NotificationKind.BOT_LIVE, False, T0)
        await scope.commit()
    with pytest.raises(DBAPIError) as info:
        async with connection.begin_nested():
            await connection.execute(
                text("UPDATE notification_setting SET tenant_id = :b WHERE tenant_id = :a"),
                {"a": a, "b": b},
            )
    cause = info.value.orig.__cause__ if info.value.orig is not None else None
    assert getattr(cause, "constraint_name", None) == "tenant_id_immutable"
    await connection.execute(text("DELETE FROM tenant WHERE id = :a"), {"a": a})
    count = (
        await connection.execute(
            text("SELECT count(*) FROM notification_setting WHERE tenant_id = :a"), {"a": a}
        )
    ).scalar_one()
    assert count == 0


async def test_unknown_kind_row_is_skipped(
    database: Database, two_tenants: TwoTenants, connection: AsyncConnection
) -> None:
    """Т4: строка вида, неизвестного коду, не ломает all() и get()."""
    a = two_tenants.a.tenant_id
    await connection.execute(
        text(
            "INSERT INTO notification_setting (tenant_id, kind, enabled, changed_at) "
            "VALUES (:a, 'from_the_future', false, :at)"
        ),
        {"a": a, "at": T0},
    )
    async with database.tenant(a) as scope:
        await scope.notification_settings.set(NotificationKind.USER_ADDED, False, T0)
        assert set(await scope.notification_settings.all()) == {NotificationKind.USER_ADDED}


async def test_owner_event_changes_roundtrip(database: Database, two_tenants: TwoTenants) -> None:
    """Т5: массив changes сохраняется и читается."""
    t = two_tenants.a
    changes: list[dict[str, str | None]] = [
        {"field": "strategy", "old": "below", "new": "match"},
        {"field": "city_id", "old": None, "new": "710000000"},
    ]
    async with database.tenant(t.tenant_id) as scope:
        event = await scope.owner_events.add(
            kind=OwnerEventKind.SHOP_SETTINGS_CHANGED,
            user_id=t.user_id,
            ip="1.1.1.1",
            shop_id=t.shop_id,
            changes=changes,
        )
        plain = await scope.owner_events.add(
            kind=OwnerEventKind.LOGIN, user_id=t.user_id, ip="1.1.1.1"
        )
        await scope.commit()
        assert event.changes == changes
        assert plain.changes is None
        recent = {e.id: e.changes for e in await scope.owner_events.list_recent(10)}
        assert recent[event.id] == changes
        assert recent[plain.id] is None


async def test_owner_event_shop_binding_of_new_kinds(
    database: Database, two_tenants: TwoTenants
) -> None:
    """Т5: виды магазина требуют shop_id, notifications_changed его запрещает."""
    t = two_tenants.a
    async with database.tenant(t.tenant_id) as scope:
        for kind in (
            OwnerEventKind.SHOP_SETTINGS_CHANGED,
            OwnerEventKind.SHOP_CREDENTIALS_CHANGED,
            OwnerEventKind.SHOP_ADDED,
            OwnerEventKind.SHOP_REMOVED,
        ):
            with pytest.raises(ValueError):
                await scope.owner_events.add(kind=kind, user_id=t.user_id, ip="1.1.1.1")
        with pytest.raises(ValueError):
            await scope.owner_events.add(
                kind=OwnerEventKind.NOTIFICATIONS_CHANGED,
                user_id=t.user_id,
                ip="1.1.1.1",
                shop_id=uuid.uuid4(),
            )
        credentials = await scope.owner_events.add(
            kind=OwnerEventKind.SHOP_CREDENTIALS_CHANGED,
            user_id=t.user_id,
            ip="1.1.1.1",
            shop_id=t.shop_id,
        )
        notified = await scope.owner_events.add(
            kind=OwnerEventKind.NOTIFICATIONS_CHANGED, user_id=t.user_id, ip="1.1.1.1"
        )
        assert credentials.changes is None
        assert notified.shop_id is None


async def test_owner_event_checks_reject_bad_rows(
    database: Database, two_tenants: TwoTenants, connection: AsyncConnection
) -> None:
    """Т5: CHECK отвергает неизвестный вид события и changes не-массив."""
    t = two_tenants.a
    base = (
        "INSERT INTO owner_event (tenant_id, user_id, user_email, kind, ip, changes) "
        "VALUES (:t, :u, 'x@example.com', :k, '1.1.1.1', CAST(:c AS jsonb))"
    )
    for kind, changes, name in (
        ("no_such_kind", None, "ck_owner_event_kind"),
        ("notifications_changed", '{"field": "a"}', "ck_owner_event_changes_is_array"),
        ("notifications_changed", '"text"', "ck_owner_event_changes_is_array"),
    ):
        with pytest.raises(IntegrityError) as info:
            async with connection.begin_nested():
                await connection.execute(
                    text(base), {"t": t.tenant_id, "u": t.user_id, "k": kind, "c": changes}
                )
        cause = info.value.orig.__cause__ if info.value.orig is not None else None
        assert getattr(cause, "constraint_name", None) == name
