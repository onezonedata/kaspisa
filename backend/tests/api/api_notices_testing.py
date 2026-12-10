"""Помощники тестов шагов уведомлений этапа 30: данные, проходы, чтение строк состояний."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import respx
from api_notify_testing import T, clock_of, owner, sent_messages, shop_of, url_of
from api_testing import seed_product, sql_exec
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api import notice_steps as steps  # шаги сводки и Г12 берутся с атрибута модуля
from kaspisa.api.notice_steps import (
    notify_out_of_bounds,
    notify_shop_states,
    observe_products,
    seed_notices,
)
from kaspisa.db import NotificationKind, PriceChangeResult, SkipReason, TenantId

K = NotificationKind
NEW_KINDS = list(K)[9:]  # 19 видов этапа 30


async def setup(
    deps: ApiDeps,
    raw: AsyncEngine,
    *,
    email: str = "a@example.com",
    uid: str = "12345",
    token: str = T,
    chat_id: str = "42",
    **shop: Any,
) -> tuple[TenantId, uuid.UUID]:
    """Владелец с Telegram и подключённый магазин в режиме «Работает» (если не задан другой)."""
    _, tenant = await owner(deps, raw, email, token=token, chat_id=chat_id)
    shop.setdefault("bot_mode", "live")
    return tenant, await shop_of(deps, raw, tenant, uid, **shop)


async def enable_all(deps: ApiDeps, tenant: TenantId, *, days: int = 30) -> None:
    """Все 19 новых видов включены давно: граница `changed_at` событиям не мешает."""
    when = clock_of(deps).now - timedelta(days=days)
    async with deps.database.tenant(tenant) as scope:
        for kind in NEW_KINDS:
            await scope.notification_settings.set(kind, True, when)
        await scope.commit()


async def choose_at(
    deps: ApiDeps, tenant: TenantId, kind: NotificationKind, enabled: bool, when: datetime
) -> None:
    async with deps.database.tenant(tenant) as scope:
        await scope.notification_settings.set(kind, enabled, when)
        await scope.commit()


async def seed(deps: ApiDeps, seconds: float = 30) -> None:
    """Посевной проход, затем сдвиг часов: следующий проход видит «новое» после посева."""
    await seed_notices(deps)
    clock_of(deps).advance(seconds)


async def observe(deps: ApiDeps, seconds: float = 30) -> None:
    """Сдвиг часов и один проход наблюдения."""
    clock_of(deps).advance(seconds)
    await observe_products(deps)


async def cycle(deps: ApiDeps, seconds: float = 30) -> None:
    """Сдвиг часов и проход наблюдения и Г9 (шаги цикла части 2 без состояний магазина)."""
    clock_of(deps).advance(seconds)
    await observe_products(deps)
    await notify_out_of_bounds(deps)


async def shop_pass(deps: ApiDeps, seconds: float = 30) -> None:
    clock_of(deps).advance(seconds)
    await notify_shop_states(deps)


async def digest(deps: ApiDeps, seconds: float = 30) -> None:
    """Сдвиг часов и один проход сводки (ADR 0049, часть 3)."""
    clock_of(deps).advance(seconds)
    await steps.notify_digest(deps)


async def daily(deps: ApiDeps, seconds: float = 0) -> None:
    """Сдвиг часов и один проход дневной сводки Г12."""
    clock_of(deps).advance(seconds)
    await steps.notify_daily(deps)


async def write_change(
    deps: ApiDeps,
    tenant: TenantId,
    product: int,
    *,
    reason: str = "undercut_first",
    old_price: int = 10000,
    new_price: int = 9500,
    result: PriceChangeResult = PriceChangeResult.APPLIED,
    place: int | None = None,
    target_price: int | None = None,
    capped_at_max: bool = False,
    at: datetime | None = None,
    hold: str | None = None,
) -> int:
    """Строка журнала так, как её оставляет обработчик.

    Отправленная запись рождается `unconfirmed` с признаком «ждёт уведомления»; итог `applied`
    ставит подтверждение (`set_result`). `hold` - статус открытого запрета (`price_write`).
    """
    moment = at or clock_of(deps).now
    sent = result is PriceChangeResult.APPLIED
    async with deps.database.tenant(tenant) as scope:
        change = await scope.price_changes.add(
            product_id=product,
            old_price=old_price,
            new_price=new_price,
            reason=reason,
            result=PriceChangeResult.UNCONFIRMED if sent else result,
            target_price=target_price,
            capped_at_max=capped_at_max,
            created_at=moment,
            place=place,
        )
        if sent:
            await scope.price_changes.set_result(change.id, result, None)
        if hold is not None:
            await scope.price_writes.open(
                product,
                snapshot={},
                expected={},
                sent_at=moment,
                price_change_id=change.id,
                now=moment,
            )
            await scope.price_writes.set_status(product, hold)
        await scope.commit()
        return change.id


async def change_flags(raw: AsyncEngine, tenant: TenantId) -> dict[int, tuple[str, bool]]:
    """Журнал арендатора: id -> (итог, признак «ждёт уведомления»)."""
    async with raw.connect() as conn:
        found = await conn.execute(
            text("SELECT id, result, notify_pending FROM price_change WHERE tenant_id = :t"),
            {"t": tenant},
        )
        return {r.id: (r.result, r.notify_pending) for r in found}


async def tracked(raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID, **values: Any) -> int:
    """Отслеживаемый товар."""
    values.setdefault("min_price", 9000)
    values.setdefault("max_price", 14000)
    values.setdefault("current_price", 10000)
    return await seed_product(raw, tenant, shop, tracked=True, **values)


async def decide(
    deps: ApiDeps,
    tenant: TenantId,
    product: int,
    reason: str | None,
    *,
    current_price: int | None = 10000,
    place: int | None = None,
) -> None:
    """Решение проверки, как его пишет обработчик (`record_observation`)."""
    async with deps.database.tenant(tenant) as scope:
        await scope.products.record_observation(
            product,
            current_price=current_price,
            position=None,
            position_over=None,
            competitors_count=None,
            first_place_price=None,
            decision_reason=reason,
            decision_target_price=None,
            decision_place=place,
            checked_at=clock_of(deps).now,
        )
        await scope.commit()


async def skip(deps: ApiDeps, tenant: TenantId, product: int, reason: SkipReason) -> None:
    """Пропуск проверки через репозиторий: он обнуляет решение, как в обработчике."""
    async with deps.database.tenant(tenant) as scope:
        await scope.products.record_skip(product, reason, clock_of(deps).now)
        await scope.commit()


async def notice(
    raw: AsyncEngine, tenant: TenantId, product: int, kind: NotificationKind
) -> dict[str, Any] | None:
    """Строка `product_notice` или None."""
    async with raw.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT active, seen_at, handled, sent_at FROM product_notice "
                "WHERE tenant_id = :t AND product_id = :p AND kind = :k"
            ),
            {"t": tenant, "p": product, "k": kind.value},
        )
        row = found.first()
        return None if row is None else dict(row._mapping)


async def notices(raw: AsyncEngine, tenant: TenantId) -> dict[tuple[int, str], dict[str, Any]]:
    async with raw.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT product_id, kind, active, seen_at, handled, sent_at FROM product_notice "
                "WHERE tenant_id = :t"
            ),
            {"t": tenant},
        )
        return {(r.product_id, r.kind): dict(r._mapping) for r in found}


async def state_row(raw: AsyncEngine, tenant: TenantId) -> dict[str, Any] | None:
    async with raw.connect() as conn:
        found = await conn.execute(
            text("SELECT * FROM notification_state WHERE tenant_id = :t"), {"t": tenant}
        )
        row = found.first()
        return None if row is None else dict(row._mapping)


async def shop_columns(raw: AsyncEngine, shop: uuid.UUID) -> dict[str, Any]:
    async with raw.connect() as conn:
        found = await conn.execute(text("SELECT * FROM shop WHERE id = :i"), {"i": shop})
        return dict(found.one()._mapping)


async def set_shop(raw: AsyncEngine, shop: uuid.UUID, **columns: Any) -> None:
    """Прямая правка столбцов магазина (имена - из кода теста, не из данных)."""
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    await sql_exec(raw, f"UPDATE shop SET {assignments} WHERE id = :_id", _id=shop, **columns)


def telegram() -> respx.MockRouter:
    """Подменённый Telegram: любой запрос с токеном теста отвечает 200."""
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).respond(200)
    return mock


def texts(mock: respx.MockRouter) -> list[str]:
    return [m.text for m in sent_messages(mock)]
