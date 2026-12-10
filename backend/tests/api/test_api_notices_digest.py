"""Т44, Т58-Т67, Т77, Т83 этапа 30: сводка по товарам раз в 5 минут (ADR 0049)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx
from api_notices_testing import (
    NEW_KINDS,
    change_flags,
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
    skip,
    state_row,
    telegram,
    texts,
    tracked,
    write_change,
)
from api_notify_testing import T, clock_of, save_telegram, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
    sql_exec,
)
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api import notices as rules
from kaspisa.api import telegram as tg
from kaspisa.db import NotificationKind, PriceChangeResult, SkipReason, TenantId

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
Prepare = Callable[[ApiDeps, AsyncEngine, TenantId, uuid.UUID], Awaitable[None]]


async def _own_offer(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    await tracked(raw, tenant, shop, decision_reason="own_offer_missing")


async def _bounds(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    await tracked(raw, tenant, shop, decision_reason="bounds_missing")


async def _unseen(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    await tracked(raw, tenant, shop, decision_reason="competitors_unseen")


async def _refused(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    await tracked(raw, tenant, shop, refusal_reason="permanent:preorder")


async def _missing(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    await tracked(raw, tenant, shop, skip_reason="listing_missing", skipped_at=clock_of(deps).now)


async def _failing(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
    old = clock_of(deps).now - timedelta(hours=2)
    await tracked(raw, tenant, shop, skip_reason="kaspi_error", skipped_at=old)


def _journal(**values: Any) -> Prepare:
    async def prepare(deps: ApiDeps, raw: AsyncEngine, tenant: TenantId, shop: uuid.UUID) -> None:
        product = await tracked(raw, tenant, shop)
        await write_change(deps, tenant, product, **values)

    return prepare


UNCONFIRMED: dict[str, Any] = {"result": PriceChangeResult.UNCONFIRMED}
# (вид, подготовка данных, пометка в сводке)
CASES: list[tuple[NotificationKind, Prepare, str]] = [
    (K.WRITE_REFUSED, _refused, "запись цены отклонена (товар на предзаказе)"),
    (K.WRITE_UNCONFIRMED, _journal(**UNCONFIRMED), "итог записи цены неизвестен"),
    (K.PRODUCT_MISSING, _missing, "товар пропал из кабинета Kaspi"),
    (
        K.CHECK_FAILING,
        _failing,
        "проверка не проходит больше 30 минут (ошибка запроса к Kaspi)",
    ),
    (
        K.RECOMMENDED_NO_COMPETITORS,
        _journal(reason="no_competitors_raised_to_max"),
        "рекомендованная цена — конкурентов нет",
    ),
    (
        K.RECOMMENDED_ALL_AT_MIN,
        _journal(reason="all_below_min_recommended"),
        "рекомендованная цена — все конкуренты достигли минимальной",
    ),
    (
        K.RECOMMENDED_BY_OPTION,
        _journal(reason="min_reached_recommended"),
        "рекомендованная цена — по настройке «Поставить рекомендованную»",
    ),
    (
        K.CAPPED_AT_RECOMMENDED,
        _journal(capped_at_max=True),
        "цена ограничена рекомендованной",
    ),
    (
        K.MIN_BY_OPTION,
        _journal(reason="dropped_to_min"),
        "минимальная цена — по настройке «Опустить до минимальной»",
    ),
    (
        K.MIN_FLOOR,
        _journal(target_price=9000, new_price=9000),
        "минимальная цена — дальше снижать некуда",
    ),
    (K.NOT_FIRST_PLACE, _journal(place=2), "бот борется не за первое место"),
    (K.OWN_OFFER_MISSING, _own_offer, "своего магазина нет в карточке"),
    (K.BOUNDS_MISSING, _bounds, "не заданы границы цены"),
    (K.COMPETITORS_UNSEEN, _unseen, "конкуренты не прочитаны"),
]
IDS = [case[0].value for case in CASES]


async def _flow(
    deps: ApiDeps,
    raw: AsyncEngine,
    prepare: Prepare,
    kind: NotificationKind,
    *,
    enabled: bool,
) -> tuple[list[str], list[str]]:
    """Вид включён или выключен; тексты после первой сводки и после повторного прохода."""
    tenant, shop = await setup(deps, raw)
    await enable_all(deps, tenant)
    if not enabled:
        await choose_at(deps, tenant, kind, False, clock_of(deps).now)
    await seed(deps)
    await prepare(deps, raw, tenant, shop)
    await observe(deps)
    with telegram() as mock:
        await digest(deps, 601)  # Г10 ждёт 10 минут
        first = texts(mock)
        await observe(deps, 301)
        await digest(deps, 301)
        return first, texts(mock)


@pytest.mark.parametrize(("kind", "prepare", "mark"), CASES, ids=IDS)
async def test_digest_kind_arrives_once_when_enabled(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    kind: NotificationKind,
    prepare: Prepare,
    mark: str,
) -> None:
    """Т58: вид включён - пометка в сводке; повторный проход при том же состоянии - ничего."""
    first, second = await _flow(deps, raw_engine, prepare, kind, enabled=True)
    assert len(first) == 1
    assert mark in first[0]
    assert second == first


@pytest.mark.parametrize(("kind", "prepare", "mark"), CASES, ids=IDS)
async def test_digest_kind_is_silent_when_disabled(
    deps: ApiDeps,
    raw_engine: AsyncEngine,
    kind: NotificationKind,
    prepare: Prepare,
    mark: str,
) -> None:
    """Т58, Т61: вид выключен - запроса в Telegram нет."""
    first, second = await _flow(deps, raw_engine, prepare, kind, enabled=False)
    assert first == []
    assert second == []


# --- Т59, Т60, Т61, Т83 ---


async def test_one_line_per_product_with_all_marks(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т59: два товара, у одного две пометки - две строки, пометки через «; »."""
    tenant, shop = await setup(deps, raw_engine, uid="12345")
    await enable_all(deps, tenant)
    await seed(deps)
    await tracked(
        raw_engine,
        tenant,
        shop,
        title="Мышь",
        refusal_reason="permanent:preorder",
        decision_reason="own_offer_missing",
    )
    await tracked(
        raw_engine, tenant, shop, title="Клавиатура", decision_reason="competitors_unseen"
    )
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    lines = sent[0].splitlines()
    assert lines[0] == "kaspisa: магазин 12345, события по товарам:"
    assert (
        "«Мышь»: запись цены отклонена (товар на предзаказе); своего магазина нет в карточке"
        in lines
    )
    assert "«Клавиатура»: конкуренты не прочитаны" in lines
    assert sent[0].count("«") == 3  # две строки товаров и «Уведомления» в подписи
    assert lines[-1] == "Выключить отдельные сообщения можно на странице «Уведомления»."


async def test_digest_has_ten_products_and_tail(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т60: 14 товаров - 10 строк и «и ещё 4 товара: …»; все 14 считаются сообщёнными."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    ids = [
        await tracked(
            raw_engine, tenant, shop, title=f"Товар {n:02d}", decision_reason="own_offer_missing"
        )
        for n in range(1, 15)
    ]
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
        assert len(sent) == 1
        lines = sent[0].splitlines()
        assert [line[:9] for line in lines if line.startswith("«Товар")] == [
            f"«Товар {n:02d}" for n in range(1, 11)
        ]
        assert "и ещё 4 товара: своего магазина нет в карточке — 4" in lines
        assert "Товар 11" not in sent[0]
        for pid in ids:
            row = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
            assert row is not None
            assert (row["handled"], row["sent_at"] is not None) == (True, True)
        await observe(deps, 301)
        await digest(deps, 301)
        assert texts(mock) == sent


async def test_disabled_marks_are_not_in_lines_or_counts(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т61: пометка выключенного вида не попадает в строку; такой товар не входит и в N."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await choose_at(deps, tenant, K.COMPETITORS_UNSEEN, False, clock_of(deps).now)
    await seed(deps)
    for n in range(11):
        await tracked(
            raw_engine, tenant, shop, title=f"Свой {n:02d}", decision_reason="own_offer_missing"
        )
    for n in range(3):
        await tracked(
            raw_engine, tenant, shop, title=f"Чужой {n}", decision_reason="competitors_unseen"
        )
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert "и ещё 1 товар: своего магазина нет в карточке — 1" in sent[0]
    assert "Чужой" not in sent[0]
    assert "конкуренты не прочитаны" not in sent[0]


async def test_tail_counts_products_by_kind(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т83: 300 товаров - 10 строк и хвост с числом товаров по видам; повтора через 5 минут нет.

    В базе пропуск и решение несовместимы (CHECK `skip_or_decision`), поэтому «обе пометки» у
    товара - это отказ записи (В2) вместе с решением Г8.
    """
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    old = clock_of(deps).now - timedelta(hours=2)
    await sql_exec(
        raw_engine,
        "INSERT INTO product (tenant_id, shop_id, sku, master_sku, title, step, tracked, "
        "min_price, max_price, current_price, decision_reason, skip_reason, skipped_at, "
        "skip_since, refusal_reason) "
        "SELECT :t, :s, 'bulk-' || n, 'm', 'Товар ' || n, 1, true, 9000, 14000, 10000, "
        "CASE WHEN n > 200 THEN 'own_offer_missing' END, "
        "CASE WHEN n <= 200 THEN 'kaspi_error' END, "
        "CASE WHEN n <= 200 THEN CAST(:old AS timestamptz) END, "
        "CASE WHEN n <= 200 THEN CAST(:old AS timestamptz) END, "
        "CASE WHEN n > 290 THEN 'permanent:preorder' END "
        "FROM generate_series(1, 300) AS n",
        t=tenant,
        s=shop,
        old=old,
    )
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
        assert len(sent) == 1
        lines = sent[0].splitlines()
        assert len([line for line in lines if line.startswith("«Товар")]) == 10
        # первые десять по id - товары только с В5; хвост: В2 - 10, В5 - 190, Г8 - 100
        assert (
            "и ещё 290 товаров: запись цены отклонена — 10; "
            "проверка не проходит больше 30 минут — 190; "
            "своего магазина нет в карточке — 100"
        ) in lines
        await observe(deps, 301)
        await digest(deps, 301)
        assert texts(mock) == sent
    rows = await notices(raw_engine, tenant)
    assert all(row["handled"] for row in rows.values())


# --- Т77 ---


def test_digest_text_is_shorter_than_telegram_limit() -> None:
    """Т77: длинные названия и все пометки - текст короче 4096, строка товара до 280."""
    long_title = "Ж" * 200
    longest = {
        K.WRITE_REFUSED: rules.mark_text(K.WRITE_REFUSED, "состояние складов не удалось проверить"),
        K.WRITE_UNCONFIRMED: rules.mark_text(K.WRITE_UNCONFIRMED, "1000000"),
        K.CHECK_FAILING: rules.mark_text(
            K.CHECK_FAILING,
            "цены товара в городах кабинета разные, а города сверки среди них нет — "
            "своя цена неизвестна",
        ),
        K.CAPPED_AT_RECOMMENDED: rules.mark_text(K.CAPPED_AT_RECOMMENDED),
        K.MIN_FLOOR: rules.mark_text(K.MIN_FLOOR),
        K.NOT_FIRST_PLACE: rules.mark_text(K.NOT_FIRST_PLACE),
    }
    kinds = list(rules.DIGEST_KINDS)
    assert len(kinds) == 14
    marks: dict[int, dict[NotificationKind, str]] = {}
    titles: dict[int, str] = {}
    prices: dict[int, tuple[int, int]] = {}
    for pid in range(1, 11):
        marks[pid] = dict(longest)
        titles[pid] = long_title
        prices[pid] = (1234567, 7654321)
    for pid in range(11, 1001):
        kind = kinds[pid % 14]
        marks[pid] = {kind: longest.get(kind) or rules.mark_text(kind)}
        titles[pid] = long_title
    parts = rules.build_digest(marks, titles, prices)
    text = tg.text_digest("12345", parts.lines, parts.tail)
    assert len(text) < 4096
    assert len(parts.lines) == 10
    assert all(len(line) <= 280 for line in parts.lines)
    assert parts.tail is not None
    assert parts.tail.startswith("и ещё 990 товаров: ")
    for kind in kinds:  # все 14 видов
        assert f"{rules.tail_name(kind)} — " in parts.tail
    assert len(parts.tail) <= 700


# --- Т62, Т63 ---


async def test_digest_not_more_often_than_every_five_minutes(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т62: проход через 30 с с новой пометкой запроса не даёт, через 5 минут - даёт."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    await tracked(raw_engine, tenant, shop, title="Первый", decision_reason="own_offer_missing")
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        assert len(texts(mock)) == 1
        await tracked(raw_engine, tenant, shop, title="Второй", decision_reason="own_offer_missing")
        await observe(deps)
        await digest(deps, 30)
        assert len(texts(mock)) == 1
        await digest(deps, 300)
        sent = texts(mock)
    assert len(sent) == 2
    assert "«Второй»" in sent[1]
    assert "«Первый»" not in sent[1]


async def test_jitter_is_per_product_and_kind(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т63: тот же вид у товара через 30 минут не приходит, через 61 - приходит; другой - сразу."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    pid = await tracked(
        raw_engine, tenant, shop, title="Лампа", decision_reason="own_offer_missing"
    )
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        assert len(texts(mock)) == 1
        await decide(deps, tenant, pid, "undercut_first")
        await observe(deps, 600)
        await decide(deps, tenant, pid, "own_offer_missing")
        await observe(deps, 600)
        await digest(deps, 301)  # прошло около 25 минут
        assert len(texts(mock)) == 1
        row = await notice(raw_engine, tenant, pid, K.OWN_OFFER_MISSING)
        assert row is not None
        assert row["handled"] is True
        # другой вид у того же товара приходит
        async with deps.database.tenant(tenant) as scope:
            await scope.products.set_refusal(
                pid,
                reason="permanent:preorder",
                since=clock_of(deps).now,
                fingerprint=None,
                retry_at=None,
            )
            await scope.commit()
        await observe(deps)
        await digest(deps, 301)
        sent = texts(mock)
        assert len(sent) == 2
        assert "запись цены отклонена" in sent[1]
        assert "своего магазина" not in sent[1]
        # через час после первой отправки тот же вид приходит
        await decide(deps, tenant, pid, "undercut_first")
        await observe(deps, 600)
        await decide(deps, tenant, pid, "own_offer_missing")
        await observe(deps, 3600)
        await digest(deps, 301)
        sent = texts(mock)
    assert len(sent) == 3
    assert "своего магазина нет в карточке" in sent[2]


# --- Т64, Т65 ---


@pytest.mark.parametrize("reason", ["own_offer_missing", "bounds_missing", "competitors_unseen"])
async def test_decision_states_are_silent_in_dry_run_and_after_switch_to_live(
    deps: ApiDeps, raw_engine: AsyncEngine, reason: str
) -> None:
    """Т64: Г8, Г10, Г11 в «Проверке без записи» не приходят и после перевода в «Работает»."""
    tenant, shop = await setup(deps, raw_engine, bot_mode="dry_run")
    await enable_all(deps, tenant)
    await seed(deps)
    await tracked(raw_engine, tenant, shop, decision_reason=reason)
    await observe(deps)
    with telegram() as mock:
        await digest(deps, 601)
        await set_shop(raw_engine, shop, bot_mode="live")
        await observe(deps)
        await digest(deps, 301)
        await observe(deps, 301)
        await digest(deps, 301)
        assert texts(mock) == []


async def test_bounds_missing_waits_ten_minutes(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т65: Г10 - состояние 9 минут не приходит, 10 минут приходит."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    await tracked(raw_engine, tenant, shop, decision_reason="bounds_missing")
    await observe(deps, 0)  # seen_at - момент этого прохода
    with telegram() as mock:
        await digest(deps, 9 * 60)
        assert texts(mock) == []
        # пустая сводка записала время; сбрасываем его, чтобы проверить границу 10 минут точно
        await sql_exec(raw_engine, "UPDATE notification_state SET digest_at = NULL")
        await digest(deps, 59)
        assert texts(mock) == []  # 9 минут 59 секунд
        await sql_exec(raw_engine, "UPDATE notification_state SET digest_at = NULL")
        await digest(deps, 1)
        sent = texts(mock)
    assert len(sent) == 1
    assert "не заданы границы цены" in sent[0]


# --- Т66, Т67 ---


async def test_telegram_failure_changes_nothing_and_next_pass_repeats(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т66: сбой Telegram - признаки, строки и время сводки прежние; следующий проход шлёт то же."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    other = await tracked(raw_engine, tenant, shop)
    applied = await write_change(deps, tenant, other, reason="no_competitors_raised_to_max")
    unconfirmed = await write_change(
        deps, tenant, other, result=PriceChangeResult.UNCONFIRMED, new_price=9400
    )
    await observe(deps)
    mock = respx.mock(assert_all_called=False)
    route = mock.post(url_of(T))
    route.side_effect = [httpx.Response(500), httpx.Response(200)]
    with mock:
        await digest(deps)
        assert len(texts(mock)) == 1  # попытка была
        flags = await change_flags(raw_engine, tenant)
        assert flags[applied] == ("applied", True)
        assert flags[unconfirmed] == ("unconfirmed", True)  # В3 возвращена в ожидание
        row = await notice(raw_engine, tenant, product, K.OWN_OFFER_MISSING)
        assert row is not None
        assert (row["handled"], row["sent_at"]) == (False, None)
        state = await state_row(raw_engine, tenant)
        assert state is not None
        assert state["digest_at"] is None
        await digest(deps, 30)
        sent = texts(mock)
    assert len(sent) == 2
    assert sent[1] == sent[0]
    assert "своего магазина нет в карточке" in sent[1]
    assert "рекомендованная цена — конкурентов нет" in sent[1]
    assert "итог записи цены неизвестен" in sent[1]
    flags = await change_flags(raw_engine, tenant)
    assert flags[applied] == ("applied", False)
    assert flags[unconfirmed] == ("unconfirmed", False)


async def test_without_telegram_everything_is_dropped(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т67: Telegram не настроен - признаки сняты, строки погашены; после настройки старого нет."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    change = await write_change(deps, tenant, product, reason="no_competitors_raised_to_max")
    await observe(deps)
    await sql_exec(raw_engine, "DELETE FROM telegram_settings WHERE tenant_id = :t", t=tenant)
    with telegram() as mock:
        await digest(deps)
        assert texts(mock) == []
    assert (await change_flags(raw_engine, tenant))[change] == ("applied", False)
    row = await notice(raw_engine, tenant, product, K.OWN_OFFER_MISSING)
    assert row is not None
    assert row["handled"] is True
    assert row["sent_at"] is None  # П35: без Telegram `sent_at` не ставится
    rec = await notice(raw_engine, tenant, product, K.RECOMMENDED_NO_COMPETITORS)
    assert rec is None or rec["sent_at"] is None
    await save_telegram(deps, tenant)
    with telegram() as mock:
        await observe(deps, 301)
        await digest(deps, 301)
        assert texts(mock) == []
        clock_of(deps).advance(600)
        await write_change(deps, tenant, product, reason="no_competitors_raised_to_max")
        await observe(deps)
        await digest(deps)
        sent = texts(mock)
        assert len(sent) == 1
        assert "конкурентов нет" in sent[0]
        assert "своего магазина нет в карточке" not in sent[0]


async def test_final_outcome_does_not_set_sent_at(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т93: при `final` (400) сводка гасит пометки без `sent_at`; новая запись Г1 приходит."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    change = await write_change(deps, tenant, product, reason="no_competitors_raised_to_max")
    await observe(deps)
    with telegram() as mock:
        mock.post(url_of(T)).mock(return_value=httpx.Response(400))
        await digest(deps)
        assert len(mock.calls) == 1
    assert (await change_flags(raw_engine, tenant))[change] == ("applied", False)
    row = await notice(raw_engine, tenant, product, K.OWN_OFFER_MISSING)
    assert row is not None
    assert row["handled"] is True
    assert row["sent_at"] is None
    rec = await notice(raw_engine, tenant, product, K.RECOMMENDED_NO_COMPETITORS)
    assert rec is None or rec["sent_at"] is None
    with telegram() as mock:
        clock_of(deps).advance(600)
        await write_change(deps, tenant, product, reason="no_competitors_raised_to_max")
        await observe(deps)
        await digest(deps)
        sent = texts(mock)
        assert len(sent) == 1
        assert "конкурентов нет" in sent[0]
        assert "своего магазина нет в карточке" not in sent[0]


# --- Т44 ---


async def test_out_of_bounds_is_a_separate_message_not_in_digest(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т44: Г9 не попадает в текст сводки, даже когда у того же товара есть пометка сводки."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    await tracked(
        raw_engine,
        tenant,
        shop,
        title="Чехол",
        decision_reason="out_of_bounds",
        current_price=8500,
        refusal_reason="permanent:preorder",
    )
    with telegram() as mock:
        await cycle(deps)
        alone = texts(mock)
        assert len(alone) == 1
        assert "ниже минимальной" in alone[0]  # отдельное сообщение Г9
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 2
    summary = sent[1]
    assert "запись цены отклонена" in summary
    assert "ниже минимальной" not in summary
    assert "вне границ" not in summary
    assert "8500" not in summary


async def test_skipped_check_after_digest_gives_no_new_message(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Пропуск проверки после сводки о том же состоянии нового сообщения не даёт."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    pid = await tracked(raw_engine, tenant, shop, decision_reason="own_offer_missing")
    await observe(deps)
    with telegram() as mock:
        await digest(deps)
        await skip(deps, tenant, pid, SkipReason.KASPI_ERROR)
        await observe(deps)
        await digest(deps, 301)
        assert len(texts(mock)) == 1


def test_new_kinds_are_nineteen() -> None:
    assert len(NEW_KINDS) == 19
