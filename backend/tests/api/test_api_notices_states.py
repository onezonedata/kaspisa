"""Т23-Т28, Т45, Т78, Т79, Т85 этапа 30: посев и наблюдение за состояниями товара (ADR 0049)."""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime, timedelta

import pytest
from api_notices_testing import (
    NEW_KINDS,
    choose_at,
    cycle,
    decide,
    digest,
    enable_all,
    notice,
    notices,
    observe,
    seed,
    set_shop,
    setup,
    shop_columns,
    skip,
    state_row,
    telegram,
    texts,
    tracked,
)
from api_notify_testing import T2, T, clock_of, owner, sent_messages, shop_of, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    confirm_password,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    sql_exec,
)
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.notice_steps import (
    notice_pass,
    notify_out_of_bounds,
    observe_products,
    seed_notices,
)
from kaspisa.api.notices import Warmup
from kaspisa.db import NoticeProduct, NotificationKind, SkipReason

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
MIN_PAUSE = 61 * 60


# --- Т23: посев после обновления ---


async def test_seed_pass_silences_everything_found_after_update(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т23: товары и магазины в состояниях при первом проходе - ни запроса, всё сообщено."""
    clock = clock_of(deps)
    clock.now = datetime(2026, 12, 8, 15, 50, tzinfo=UTC)  # цикл пройдёт 16:00 UTC (21:00 Астаны)
    now = clock.now
    tenant, shop = await setup(
        deps, raw_engine, city_id="750000000", changed_at=now - timedelta(days=1)
    )
    await enable_all(deps, tenant)
    # Б3: отметка «жив» давно устарела, есть отслеживаемые товары
    await set_shop(raw_engine, shop, worker_seen_at=now - timedelta(minutes=40))
    # Б2 и Б4 - на других магазинах: на одном Б3 несовместим с `reauth_required`
    reauth = await shop_of(
        deps, raw_engine, tenant, "30002", bot_mode="live", changed_at=now - timedelta(minutes=20)
    )
    await set_shop(raw_engine, reauth, connection_state="reauth_required")
    stale = await shop_of(deps, raw_engine, tenant, "30003", bot_mode="live", city_id="750000000")
    await set_shop(
        raw_engine,
        stale,
        catalog_retry_at=now + timedelta(hours=1),
        catalog_synced_at=now - timedelta(days=3),
    )
    states = {
        K.WRITE_REFUSED: await tracked(
            raw_engine, tenant, shop, refusal_reason="permanent:preorder"
        ),
        K.PRODUCT_MISSING: await tracked(
            raw_engine, tenant, shop, skip_reason="listing_missing", skipped_at=now
        ),
        K.CHECK_FAILING: await tracked(
            raw_engine,
            tenant,
            shop,
            skip_reason="kaspi_error",
            skipped_at=now - timedelta(hours=1),
        ),
        K.OWN_OFFER_MISSING: await tracked(
            raw_engine, tenant, shop, decision_reason="own_offer_missing"
        ),
        K.PRICE_OUT_OF_BOUNDS: await tracked(
            raw_engine,
            tenant,
            shop,
            decision_reason="out_of_bounds",
            current_price=8500,
        ),
        K.BOUNDS_MISSING: await tracked(raw_engine, tenant, shop, decision_reason="bounds_missing"),
        K.COMPETITORS_UNSEEN: await tracked(
            raw_engine, tenant, shop, decision_reason="competitors_unseen"
        ),
    }
    second_place = await tracked(
        raw_engine, tenant, shop, decision_reason="undercut_first", decision_place=2
    )
    assert await state_row(raw_engine, tenant) is None
    warmup = Warmup()
    with telegram() as mock:
        for _ in range(40):  # 20 минут проходов по 30 с
            await notice_pass(deps, warmup)
            clock.advance(30)
        # единственное допустимое сообщение - дневная сводка Г12 в 21:00 по Астане (по магазину)
        assert all("сводка за 08.12" in message.text for message in sent_messages(mock))
    assert await state_row(raw_engine, tenant) is not None
    found = await notices(raw_engine, tenant)
    for kind, pid in states.items():
        row = found[(pid, kind.value)]
        assert (row["active"], row["handled"]) == (True, True), kind
    assert found[(second_place, K.NOT_FIRST_PLACE.value)]["handled"] is True
    changed = await shop_columns(raw_engine, reauth)
    assert changed["reauth_notified_at"] == changed["connection_changed_at"]
    assert (await shop_columns(raw_engine, stale))["catalog_notified_at"] is not None
    idle = await shop_columns(raw_engine, shop)
    assert idle["idle_notified_at"] == idle["worker_seen_at"]


async def test_seed_runs_once_and_does_not_touch_other_tenants_rows(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т23: посев - один раз на арендатора: потом новое состояние уже не гасится."""
    tenant, shop = await setup(deps, raw_engine)
    pid = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await seed_notices(deps)
    first = await state_row(raw_engine, tenant)
    assert first is not None
    assert (await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)) is not None
    clock_of(deps).advance(30)
    late = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await seed_notices(deps)  # повторный посев ничего не делает
    assert await notice(raw_engine, tenant, late, K.OWN_OFFER_MISSING) is None
    assert await state_row(raw_engine, tenant) == first


async def test_steps_skip_tenant_without_seed(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """П3: без строки `notification_state` наблюдение и Г9 ничего не делают."""
    tenant, shop = await setup(deps, raw_engine)
    await tracked(raw_engine, tenant, shop, decision_reason="out_of_bounds", current_price=8500)
    with telegram() as mock:
        await observe_products(deps)
        await notify_out_of_bounds(deps)
        assert sent_messages(mock) == []
    assert await notices(raw_engine, tenant) == {}
    assert await state_row(raw_engine, tenant) is None


# --- Т24 ---


async def test_new_product_after_seed_enters_and_is_reported(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т24: после посева новый товар входит в состояние; Г9 - сообщение, сводочные - строка."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    missing = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    outside = await tracked(
        raw_engine, tenant, shop, decision_reason="out_of_bounds", current_price=8500
    )
    with telegram() as mock:
        await cycle(deps)
        assert len(sent_messages(mock)) == 1
        assert "товар «Товар»" in texts(mock)[0]
    row = await notice(raw_engine, tenant, missing, K.OWN_OFFER_MISSING)
    assert row is not None
    assert (row["active"], row["handled"]) == (True, False)  # ждёт сводки (часть 3)
    sent = await notice(raw_engine, tenant, outside, K.PRICE_OUT_OF_BOUNDS)
    assert sent is not None
    assert (sent["active"], sent["handled"]) == (True, True)
    assert sent["sent_at"] == clock_of(deps).now


# --- Т25, Т26 ---


async def test_exit_deactivates_and_reentry_is_a_new_stay(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т25: выход ставит `active = false`; повторный вход - новое пребывание, `handled = false`."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop)
    await decide(deps, tenant, pid, "own_offer_missing")
    await observe(deps)
    first = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    assert first is not None
    assert (first["active"], first["handled"]) == (True, False)
    await sql_exec(
        raw_engine, "UPDATE product_notice SET handled = true WHERE product_id = :p", p=pid
    )
    await decide(deps, tenant, pid, "undercut_first")
    await observe(deps)
    gone = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    # неактивная строка без `sent_at` удаляется в том же проходе (П18)
    assert gone is None or gone["active"] is False
    await decide(deps, tenant, pid, "own_offer_missing")
    await observe(deps)
    again = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    assert again is not None
    assert (again["active"], again["handled"]) == (True, False)
    assert again["seen_at"] > first["seen_at"]


async def test_edit_keeps_rows_and_same_result_is_not_a_new_stay(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т26: правка сбросила решение и причину пропуска - строки Г9 и В4 остаются активными."""
    tenant, shop = await setup(deps, raw_engine)
    outside = await tracked(
        raw_engine, tenant, shop, decision_reason="out_of_bounds", current_price=8500
    )
    missing = await tracked(
        raw_engine,
        tenant,
        shop,
        skip_reason="listing_missing",
        skipped_at=clock_of(deps).now,
    )
    await seed(deps)
    before = await notices(raw_engine, tenant)
    assert before[(outside, K.PRICE_OUT_OF_BOUNDS.value)]["handled"] is True  # погашена посевом
    assert before[(missing, K.PRODUCT_MISSING.value)]["handled"] is True
    for pid in (outside, missing):  # правка товара: решение и причина пропуска сброшены
        await sql_exec(
            raw_engine,
            "UPDATE product SET decision_reason = NULL, decision_target_price = NULL, "
            "decision_write = NULL, decision_place = NULL, skip_reason = NULL, "
            "skipped_at = NULL, skip_since = NULL WHERE id = :p",
            p=pid,
        )
    with telegram() as mock:
        await cycle(deps)
        assert (await notices(raw_engine, tenant)) == before
        # проверка с тем же итогом: нового пребывания и сообщения нет
        await decide(deps, tenant, outside, "out_of_bounds", current_price=8500)
        await skip(deps, tenant, missing, SkipReason.LISTING_MISSING)
        await cycle(deps)
        await cycle(deps, 3600 * 3)
        assert sent_messages(mock) == []
    assert (await notices(raw_engine, tenant)) == before


# --- Т27, Т28 ---


async def test_kind_enabled_later_does_not_report_standing_product(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т27: вид выключен, товар вошёл, вид включён - сообщения нет, пока не выйдет и не войдёт."""
    tenant, shop = await setup(deps, raw_engine)
    clock = clock_of(deps)
    await choose_at(deps, tenant, K.PRICE_OUT_OF_BOUNDS, False, clock.now - timedelta(days=1))
    await seed(deps)
    pid = await tracked(
        raw_engine, tenant, shop, decision_reason="out_of_bounds", current_price=8500
    )
    with telegram() as mock:
        await cycle(deps)
        row = await notice(raw_engine, tenant, pid, K.PRICE_OUT_OF_BOUNDS)
        assert row is not None
        assert (row["active"], row["handled"]) == (True, True)
        await choose_at(deps, tenant, K.PRICE_OUT_OF_BOUNDS, True, clock.now)
        await cycle(deps)
        await cycle(deps)
        assert sent_messages(mock) == []
        await decide(deps, tenant, pid, "undercut_first")
        await cycle(deps)
        await decide(deps, tenant, pid, "out_of_bounds", current_price=8500)
        await cycle(deps)
        assert len(sent_messages(mock)) == 1


async def test_entry_noticed_after_enabling_but_older_than_previous_pass_is_silent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т28: вид включён позже предыдущего прохода; вход замечен текущим - `handled = true`."""
    tenant, shop = await setup(deps, raw_engine)
    clock = clock_of(deps)
    await seed(deps)
    await observe(deps)  # проход, после которого `observed_at` = now
    clock.advance(10)
    await choose_at(deps, tenant, K.OWN_OFFER_MISSING, True, clock.now)
    clock.advance(5)
    pid = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await observe(deps, 15)
    row = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    assert row is not None
    assert (row["active"], row["handled"]) == (True, True)
    other = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await observe(deps)  # теперь предыдущий проход позже включения
    row = await notice(raw_engine, tenant, other, K.OWN_OFFER_MISSING)
    assert row is not None
    assert (row["active"], row["handled"]) == (True, False)


async def test_standby_modes_for_decision_states(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """П19: Г8, Г10, Г11 в режиме «Проверка без записи» гасятся при входе; Г9 и В2 - нет."""
    tenant, shop = await setup(deps, raw_engine, bot_mode="dry_run")
    await enable_all(deps, tenant)
    await seed(deps)
    own = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    bounds = await tracked(raw_engine, tenant, shop, decision_reason="bounds_missing")
    unseen = await tracked(raw_engine, tenant, shop, decision_reason="competitors_unseen")
    refused = await tracked(raw_engine, tenant, shop, refusal_reason="preorder")
    await observe(deps)
    found = await notices(raw_engine, tenant)
    assert found[(own, K.OWN_OFFER_MISSING.value)]["handled"] is True
    assert found[(bounds, K.BOUNDS_MISSING.value)]["handled"] is True
    assert found[(unseen, K.COMPETITORS_UNSEEN.value)]["handled"] is True
    assert found[(refused, K.WRITE_REFUSED.value)]["handled"] is False


async def test_untracked_product_leaves_states(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """П18: активная строка товара, которого нет среди отслеживаемых, - выход."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await observe(deps)
    row = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    assert row is not None
    assert row["active"] is True
    await sql_exec(raw_engine, "UPDATE product SET tracked = false WHERE id = :p", p=pid)
    await observe(deps)
    row = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
    assert row is None or row["active"] is False


# --- Т45 ---


async def test_steps_do_not_cross_tenants(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т45: состояния товара арендатора А не дают сообщения арендатору Б."""
    tenant_a, shop_a = await setup(deps, raw_engine)
    tenant_b, shop_b = await setup(
        deps, raw_engine, email="b@example.com", uid="40001", token=T2, chat_id="99"
    )
    await seed(deps)
    pid = await tracked(
        raw_engine, tenant_a, shop_a, decision_reason="out_of_bounds", current_price=8500
    )
    await tracked(raw_engine, tenant_b, shop_b)
    with telegram() as mock:
        mock.post(url_of(T2)).respond(200)
        await cycle(deps)
        sent = sent_messages(mock)
    assert [(m.token, m.chat_id) for m in sent] == [(T, "42")]
    assert await notices(raw_engine, tenant_b) == {}
    assert (await notice(raw_engine, tenant_a, pid, K.PRICE_OUT_OF_BOUNDS)) is not None


# --- Т78, Т79 ---

SKIPS = [
    SkipReason.KASPI_ERROR,
    SkipReason.RESPONSE_FORMAT,
    SkipReason.OWN_PRICE_UNKNOWN,
    SkipReason.ENGINE_REJECTED,
    SkipReason.LISTING_MISSING,
]
DECISIONS = [
    (K.OWN_OFFER_MISSING, "own_offer_missing", 10000, "своего магазина нет в карточке"),
    (K.PRICE_OUT_OF_BOUNDS, "out_of_bounds", 8500, "ниже минимальной"),
    (K.BOUNDS_MISSING, "bounds_missing", 10000, "не заданы границы цены"),
    (K.COMPETITORS_UNSEEN, "competitors_unseen", 10000, "конкуренты не прочитаны"),
]


@pytest.mark.parametrize("skip_reason", SKIPS, ids=[s.value for s in SKIPS])
@pytest.mark.parametrize("kind", DECISIONS, ids=[d[0].value for d in DECISIONS])
async def test_skipped_check_is_not_an_exit(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    kind: tuple[NotificationKind, str, int, str],
    skip_reason: SkipReason,
) -> None:
    """Т78: пропуск проверки не выход: после того же решения нового пребывания и сообщения нет.

    Г9 уходит отдельным сообщением, Г8, Г10, Г11 - сводкой (проход сводки идёт настоящий).
    """
    notification, reason, price, mark = kind
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop)
    await decide(deps, tenant, pid, reason, current_price=price)
    with telegram() as mock:
        await cycle(deps)
        if notification is not K.PRICE_OUT_OF_BOUNDS:
            await digest(deps, 601)  # Г10 ждёт 10 минут после входа
        assert len(sent_messages(mock)) == 1
        first = await notice(raw_engine, tenant, pid, notification)
        assert first is not None
        assert (first["active"], first["handled"]) == (True, True)
        assert first["sent_at"] is not None

        def about_kind() -> int:
            """Сообщения об этом виде: В4 после `listing_missing` - другой вид, он не считается."""
            return sum(mark in message.text for message in sent_messages(mock))

        assert about_kind() == 1
        await skip(deps, tenant, pid, skip_reason)
        await cycle(deps)
        await digest(deps, 301)
        assert await notice(raw_engine, tenant, pid, notification) == first
        await cycle(deps, MIN_PAUSE)
        await decide(deps, tenant, pid, reason, current_price=price)
        await cycle(deps)
        await digest(deps, 301)
        await cycle(deps)
        await digest(deps, 301)
        assert about_kind() == 1
    assert await notice(raw_engine, tenant, pid, notification) == first


async def test_listing_missing_stays_after_other_skip_and_return(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т79(а): В4 - `listing_missing`, затем `kaspi_error`, через час снова `listing_missing`."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop)
    await skip(deps, tenant, pid, SkipReason.LISTING_MISSING)
    await observe(deps)
    waiting = await notice(raw_engine, tenant, pid, K.PRODUCT_MISSING)
    assert waiting is not None
    assert (waiting["active"], waiting["handled"]) == (True, False)
    with telegram() as mock:
        await digest(deps)  # настоящая сводка: сообщение и отметка
        assert len(sent_messages(mock)) == 1
        first = await notice(raw_engine, tenant, pid, K.PRODUCT_MISSING)
        assert first is not None
        assert (first["handled"], first["sent_at"] is not None) == (True, True)
        await skip(deps, tenant, pid, SkipReason.KASPI_ERROR)
        await observe(deps)
        await digest(deps, 301)
        assert await notice(raw_engine, tenant, pid, K.PRODUCT_MISSING) == first
        await observe(deps, MIN_PAUSE)
        await skip(deps, tenant, pid, SkipReason.LISTING_MISSING)
        await observe(deps)
        await digest(deps, 301)
        assert await notice(raw_engine, tenant, pid, K.PRODUCT_MISSING) == first
        assert len(sent_messages(mock)) == 1


async def test_check_failing_series_survives_edit_and_exits_on_good_check(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т79(б, в): В5 после правки товара не входит заново; удачная проверка - выход."""
    client, tenant = await owner(deps, raw_engine)
    shop = await shop_of(deps, raw_engine, tenant, bot_mode="live")
    await confirm_password(client)
    await enable_all(deps, tenant)  # В5 выключен по умолчанию
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop)
    await skip(deps, tenant, pid, SkipReason.KASPI_ERROR)
    await observe(deps, 29 * 60)
    assert await notice(raw_engine, tenant, pid, K.CHECK_FAILING) is None
    await observe(deps, 60)
    waiting = await notice(raw_engine, tenant, pid, K.CHECK_FAILING)
    assert waiting is not None
    assert (waiting["active"], waiting["handled"]) == (True, False)
    with telegram() as mock:
        await digest(deps)  # настоящая сводка: сообщение и отметка
        assert len(sent_messages(mock)) == 1
        first = await notice(raw_engine, tenant, pid, K.CHECK_FAILING)
        assert first is not None
        assert (first["handled"], first["sent_at"] is not None) == (True, True)
        edited = await client.patch(f"/api/shops/{shop}/products/{pid}", json={"max_price": 15000})
        assert edited.status_code == 200, edited.text
        await observe(deps)
        await skip(deps, tenant, pid, SkipReason.KASPI_ERROR)
        await observe(deps, MIN_PAUSE)
        await observe(deps)
        await digest(deps, 301)
        assert await notice(raw_engine, tenant, pid, K.CHECK_FAILING) == first
        assert len(sent_messages(mock)) == 1
        # Контроль: удачная проверка с решением - выход, новая серия - новое пребывание
        await decide(deps, tenant, pid, "undercut_first")
        await observe(deps)
        gone = await notice(raw_engine, tenant, pid, K.CHECK_FAILING)
        assert gone is None or gone["active"] is False  # старая строка может быть удалена
        await skip(deps, tenant, pid, SkipReason.KASPI_ERROR)
        await observe(deps, 30 * 60)
        again = await notice(raw_engine, tenant, pid, K.CHECK_FAILING)
        assert again is not None
        assert (again["active"], again["handled"]) == (True, False)
        assert again["seen_at"] > first["seen_at"]
        await digest(deps, 301)  # с прошлого сообщения прошло больше часа: сообщение есть
        assert len(sent_messages(mock)) == 2


# --- Т85 ---


async def _bulk_products(
    raw: AsyncEngine, tenant: object, shop: object, total: int, in_states: int
) -> None:
    """Отслеживаемые товары одним оператором; первые `in_states` - в состоянии Г8."""
    await sql_exec(
        raw,
        "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked, "
        "min_price, max_price, current_price, decision_reason) "
        "SELECT :t, :s, 'bulk-' || n, 'm', 'Товар ' || n, 1, true, 9000, 14000, 10000, "
        "CASE WHEN n <= :k THEN 'own_offer_missing' ELSE 'undercut_first' END "
        "FROM generate_series(1, :n) AS n",
        t=tenant,
        s=shop,
        n=total,
        k=in_states,
    )


async def _statements(deps: ApiDeps) -> list[str]:
    """SQL-операторы одного прохода наблюдения."""
    captured: list[str] = []

    def record(conn: object, cursor: object, statement: str, *args: object) -> None:
        captured.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        await observe_products(deps)
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    return captured


async def test_observation_cost_does_not_grow_with_catalog(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т85: проход без изменений - то же число операторов при 20 и при 2000 товаров."""
    tenant_a, shop_a = await setup(deps, raw_engine)
    tenant_b, shop_b = await setup(deps, raw_engine, email="b@example.com", uid="40001", token=T2)
    await _bulk_products(raw_engine, tenant_a, shop_a, 20, 2)
    await _bulk_products(raw_engine, tenant_b, shop_b, 2000, 200)
    await seed(deps)
    await observe(deps)
    small = await _statements(deps)  # оба арендатора в одном проходе: считаем по таблицам
    assert len(small) > 0
    for statement in small:
        if "product_notice" in statement:
            assert statement.lstrip().upper().startswith(("SELECT", "DELETE")), statement
    deletes = [s for s in small if s.lstrip().upper().startswith("DELETE FROM PRODUCT_NOTICE")]
    assert len(deletes) == 2  # по одному на арендатора
    assert not [
        s
        for s in small
        if s.lstrip().upper().startswith(("INSERT", "UPDATE")) and "product_notice" in s
    ]
    # выборка товаров не читает столбцы сверх `NoticeProduct`
    selects = [s for s in small if "FROM product " in s or "FROM product\n" in s]
    assert selects
    wanted = {field.name for field in dataclasses.fields(NoticeProduct)}
    for statement in selects:
        for column in ("master_sku", "bonus_unreachable", "last_checked_at", "position"):
            assert column not in statement
        found = re.search(r"SELECT (.*?)\s+FROM product\b", statement, re.DOTALL)
        assert found is not None, statement
        chosen = {part.strip().removeprefix("product.") for part in found.group(1).split(",")}
        assert chosen == wanted  # ровно столбцы `NoticeProduct`, ни одним больше и меньше
    rows_a = await notices(raw_engine, tenant_a)
    rows_b = await notices(raw_engine, tenant_b)
    assert (len(rows_a), len(rows_b)) == (2, 200)
    # число операторов не зависит от размера каталога: один арендатор против двух
    await sql_exec(raw_engine, "DELETE FROM tenant WHERE id = :t", t=tenant_b)
    single = await _statements(deps)
    assert len(small) - 1 == 2 * (len(single) - 1)  # минус общий список арендаторов


def test_new_kinds_constant_is_nineteen() -> None:
    assert len(NEW_KINDS) == 19
