"""Т29-Т36 этапа 30: состояния магазина Б2-Б4 (ADR 0049)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import httpx
import pytest
from api_notices_testing import (
    choose_at,
    seed,
    set_shop,
    setup,
    shop_columns,
    shop_pass,
    telegram,
    texts,
    tracked,
)
from api_notify_testing import T, clock_of, sent_messages, url_of
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    raw_engine,
    redis_client,
    redis_prefix,
)
from sqlalchemy.ext.asyncio import AsyncEngine

from kaspisa.api import ApiDeps
from kaspisa.api.notice_steps import notice_pass, notify_shop_states
from kaspisa.api.notices import Warmup
from kaspisa.api.telegram import (
    text_awaiting_code,
    text_catalog_stale,
    text_reauth,
    text_worker_idle,
)
from kaspisa.db import NotificationKind, TenantId

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
MIN = 60


def minutes(deps: ApiDeps, value: float) -> datetime:
    """Момент «value минут назад» по часам API."""
    return clock_of(deps).now - timedelta(minutes=value)


# --- Т29, Т30, Т36 ---


async def test_reauth_comes_after_ten_minutes_once_per_episode(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т29: 9 минут - нет; 10 - одно сообщение; потом нет; новый эпизод - новое."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=minutes(deps, 9),
    )
    with telegram() as mock:
        await shop_pass(deps, 0)
        assert sent_messages(mock) == []
        await shop_pass(deps, 60)  # ровно 10 минут
        assert texts(mock) == [text_reauth("12345")]
        await shop_pass(deps)
        await shop_pass(deps, 600)
        assert len(sent_messages(mock)) == 1
        await set_shop(raw_engine, shop, connection_changed_at=minutes(deps, 11))
        await shop_pass(deps, 0)
        assert texts(mock) == [text_reauth("12345")] * 2
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 2
    changed = await shop_columns(raw_engine, shop)
    assert changed["reauth_notified_at"] == changed["connection_changed_at"]


async def test_awaiting_code_comes_after_ten_minutes_once_per_episode(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Б2, магазин ждёт код из письма: 9 минут - нет, 10 - одно; новый вход - новый эпизод."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="awaiting_code",
        connection_changed_at=minutes(deps, 9),
    )
    with telegram() as mock:
        await shop_pass(deps, 0)
        assert sent_messages(mock) == []  # продавец ещё может вводить код
        await shop_pass(deps, 60)  # ровно 10 минут
        assert texts(mock) == [text_awaiting_code("12345")]
        await shop_pass(deps)
        await shop_pass(deps, 24 * 3600)
        assert len(sent_messages(mock)) == 1
        await set_shop(raw_engine, shop, connection_changed_at=minutes(deps, 11))
        await shop_pass(deps, 0)
        assert texts(mock) == [text_awaiting_code("12345")] * 2
    changed = await shop_columns(raw_engine, shop)
    assert changed["reauth_notified_at"] == changed["connection_changed_at"]


async def test_code_entered_within_ten_minutes_sends_nothing(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Продавец ввёл код раньше 10 минут: сообщения нет ни сразу, ни позже."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="awaiting_code",
        connection_changed_at=minutes(deps, 5),
    )
    with telegram() as mock:
        await shop_pass(deps, 0)
        now = clock_of(deps).now
        await set_shop(
            raw_engine,
            shop,
            connection_state="connected",
            connection_changed_at=now,
            worker_seen_at=now,
        )
        await shop_pass(deps, 600)
        assert sent_messages(mock) == []


@pytest.mark.parametrize("state", ["not_connected", "connected"])
async def test_other_connection_states_do_not_ask_for_login(
    deps: ApiDeps, raw_engine: AsyncEngine, state: str
) -> None:
    """Б2 не относится к магазину без входа и к подключённому."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state=state,
        connection_changed_at=minutes(deps, 60),
        worker_seen_at=clock_of(deps).now,
    )
    with telegram() as mock:
        await shop_pass(deps, 0)
        assert sent_messages(mock) == []


def test_texts_of_shop_states() -> None:
    assert text_awaiting_code("12345") == (
        "kaspisa: магазин 12345: Kaspi прислал код на почту кабинета и ждёт его. Бот не "
        "проверяет товары, пока вы не введёте код на странице «Настройки магазина». Если код "
        "устарел, нажмите там «Отправить код ещё раз»."
    )
    assert text_reauth("12345") == (
        "kaspisa: магазин 12345: нужен повторный вход в Kaspi. Бот не проверяет товары, "
        "пока вы не войдёте заново на странице «Настройки магазина»."
    )
    assert text_worker_idle("12345") == (
        "kaspisa: магазин 12345: обработчик не работает больше 15 минут, товары не "
        "проверяются. Проверьте, что сервис запущен (docker compose ps)."
    )
    assert text_catalog_stale("12345") == (
        "kaspisa: магазин 12345: каталог не обновлялся больше 2 суток, последняя загрузка "
        "не удалась. Обновите каталог на странице «Товары»."
    )


@pytest.mark.parametrize("login_halt_reported", [True, False])
async def test_reauth_is_silent_when_halt_for_login_errors_is_reported(
    deps: ApiDeps, raw_engine: AsyncEngine, login_halt_reported: bool
) -> None:
    """Т30: при `login_errors` и включённом Б1 - нет; при выключенном Б1 - есть."""
    tenant, shop = await setup(deps, raw_engine)
    if not login_halt_reported:
        await choose_at(deps, tenant, K.BOT_HALTED, False, minutes(deps, 60 * 24))
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=minutes(deps, 20),
        halt_reason="login_errors",
        halted_at=minutes(deps, 20),
    )
    with telegram() as mock:
        await shop_pass(deps)
        assert len(sent_messages(mock)) == (0 if login_halt_reported else 1)
    changed = await shop_columns(raw_engine, shop)
    assert changed["reauth_notified_at"] == changed["connection_changed_at"]  # эпизод погашен


async def test_reauth_failure_keeps_key_empty_and_retries(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т36: сбой Telegram - ключ не записан, следующий проход отправляет."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=minutes(deps, 11),
    )
    with telegram() as mock:
        route = mock.post(url_of(T)).mock(
            side_effect=[httpx.Response(500), httpx.Response(500), httpx.Response(200)]
        )
        await shop_pass(deps)
        assert route.call_count == 1
        assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is None
        await shop_pass(deps, 25 * 3600)  # П4: по возрасту эпизод не гасится
        assert route.call_count == 2
        assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is None
        await shop_pass(deps)
        assert route.call_count == 3
        changed = await shop_columns(raw_engine, shop)
        assert changed["reauth_notified_at"] == changed["connection_changed_at"]
        await shop_pass(deps)
        assert route.call_count == 3


async def test_reauth_condition_gone_before_delivery_sends_nothing(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т92: состояние кончилось до удачной отправки - запроса нет, ключ пуст."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=minutes(deps, 11),
    )
    with telegram() as mock:
        route = mock.post(url_of(T)).mock(side_effect=[httpx.Response(500), httpx.Response(200)])
        await shop_pass(deps)
        assert route.call_count == 1
        now = clock_of(deps).now
        await set_shop(
            raw_engine,
            shop,
            connection_state="connected",
            connection_changed_at=now,
            worker_seen_at=now,
        )
        await shop_pass(deps)
        assert route.call_count == 1
    assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is None


async def test_episode_older_than_a_day_is_still_sent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т87 (П4): эпизод Б2 старше 24 часов отправляется один раз, по возрасту не гасится."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=clock_of(deps).now - timedelta(hours=26),
    )
    with telegram() as mock:
        await shop_pass(deps)
        assert texts(mock) == [text_reauth("12345")]
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 1
    assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is not None


async def test_worker_idle_with_old_mark_is_sent_when_condition_turns_true(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т88 (П4): Б3 со старой отметкой: бот «Выключен» - тишина; «Работает» - одно сообщение."""
    tenant, shop = await setup(deps, raw_engine, city_id="750000000", bot_mode="off")
    await tracked(raw_engine, tenant, shop)
    await seed(deps)
    seen = clock_of(deps).now - timedelta(days=3)
    await set_shop(raw_engine, shop, worker_seen_at=seen)
    with telegram() as mock:
        await shop_pass(deps)
        assert sent_messages(mock) == []
        assert (await shop_columns(raw_engine, shop))["idle_notified_at"] is None
        await set_shop(raw_engine, shop, bot_mode="live")
        await shop_pass(deps)
        assert texts(mock) == [text_worker_idle("12345")]
        assert (await shop_columns(raw_engine, shop))["idle_notified_at"] == seen
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 1


async def test_catalog_stale_with_late_failure_is_sent(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т89 (П4): Б4, поздний сбой: без `catalog_retry_at` тишина, с ним одно сообщение."""
    tenant, shop = await setup(deps, raw_engine)
    await choose_at(deps, tenant, K.CATALOG_STALE, True, minutes(deps, 60 * 24 * 10))
    await seed(deps)
    clock = clock_of(deps)
    await set_shop(
        raw_engine,
        shop,
        catalog_synced_at=clock.now - timedelta(days=3, hours=1),
        worker_seen_at=clock.now,
    )
    with telegram() as mock:
        await shop_pass(deps, 0)
        assert sent_messages(mock) == []
        await set_shop(raw_engine, shop, catalog_retry_at=clock.now + timedelta(hours=1))
        await shop_pass(deps, 0)
        assert texts(mock) == [text_catalog_stale("12345")]
        assert (await shop_columns(raw_engine, shop))["catalog_notified_at"] is not None
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 1


async def test_no_settings_silences_episode(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """П5: Telegram не настроен - эпизод гасится, после настройки старое не приходит."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    async with deps.database.tenant(tenant) as scope:
        await scope.telegram.delete()
        await scope.commit()
    await set_shop(
        raw_engine,
        shop,
        connection_state="reauth_required",
        connection_changed_at=minutes(deps, 11),
    )
    with telegram() as mock:
        await shop_pass(deps)
        assert sent_messages(mock) == []
    assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is not None


# --- Т31, Т32, Т33 ---


async def _idle_setup(deps: ApiDeps, raw: AsyncEngine) -> tuple[TenantId, uuid.UUID]:
    tenant, shop_id = await setup(deps, raw, city_id="750000000")
    await tracked(raw, tenant, shop_id)
    await seed(deps)
    return tenant, shop_id


async def test_worker_idle_after_fifteen_minutes_once_without_resume_message(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т31: 14 минут - нет; 15 - одно; обновилась и снова устарела - новое; «возобновилось» нет."""
    _, shop = await _idle_setup(deps, raw_engine)
    clock = clock_of(deps)
    await set_shop(raw_engine, shop, worker_seen_at=clock.now - timedelta(minutes=14))
    with telegram() as mock:
        await shop_pass(deps, 0)
        assert sent_messages(mock) == []
        await shop_pass(deps, 60)
        assert texts(mock) == [text_worker_idle("12345")]
        await shop_pass(deps)
        await shop_pass(deps, 300)
        assert len(sent_messages(mock)) == 1
        await set_shop(raw_engine, shop, worker_seen_at=clock.now)  # обработчик ожил
        await shop_pass(deps, 30)
        assert len(sent_messages(mock)) == 1  # о возобновлении не сообщается
        await shop_pass(deps, 15 * MIN)
        assert texts(mock) == [text_worker_idle("12345")] * 2
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 2


@pytest.mark.parametrize("variant", ["off", "halted", "no_products", "no_city", "reauth"])
async def test_worker_idle_conditions(deps: ApiDeps, raw_engine: AsyncEngine, variant: str) -> None:
    """Т32: нет при режиме «Выключен», остановке, без товаров, без города, при `reauth_required`."""
    tenant, shop = await setup(
        deps,
        raw_engine,
        city_id="750000000",
        **({"bot_mode": "off"} if variant == "off" else {}),
    )
    if variant != "no_products":
        await tracked(raw_engine, tenant, shop)
    await seed(deps)
    clock = clock_of(deps)
    changes: dict[str, object] = {"worker_seen_at": clock.now - timedelta(minutes=30)}
    if variant == "no_city":
        changes["city_id"] = None
    if variant == "halted":
        changes |= {"halt_reason": "write_errors", "halted_at": clock.now}
    if variant == "reauth":
        changes |= {
            "connection_state": "reauth_required",
            "connection_changed_at": clock.now - timedelta(minutes=1),
        }
    await set_shop(raw_engine, shop, **changes)
    with telegram() as mock:
        await shop_pass(deps)
        assert sent_messages(mock) == []


def test_warmup_rules() -> None:
    """П15: 120 с после запуска; разрыв больше 90 с между проходами начинает заново."""
    start = datetime(2026, 12, 8, 10, 0)
    warmup = Warmup()
    assert warmup.ready(start) is False
    assert warmup.ready(start + timedelta(seconds=90)) is False
    assert warmup.ready(start + timedelta(seconds=120)) is True
    assert warmup.ready(start + timedelta(seconds=150)) is True
    assert warmup.ready(start + timedelta(seconds=241)) is False  # разрыв 91 с
    assert warmup.ready(start + timedelta(seconds=271)) is False
    assert warmup.ready(start + timedelta(seconds=361)) is True


@pytest.mark.parametrize("alive_again", [True, False])
async def test_worker_idle_waits_out_warmup_after_sleep(
    deps: ApiDeps, raw_engine: AsyncEngine, alive_again: bool
) -> None:
    """Т33: разрыв больше 90 с начинает прогрев; обновлённая отметка сообщения не даёт."""
    _, shop = await _idle_setup(deps, raw_engine)
    clock = clock_of(deps)
    warmup = Warmup()
    with telegram() as mock:
        await notice_pass(deps, warmup)  # запуск
        clock.advance(20 * MIN)  # компьютер спал
        await notice_pass(deps, warmup)  # прогрев начинается заново
        if alive_again:
            await set_shop(raw_engine, shop, worker_seen_at=clock.now)
        for _ in range(3):
            clock.advance(30)
            await notice_pass(deps, warmup)
            assert sent_messages(mock) == []  # 90 с прогрева
        clock.advance(30)
        await notice_pass(deps, warmup)
        assert len(sent_messages(mock)) == (0 if alive_again else 1)


# --- Т34 ---


async def test_catalog_stale_once_per_failure(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т34: один раз; после удачной загрузки и новой двухсуточной неудачи - снова."""
    tenant, shop = await setup(deps, raw_engine)
    await choose_at(deps, tenant, K.CATALOG_STALE, True, minutes(deps, 60 * 24 * 30))
    await seed(deps)
    clock = clock_of(deps)
    await set_shop(raw_engine, shop, catalog_synced_at=clock.now - timedelta(days=2, hours=1))
    with telegram() as mock:
        await shop_pass(deps)
        assert sent_messages(mock) == []  # нет `catalog_retry_at`: загрузка не провалена
        await set_shop(raw_engine, shop, catalog_retry_at=clock.now + timedelta(hours=1))
        await shop_pass(deps)
        assert texts(mock) == [text_catalog_stale("12345")]
        await shop_pass(deps)
        await shop_pass(deps, 3600)
        assert len(sent_messages(mock)) == 1
        await set_shop(raw_engine, shop, catalog_synced_at=clock.now, catalog_retry_at=None)
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 1
        clock.advance(2 * 24 * 3600 + 3600)  # новая неудача: с загрузки прошло больше 2 суток
        await set_shop(raw_engine, shop, catalog_retry_at=clock.now + timedelta(hours=1))
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 2
        await shop_pass(deps)
        assert len(sent_messages(mock)) == 2


# --- Т35 ---


async def _start_episode(
    deps: ApiDeps, raw: AsyncEngine, shop: uuid.UUID, kind: NotificationKind
) -> str:
    """Эпизод вида `kind` у уже посеянного магазина; возвращает столбец ключа."""
    now = clock_of(deps).now
    if kind is K.REAUTH_NEEDED:
        await set_shop(
            raw,
            shop,
            connection_state="reauth_required",
            connection_changed_at=now - timedelta(minutes=11),
        )
        return "reauth_notified_at"
    if kind is K.WORKER_IDLE:
        await set_shop(raw, shop, worker_seen_at=now - timedelta(minutes=16))
        return "idle_notified_at"
    await set_shop(
        raw,
        shop,
        catalog_retry_at=now + timedelta(hours=1),
        catalog_synced_at=now - timedelta(days=2, hours=1),
    )
    return "catalog_notified_at"


SHOP_KINDS = [K.REAUTH_NEEDED, K.WORKER_IDLE, K.CATALOG_STALE]


@pytest.mark.parametrize("mode", ["disabled", "enabled_after_start", "enabled"])
@pytest.mark.parametrize("kind", SHOP_KINDS, ids=[k.value for k in SHOP_KINDS])
async def test_shop_state_matrix(
    deps: ApiDeps, raw_engine: AsyncEngine, kind: NotificationKind, mode: str
) -> None:
    """Т35: выключен - запроса нет, ключ записан; включён после начала эпизода - запроса нет."""
    tenant, shop = await setup(deps, raw_engine, city_id="750000000")
    await tracked(raw_engine, tenant, shop)
    long_ago = minutes(deps, 60 * 24 * 30)
    if mode == "disabled":
        await choose_at(deps, tenant, kind, False, long_ago)
    elif mode == "enabled":
        await choose_at(deps, tenant, kind, True, long_ago)
    await seed(deps)
    column = await _start_episode(deps, raw_engine, shop, kind)
    if mode == "enabled_after_start":
        await choose_at(deps, tenant, kind, True, clock_of(deps).now)
    with telegram() as mock:
        await shop_pass(deps)
        sent = len(sent_messages(mock))
        await shop_pass(deps)
        assert len(sent_messages(mock)) == sent
    if mode == "enabled":
        assert sent == 1
    else:
        assert sent == 0
    assert (await shop_columns(raw_engine, shop))[column] is not None


async def test_catalog_stale_off_by_default(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Б4 выключен по умолчанию: без строки выбора сообщения нет, ключ записан."""
    _, shop = await setup(deps, raw_engine)
    await seed(deps)
    await _start_episode(deps, raw_engine, shop, K.CATALOG_STALE)
    with telegram() as mock:
        await shop_pass(deps)
        assert sent_messages(mock) == []
    assert (await shop_columns(raw_engine, shop))["catalog_notified_at"] is not None


async def test_shop_state_step_skips_unseeded_tenant(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """П3: у арендатора без посева шаг состояний магазина ничего не отправляет и не пишет."""
    _, shop = await setup(deps, raw_engine)
    await _start_episode(deps, raw_engine, shop, K.REAUTH_NEEDED)
    with telegram() as mock:
        await notify_shop_states(deps)
        assert sent_messages(mock) == []
    assert (await shop_columns(raw_engine, shop))["reauth_notified_at"] is None
