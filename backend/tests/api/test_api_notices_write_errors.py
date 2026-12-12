"""Т20–Т22, Т56: пометка о товаре, выключенном ботом после ошибок записи или аномалий складов."""

from __future__ import annotations

from typing import Any

import pytest
import respx
from api_notices_testing import (
    choose_at,
    digest,
    enable_all,
    observe,
    seed,
    setup,
    telegram,
    texts,
)
from api_notify_testing import T, clock_of, sent_messages, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    seed_product,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.db import NotificationKind, SaleKind, TenantId
from kaspisa.worker.constants import PRODUCT_WRITE_ERROR_LIMIT

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

MARK = "отслеживание выключено: Kaspi 3 раза подряд не применил цену"
ANOMALY_MARK = (
    "отслеживание выключено: после изменения цены Kaspi изменил склады или остатки — "
    "проверьте их в кабинете"
)
KINDS = pytest.mark.parametrize(
    ("kind", "mark"),
    [(SaleKind.WRITE_ERRORS, MARK), (SaleKind.STORE_ANOMALIES, ANOMALY_MARK)],
)


async def _event(deps: ApiDeps, tenant: TenantId, product: int, kind: SaleKind) -> None:
    """Событие так, как его пишет обработчик при выключении товара."""
    async with deps.database.tenant(tenant) as scope:
        await scope.product_notices.upsert(
            product, kind, active=True, seen_at=clock_of(deps).now, handled=False
        )
        await scope.commit()


async def _row(raw: AsyncEngine, tenant: TenantId, product: int, kind: SaleKind) -> Any:
    async with raw.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT active, handled, sent_at FROM product_notice "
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


def test_mark_text_takes_the_number_from_the_limit() -> None:
    """Т56."""
    from kaspisa.api.notices import SALE_TOGGLE, mark_text

    assert PRODUCT_WRITE_ERROR_LIMIT == 3
    assert mark_text(SaleKind.WRITE_ERRORS) == MARK
    assert mark_text(SaleKind.STORE_ANOMALIES) == ANOMALY_MARK
    assert SALE_TOGGLE[SaleKind.STORE_ANOMALIES] is NotificationKind.BOT_HALTED


@KINDS
async def test_write_errors_mark_is_sent_and_handled(
    kind: SaleKind, mark: str, deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т20: Б1 включён - пометка в строке товара; после отправки строка погашена."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop, title="Клавиатура")
    await _event(deps, tenant, product, kind)
    await observe(deps)  # шаг наблюдения строку события не трогает
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert f"«Клавиатура»: {mark}" in sent[0].splitlines()
    row = await _row(raw_engine, tenant, product, kind)
    assert (row["active"], row["handled"], row["sent_at"]) == (False, True, clock_of(deps).now)


@KINDS
async def test_disabled_bot_halted_switch_silences_the_mark(
    kind: SaleKind, mark: str, deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т21: Б1 выключен - сообщения нет, строка погашена; после включения сообщения нет."""
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop)
    await choose_at(deps, tenant, NotificationKind.BOT_HALTED, False, clock_of(deps).now)
    await _event(deps, tenant, product, kind)
    clock_of(deps).advance(10)
    with telegram() as mock:
        await digest(deps)
        assert texts(mock) == []
    row = await _row(raw_engine, tenant, product, kind)
    assert (row["active"], row["handled"]) == (False, True)
    clock_of(deps).advance(10)
    await choose_at(deps, tenant, NotificationKind.BOT_HALTED, True, clock_of(deps).now)
    with telegram() as mock:
        await digest(deps)
        assert texts(mock) == []


@KINDS
async def test_product_missing_switch_does_not_gate_the_write_errors_mark(
    kind: SaleKind, mark: str, deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    tenant, shop = await _ready(deps, raw_engine)
    product = await seed_product(raw_engine, tenant, shop, title="Мышь")
    await choose_at(deps, tenant, NotificationKind.PRODUCT_MISSING, False, clock_of(deps).now)
    await _event(deps, tenant, product, kind)
    clock_of(deps).advance(10)
    with telegram() as mock:
        await digest(deps)
        assert len(texts(mock)) == 1


@KINDS
async def test_tenants_get_only_their_write_errors_marks(
    kind: SaleKind, mark: str, deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т22: событие одного арендатора не попадает в сводку другого; выбор Б1 не переходит."""
    tenant, shop = await _ready(deps, raw_engine)
    mine = await seed_product(raw_engine, tenant, shop, title="Мой")
    await _event(deps, tenant, mine, kind)
    other, other_shop = await setup(
        deps, raw_engine, email="b@example.com", uid="777", token="2:other", chat_id="43"
    )
    await enable_all(deps, other)
    theirs = await seed_product(raw_engine, other, other_shop, title="Чужой")
    await _event(deps, other, theirs, kind)
    await choose_at(deps, other, NotificationKind.BOT_HALTED, False, clock_of(deps).now)
    clock_of(deps).advance(10)
    mock = respx.mock(assert_all_called=False)
    mock.post(url_of(T)).respond(200)
    mock.post(url_of("2:other")).respond(200)
    with mock:
        await seed(deps)
        await digest(deps)
        sent = sent_messages(mock)
    assert [message.token for message in sent] == [T]  # Б1 арендатора B выключен: ему нет
    assert "Мой" in sent[0].text and "Чужой" not in sent[0].text
    row = await _row(raw_engine, other, theirs, kind)
    assert (row["active"], row["handled"]) == (False, True)
