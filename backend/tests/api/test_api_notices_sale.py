"""Т31–Т40 этапа 31: пометки о снятых, вернувшихся и новых товарах в сводке (ADR 0050)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import respx
from api_notices_testing import (
    choose_at,
    digest,
    enable_all,
    observe,
    seed,
    setup,
    skip,
    telegram,
    texts,
    tracked,
)
from api_notify_testing import T, clock_of, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    seed_product,
    sql_exec,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.db import NotificationKind, SaleKind, SkipReason, TenantId

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

OFF_SALE_TEXT = "снят с продажи, отслеживание выключено"
BACK_TEXT = "снова в продаже — включите отслеживание"
NEW_TEXT = "новый товар"


async def _event(
    deps: ApiDeps, tenant: TenantId, product: int, kind: SaleKind, *, ago: timedelta | None = None
) -> None:
    """Событие так, как его пишут обработчик и загрузка каталога."""
    seen = clock_of(deps).now - (ago or timedelta())
    async with deps.database.tenant(tenant) as scope:
        await scope.product_notices.upsert(product, kind, active=True, seen_at=seen, handled=False)
        await scope.commit()


async def _row(raw: AsyncEngine, tenant: TenantId, product: int, kind: SaleKind) -> Any:
    async with raw.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT active, handled, sent_at, seen_at FROM product_notice "
                "WHERE tenant_id = :t AND product_id = :p AND kind = :k"
            ),
            {"t": tenant, "p": product, "k": kind.value},
        )
        row = found.first()
        return None if row is None else dict(row._mapping)


async def _ready(deps: ApiDeps, raw: AsyncEngine) -> tuple[TenantId, Any]:
    tenant, shop = await setup(deps, raw)
    await enable_all(deps, tenant)
    await seed(deps)
    return tenant, shop


async def test_off_sale_mark_is_sent_and_handled(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т31: событие «снят» - пометка в сводке; после отправки строка погашена и с `sent_at`."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop, title="Мышь")
    await _event(deps, tenant, product, SaleKind.OFF_SALE)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert f"«Мышь»: {OFF_SALE_TEXT}" in sent[0].splitlines()
    row = await _row(raw_engine, tenant, product, SaleKind.OFF_SALE)
    assert (row["active"], row["handled"], row["sent_at"]) == (False, True, clock_of(deps).now)


async def test_back_and_new_marks_have_their_own_texts(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т32: «снова в продаже — включите отслеживание» и «новый товар»."""
    tenant, shop = await _ready(deps, raw_engine)
    back = await seed_product(raw_engine, tenant, shop, title="Вернулся")
    new = await seed_product(raw_engine, tenant, shop, title="Новинка")
    await _event(deps, tenant, back, SaleKind.BACK)
    await _event(deps, tenant, new, SaleKind.NEW)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    lines = sent[0].splitlines()
    assert f"«Вернулся»: {BACK_TEXT}" in lines
    assert f"«Новинка»: {NEW_TEXT}" in lines


async def test_disabled_switch_silences_events(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т33: В4 выключено до события и после него - сообщения нет, строка погашена."""
    tenant, shop = await _ready(deps, raw_engine)
    before = await seed_product(raw_engine, tenant, shop)
    after = await seed_product(raw_engine, tenant, shop)
    await choose_at(deps, tenant, NotificationKind.PRODUCT_MISSING, False, clock_of(deps).now)
    await _event(deps, tenant, before, SaleKind.OFF_SALE)
    await _event(deps, tenant, after, SaleKind.NEW)
    clock_of(deps).advance(10)
    await choose_at(deps, tenant, NotificationKind.PRODUCT_MISSING, False, clock_of(deps).now)
    with telegram() as mock:
        await digest(deps)
        assert texts(mock) == []
    for product, kind in ((before, SaleKind.OFF_SALE), (after, SaleKind.NEW)):
        row = await _row(raw_engine, tenant, product, kind)
        assert (row["active"], row["handled"]) == (False, True)


async def test_failed_telegram_keeps_event_for_next_pass(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т34: сбой Telegram - строка не погашена; следующий проход отправляет."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop, title="Мышь")
    await _event(deps, tenant, product, SaleKind.OFF_SALE)
    mock = respx.mock(assert_all_called=False)
    route = mock.post(url_of(T))
    route.side_effect = [httpx.Response(500), httpx.Response(200)]
    with mock:
        await digest(deps)
        row = await _row(raw_engine, tenant, product, SaleKind.OFF_SALE)
        assert (row["active"], row["handled"], row["sent_at"]) == (True, False, None)
        await digest(deps, 30)
        sent = texts(mock)
    assert len(sent) == 2
    assert OFF_SALE_TEXT in sent[1]
    row = await _row(raw_engine, tenant, product, SaleKind.OFF_SALE)
    assert (row["active"], row["handled"]) == (False, True)


async def test_old_event_and_missing_telegram_are_dropped(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т35: событие старше суток и событие без настроенного Telegram гасятся без сообщения."""
    tenant, shop = await _ready(deps, raw_engine)
    old = await seed_product(raw_engine, tenant, shop)
    await _event(deps, tenant, old, SaleKind.BACK, ago=timedelta(hours=25))
    with telegram() as mock:
        await digest(deps)
        assert texts(mock) == []
    row = await _row(raw_engine, tenant, old, SaleKind.BACK)
    assert (row["active"], row["handled"], row["sent_at"]) == (False, True, None)

    fresh = await seed_product(raw_engine, tenant, shop)
    await _event(deps, tenant, fresh, SaleKind.NEW)
    await sql_exec(raw_engine, "DELETE FROM telegram_settings WHERE tenant_id = :t", t=tenant)
    with telegram() as mock:
        await digest(deps, 301)
        assert texts(mock) == []
    row = await _row(raw_engine, tenant, fresh, SaleKind.NEW)
    assert (row["active"], row["handled"], row["sent_at"]) == (False, True, None)


async def test_both_marks_of_one_product_go_in_order(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т37: «снят», через 3 минуты «снова в продаже» - одна строка, пометки по порядку."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop, title="Мышь")
    await _event(deps, tenant, product, SaleKind.OFF_SALE)
    clock_of(deps).advance(180)
    await _event(deps, tenant, product, SaleKind.BACK)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert f"«Мышь»: {OFF_SALE_TEXT}; {BACK_TEXT}" in sent[0].splitlines()


async def test_twelve_new_products_go_to_tail(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т38: 12 товаров - 10 строк и «и ещё 2 товара: новый товар — 2»."""
    tenant, shop = await _ready(deps, raw_engine)
    for index in range(12):
        product = await seed_product(raw_engine, tenant, shop, title=f"Товар {index}")
        await _event(deps, tenant, product, SaleKind.NEW)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    lines = sent[0].splitlines()
    assert sum(1 for line in lines if line.endswith(f": {NEW_TEXT}")) == 10
    assert f"и ещё 2 товара: {NEW_TEXT} — 2" in lines


async def test_delayed_off_sale_after_missing_mark(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т39: В4 «пропал из кабинета» уже ушёл; после выключения приходит «снят»; В4 гасится."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await tracked(raw_engine, tenant, shop, title="Мышь")
    await skip(deps, tenant, product, SkipReason.LISTING_MISSING)
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        first = texts(mock)
        assert len(first) == 1
        assert "товар пропал из кабинета Kaspi" in first[0]
        # обработчик выключает товар и пишет событие
        await sql_exec(raw_engine, "UPDATE product SET tracked = false WHERE id = :p", p=product)
        await _event(deps, tenant, product, SaleKind.OFF_SALE)
        await observe(deps, 301)
        await digest(deps, 301)
        sent = texts(mock)
    assert len(sent) == 2
    assert OFF_SALE_TEXT in sent[1]
    assert "пропал из кабинета" not in sent[1]
    async with raw_engine.connect() as conn:
        missing = (
            await conn.execute(
                text(
                    "SELECT active FROM product_notice WHERE product_id = :p "
                    "AND kind = 'product_missing'"
                ),
                {"p": product},
            )
        ).scalar_one()
    assert missing is False


async def test_tenants_get_only_their_events_and_observe_keeps_rows(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т40: у каждого арендатора свои пометки; наблюдение строки событий не меняет."""
    tenant, shop = await _ready(deps, raw_engine)
    mine = await seed_product(raw_engine, tenant, shop, title="Мой")
    await _event(deps, tenant, mine, SaleKind.OFF_SALE)
    other, other_shop = await setup(
        deps, raw_engine, email="b@example.com", uid="777", token="2:other", chat_id="43"
    )
    await enable_all(deps, other)
    theirs = await seed_product(raw_engine, other, other_shop, title="Чужой")
    await _event(deps, other, theirs, SaleKind.NEW)
    await observe(deps)
    for kind, owner_tenant, product in (
        (SaleKind.OFF_SALE, tenant, mine),
        (SaleKind.NEW, other, theirs),
    ):
        row = await _row(raw_engine, owner_tenant, product, kind)
        assert (row["active"], row["handled"]) == (True, False)
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).respond(200)
    mock.post(url_of("2:other")).respond(200)
    with mock:
        await seed(deps)
        await digest(deps)
        bodies = [call.request.content.decode() for call in mock.calls]
    assert any("Мой" in body and "Чужой" not in body for body in bodies)
    assert any("Чужой" in body and "Мой" not in body for body in bodies)
