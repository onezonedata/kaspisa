"""Т17-Т22 этапа 30: выбор вида, умолчания, названия, состояния товара (ADR 0049)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import respx
from api_notify_testing import (
    T,
    notifier_of,
    owner,
    sent_messages,
    url_of,
)
from api_testing import (
    api_cipher,
    api_database_url,
    confirm_password,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.notices import product_states
from kaspisa.api.telegram import _KIND_TITLES, kind_allowed, text_disabled_list
from kaspisa.db import (
    NOTIFICATIONS_OFF_BY_DEFAULT,
    NoticeProduct,
    NotificationKind,
    NotificationSetting,
)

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
NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
OFF = {
    K.CATALOG_STALE,
    K.WRITE_UNCONFIRMED,
    K.CHECK_FAILING,
    K.CAPPED_AT_RECOMMENDED,
    K.BOUNDS_MISSING,
    K.COMPETITORS_UNSEEN,
    K.DAILY_SUMMARY,
}


def row(kind: NotificationKind, enabled: bool, changed_at: datetime) -> NotificationSetting:
    return NotificationSetting(
        tenant_id=uuid.uuid4(), kind=kind.value, enabled=enabled, changed_at=changed_at
    )


# --- Т17 ---


def test_off_by_default_set_is_the_seven_kinds() -> None:
    assert NOTIFICATIONS_OFF_BY_DEFAULT == OFF
    assert len(list(K)) == 28


@pytest.mark.parametrize("kind", list(K), ids=[k.value for k in K])
def test_kind_allowed_without_row_follows_default(kind: NotificationKind) -> None:
    """Т17: строки нет - включённый по умолчанию да, выключенный нет; время не мешает."""
    expected = kind not in OFF
    assert kind_allowed(kind, None, None) is expected
    assert kind_allowed(kind, None, NOW) is expected


def test_kind_allowed_with_row() -> None:
    """Т17: `enabled = false` - нет; граница `changed_at` строгая; без времени - да."""
    off = row(K.BOT_HALTED, False, NOW)
    assert kind_allowed(K.BOT_HALTED, off, None) is False
    assert kind_allowed(K.BOT_HALTED, off, NOW + timedelta(hours=1)) is False
    on = row(K.BOT_HALTED, True, NOW)
    assert kind_allowed(K.BOT_HALTED, on, NOW) is False
    assert kind_allowed(K.BOT_HALTED, on, NOW - timedelta(seconds=1)) is False
    assert kind_allowed(K.BOT_HALTED, on, NOW + timedelta(seconds=1)) is True
    assert kind_allowed(K.BOT_HALTED, on, None) is True
    # включённая строка у вида, выключенного по умолчанию, снимает умолчание
    enabled = row(K.DAILY_SUMMARY, True, NOW)
    assert kind_allowed(K.DAILY_SUMMARY, enabled, None) is True
    assert kind_allowed(K.DAILY_SUMMARY, enabled, NOW + timedelta(seconds=1)) is True


# --- Т18, Т19 ---


async def test_get_settings_gives_28_kinds_with_defaults(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т18: без строк 28 видов; семь выключенных по умолчанию - false, остальные - true."""
    client, _ = await owner(deps, raw_engine)
    response = await client.get(PATH)
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert len(settings) == 28
    assert settings == {k.value: k not in OFF for k in K}
    # литерал, а не константа кода: подмена одного вида при той же длине множества не пройдёт
    off_literal = {
        "catalog_stale",
        "write_unconfirmed",
        "check_failing",
        "capped_at_recommended",
        "bounds_missing",
        "competitors_unseen",
        "daily_summary",
    }
    assert {name for name, value in settings.items() if value is False} == off_literal


async def test_put_enables_off_by_default_without_password_or_message(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т19: включение вида, выключенного по умолчанию, - без пароля и без сообщения."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json={"settings": {"daily_summary": True}})
        assert response.status_code == 200
        assert route.call_count == 0
    assert response.json()["settings"]["daily_summary"] is True
    async with raw_engine.connect() as conn:
        found = await conn.execute(
            text("SELECT enabled FROM notification_setting WHERE tenant_id = :t"), {"t": tenant}
        )
        assert [r.enabled for r in found] == [True]
    assert (await client.get(PATH)).json()["settings"]["daily_summary"] is True


async def test_put_disabling_new_kind_sends_message_with_its_title(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т19: выключение нового вида шлёт сообщение с его названием, пароль не нужен."""
    client, _ = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json={"settings": {"price_out_of_bounds": False}})
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert len(messages) == 1
    assert "«Текущая цена вне границ»" in messages[0].text
    assert response.json()["settings"]["price_out_of_bounds"] is False


async def test_put_false_for_default_off_without_row_is_not_a_change(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т19: `false` для выключенного по умолчанию вида без строки - не изменение."""
    client, tenant = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url_of(T)).respond(200)
        response = await client.put(
            PATH, json={"settings": {"catalog_stale": False, "bounds_missing": False}}
        )
        assert response.status_code == 200
        assert route.call_count == 0
    async with raw_engine.connect() as conn:
        found = await conn.execute(
            text("SELECT count(*) FROM notification_setting WHERE tenant_id = :t"), {"t": tenant}
        )
        assert found.scalar_one() == 0
    assert response.json()["settings"]["catalog_stale"] is False


async def test_put_default_off_kind_mixed_with_disable_names_only_real_change(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т19: в сообщении только реально выключаемые виды."""
    client, _ = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(
            PATH, json={"settings": {"catalog_stale": False, "reauth_needed": False}}
        )
        assert response.status_code == 200
        messages = sent_messages(mock)
    assert len(messages) == 1
    assert "«Нужен повторный вход в Kaspi»" in messages[0].text
    assert "Каталог не обновился" not in messages[0].text


# --- Т20 ---


def test_every_kind_has_a_title() -> None:
    """Т20: у каждого вида есть название, названия различны."""
    assert set(_KIND_TITLES) == set(K)
    assert len(set(_KIND_TITLES.values())) == len(_KIND_TITLES)


def test_disabled_list_does_not_name_default_off_kind_without_row() -> None:
    """Т20: список выключенных называет только переданные виды."""
    message = text_disabled_list([K.BOT_HALTED])
    assert "«Бот остановлен»" in message
    for kind in OFF:
        assert _KIND_TITLES[kind] not in message


async def test_telegram_save_lists_only_stored_disabled_kinds(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т20: сохранение Telegram не называет выключенный по умолчанию вид без строки."""
    client, _ = await owner(deps, raw_engine)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url_of(T)).respond(200)
        response = await client.put(PATH, json={"settings": {"bot_halted": False}})
        assert response.status_code == 200
        before = len(sent_messages(mock))
        await confirm_password(client)
        saved = await client.put(
            "/api/notifications/telegram", json={"token": None, "chat_id": "43"}
        )
        assert saved.status_code == 200
        await notifier_of(deps).drain()
        messages = sent_messages(mock)[before:]
    listing = [m.text for m in messages if "Сейчас выключены" in m.text]
    assert len(listing) == 1
    assert "«Бот остановлен»" in listing[0]
    for kind in OFF:
        assert _KIND_TITLES[kind] not in listing[0]


# --- Т21, Т22: product_states ---


def prod(**values: Any) -> NoticeProduct:
    base: dict[str, Any] = {
        "id": 1,
        "shop_id": uuid.uuid4(),
        "sku": "1001",
        "title": "Чехол",
        "tracked": True,
        "min_price": 9000,
        "max_price": 14000,
        "current_price": 10000,
        "decision_reason": None,
        "decision_place": None,
        "skip_reason": None,
        "skip_since": None,
        "refusal_reason": None,
    }
    base.update(values)
    return NoticeProduct(**base)


STATE_KINDS = [
    K.WRITE_REFUSED,
    K.PRODUCT_MISSING,
    K.CHECK_FAILING,
    K.OWN_OFFER_MISSING,
    K.PRICE_OUT_OF_BOUNDS,
    K.BOUNDS_MISSING,
    K.COMPETITORS_UNSEEN,
]
LONG = NOW - timedelta(minutes=40)


def only(states: dict[NotificationKind, bool | None], **expected: bool | None) -> None:
    """Проверяет перечисленные виды (по значению перечисления), остальные не смотрит."""
    for name, value in expected.items():
        assert states[NotificationKind(name)] is value, name


def test_states_cover_exactly_the_seven_kinds() -> None:
    assert set(product_states(prod(), NOW)) == set(STATE_KINDS)


@pytest.mark.parametrize(
    ("changes", "kind", "expected"),
    [
        # В2
        ({"refusal_reason": "preorder"}, K.WRITE_REFUSED, True),
        ({"refusal_reason": "permanent:preorder"}, K.WRITE_REFUSED, True),
        ({"refusal_reason": "stale_listing"}, K.WRITE_REFUSED, True),
        ({"refusal_reason": "archived"}, K.WRITE_REFUSED, False),
        ({"refusal_reason": "permanent:archived"}, K.WRITE_REFUSED, False),
        ({"refusal_reason": "stock_counted"}, K.WRITE_REFUSED, False),
        ({"refusal_reason": None}, K.WRITE_REFUSED, False),
        # В4
        ({"skip_reason": "listing_missing", "skip_since": NOW}, K.PRODUCT_MISSING, True),
        ({"refusal_reason": "archived"}, K.PRODUCT_MISSING, True),
        ({"refusal_reason": "permanent:archived"}, K.PRODUCT_MISSING, True),
        ({"decision_reason": "undercut_first"}, K.PRODUCT_MISSING, False),
        # В5
        ({"skip_reason": "kaspi_error", "skip_since": LONG}, K.CHECK_FAILING, True),
        ({"skip_reason": "response_format", "skip_since": LONG}, K.CHECK_FAILING, True),
        ({"skip_reason": "own_price_unknown", "skip_since": LONG}, K.CHECK_FAILING, True),
        ({"skip_reason": "engine_rejected", "skip_since": LONG}, K.CHECK_FAILING, True),
        ({"decision_reason": "undercut_first"}, K.CHECK_FAILING, False),
        ({"skip_reason": "listing_missing", "skip_since": NOW}, K.CHECK_FAILING, False),
        # Г8, Г10, Г11
        ({"decision_reason": "own_offer_missing"}, K.OWN_OFFER_MISSING, True),
        ({"decision_reason": "undercut_first"}, K.OWN_OFFER_MISSING, False),
        ({"decision_reason": "bounds_missing"}, K.BOUNDS_MISSING, True),
        ({"decision_reason": "undercut_first"}, K.BOUNDS_MISSING, False),
        ({"decision_reason": "competitors_unseen"}, K.COMPETITORS_UNSEEN, True),
        ({"decision_reason": "undercut_first"}, K.COMPETITORS_UNSEEN, False),
        # Г9
        (
            {"decision_reason": "out_of_bounds", "current_price": 8500},
            K.PRICE_OUT_OF_BOUNDS,
            True,
        ),
        (
            {"decision_reason": "out_of_bounds", "current_price": 15000},
            K.PRICE_OUT_OF_BOUNDS,
            True,
        ),
        ({"decision_reason": "undercut_first"}, K.PRICE_OUT_OF_BOUNDS, False),
    ],
)
def test_product_states_matrix(
    changes: dict[str, Any], kind: NotificationKind, expected: bool
) -> None:
    """Т21: каждое условие «да» и «нет» таблицы П17."""
    assert product_states(prod(**changes), NOW)[kind] is expected


def test_archived_is_missing_not_refused() -> None:
    """Т21: `archived` - В4 «да», В2 «нет»; `permanent:preorder` - В2 «да»."""
    archived = product_states(prod(refusal_reason="permanent:archived"), NOW)
    only(archived, product_missing=True, write_refused=False)
    preorder = product_states(prod(refusal_reason="permanent:preorder"), NOW)
    only(preorder, write_refused=True)


def test_untracked_product_is_no_in_all_seven() -> None:
    """Т21: неотслеживаемый товар - все семь видов «нет»."""
    states = product_states(
        prod(
            tracked=False,
            decision_reason="out_of_bounds",
            current_price=1,
            refusal_reason="preorder",
            skip_reason=None,
        ),
        NOW,
    )
    assert states == {kind: False for kind in STATE_KINDS}


def test_product_without_decision_and_skip_is_unknown() -> None:
    """Т21: без решения и без причины пропуска Г8-Г11, В4, В5 - «неизвестно»."""
    states = product_states(prod(), NOW)
    only(
        states,
        own_offer_missing=None,
        price_out_of_bounds=None,
        bounds_missing=None,
        competitors_unseen=None,
        product_missing=None,
        check_failing=None,
        write_refused=False,
    )


def test_kaspi_error_skip_hides_decision_states() -> None:
    """Т21: `kaspi_error` - Г8-Г11 и В4 «неизвестно» (решение обнулено пропуском)."""
    states = product_states(prod(skip_reason="kaspi_error", skip_since=NOW), NOW)
    only(
        states,
        own_offer_missing=None,
        price_out_of_bounds=None,
        bounds_missing=None,
        competitors_unseen=None,
        product_missing=None,
    )


def test_listing_missing_skip_is_unknown_for_decisions_and_no_for_check() -> None:
    """Т21: `listing_missing` - Г8-Г11 «неизвестно», В5 «нет»."""
    states = product_states(prod(skip_reason="listing_missing", skip_since=NOW), NOW)
    only(
        states,
        own_offer_missing=None,
        price_out_of_bounds=None,
        bounds_missing=None,
        competitors_unseen=None,
        check_failing=False,
        product_missing=True,
    )


@pytest.mark.parametrize(("minutes", "expected"), [(29, None), (30, True), (31, True), (0, None)])
def test_check_failing_needs_30_minute_series(minutes: int, expected: bool | None) -> None:
    """Т22: серия 29 минут - «неизвестно», 30 - «да»."""
    product = prod(skip_reason="kaspi_error", skip_since=NOW - timedelta(minutes=minutes))
    assert product_states(product, NOW)[K.CHECK_FAILING] is expected


@pytest.mark.parametrize(
    "changes",
    [
        {"current_price": 9000},
        {"current_price": 14000},
        {"current_price": 12000},
        {"current_price": 8000, "min_price": None},
        {"current_price": 20000, "max_price": None},
        {"current_price": None},
    ],
)
def test_out_of_bounds_needs_a_violated_bound(changes: dict[str, Any]) -> None:
    """Т22: Г9 при `out_of_bounds` и цене в границах или незаданной границе - «нет»."""
    product = prod(decision_reason="out_of_bounds", **changes)
    assert product_states(product, NOW)[K.PRICE_OUT_OF_BOUNDS] is False
