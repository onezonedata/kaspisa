"""Граничные случаи цикла с правилом бонусов (ADR 0048): срок ожидания карточки, окно квоты пробы,
страница из 19 продавцов при `total` больше 20, прежнее поведение товара без перестановки."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from bonus_testing import STEP_PAGE, add_sent, check, decision, journal, marks, set_marks, setup
from redis.asyncio import Redis
from worker_testing import (
    Rig,
    fetch,
    redis_client,
    redis_prefix,
    rig,
    worker_cipher,
    worker_database_url,
)
from writer_testing import add_sent_rows

CHECK_GAP = 61  # столько секунд проходит перед проверкой в `check`
HALF_QUOTA = 125  # половина лимита 250 изменений за окно (ADR 0048)
QUOTA_WINDOW_SECONDS = 1800


@pytest.mark.parametrize(
    ("age_seconds", "reason"), [(899, "bonus_card_stale"), (901, "undercut_first")]
)
async def test_card_wait_ends_after_900_seconds(
    rig: Rig, redis_client: Redis, redis_prefix: str, age_seconds: int, reason: str
) -> None:
    """Ожидание карточки: запись отправлена 899 с назад - ждём, 901 с назад - обычное решение."""
    p = await setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1217)
    await add_sent(p, "bonus_step_down", 1218, 1217, minutes_ago=(age_seconds - CHECK_GAP) / 60)
    await check(p)
    assert (await decision(p))[0] == reason


async def test_dry_run_rows_do_not_hold_the_card(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Строка режима «без записи» ничего не отправляла: ожидания карточки не вызывает."""
    p = await setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1217)
    await add_sent(p, "bonus_step_down", 1218, 1217, minutes_ago=3, result="dry_run")
    await check(p)
    assert (await decision(p))[0] == "undercut_first"


async def test_probe_counts_only_sends_inside_quota_window(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Пауза пробы считает отправки за окно квоты: 125 отправок старше 30 минут её не вызывают."""
    half = HALF_QUOTA
    p = await setup(
        rig,
        redis_client,
        redis_prefix,
        [("own", 1111), ("K", 1220), ("GOLD", 1219)],
        price=1111,
    )
    await add_sent_rows(
        p.rig,
        p.shop,
        half,
        p.clock.now - timedelta(seconds=QUOTA_WINDOW_SECONDS + 300),
        result="applied",
    )
    await add_sent(p, "bonus_step_down", 1112, 1111, minutes_ago=20)
    await check(p)
    assert (await journal(p))[-1][1] == "bonus_probe_up"


async def test_probe_pause_counts_other_products_of_the_shop(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Квота общая на магазин: отправки других товаров тоже ставят пробу на паузу."""
    half = HALF_QUOTA
    p = await setup(
        rig,
        redis_client,
        redis_prefix,
        [("own", 1111), ("K", 1220), ("GOLD", 1219)],
        price=1111,
    )
    await add_sent_rows(
        p.rig, p.shop, half - 1, p.clock.now - timedelta(minutes=5), result="unconfirmed"
    )
    await add_sent(p, "bonus_step_down", 1112, 1111, minutes_ago=20)
    await check(p)
    assert (await decision(p))[0] == "bonus_probe_paused"


async def test_probe_paused_does_not_write_price(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Пауза пробы - решение «не менять»: Kaspi цену не получает, метки сохраняются."""
    half = HALF_QUOTA
    p = await setup(
        rig,
        redis_client,
        redis_prefix,
        [("own", 1111), ("K", 1220), ("GOLD", 1219)],
        price=1111,
        dry_run=False,
    )
    await set_marks(p, [{"merchant_id": "ghost", "price": 5000, "min_price": 1100}])
    await add_sent_rows(
        p.rig, p.shop, half - 1, p.clock.now - timedelta(minutes=5), result="applied"
    )
    await add_sent(p, "bonus_step_down", 1112, 1111, minutes_ago=20)
    await check(p)
    assert p.client.sent == []
    assert (await decision(p))[0] == "bonus_probe_paused"


@pytest.mark.parametrize("with_own", [True, False])
async def test_nineteen_rows_with_hidden_seller_count_and_twenty_plus(
    rig: Rig, redis_client: Redis, redis_prefix: str, with_own: bool
) -> None:
    """На странице 19 продавцов, `total` 22: «20+» ставится по размеру страницы, а не по числу
    строк (ложного «19+» нет); конкуренты - из `total` без своего магазина."""
    rows = [(f"s{i}", 1300 + i) for i in range(19)]
    if with_own:
        rows[6] = ("own", 1306)
    p = await setup(rig, redis_client, redis_prefix, rows, price=1306, total=22)
    await check(p)
    stored = await fetch(
        rig,
        "SELECT position, position_over, competitors_count FROM product WHERE id=:i",
        i=p.product_id,
    )
    if with_own:
        assert stored == [(7, None, 21)]
    else:
        assert stored == [(None, 20, 22)]
        assert (await decision(p))[0] == "own_offer_missing"


@pytest.mark.parametrize("total", [20, 21])
async def test_nineteen_rows_without_own_total_around_page_size(
    rig: Rig, redis_client: Redis, redis_prefix: str, total: int
) -> None:
    """19 строк без своего: `total` 21 - «20+», `total` 20 - карточка короче страницы, «20+» нет."""
    rows = [(f"s{i}", 1300 + i) for i in range(19)]
    p = await setup(rig, redis_client, redis_prefix, rows, price=1306, total=total)
    await check(p)
    stored = await fetch(
        rig, "SELECT position, position_over FROM product WHERE id=:i", i=p.product_id
    )
    assert stored == [(None, 20 if total == 21 else None)]


SCENES: list[tuple[list[tuple[str, int]], int, str | None]] = [
    ([("own", 1300), ("GOLD", 1219)], 1300, None),
    ([("GOLD", 1219), ("own", 1300)], 1300, None),
    ([("GOLD", 1100), ("own", 1300), ("K", 1500)], 1300, "min_price"),
    ([("GOLD", 1100), ("own", 1100), ("K", 1500)], 1100, "recommended"),
    ([("GOLD", 1100), ("own", 1100)], 1100, "next_place"),
    ([("own", 1100), ("GOLD", 1500)], 1100, None),
    ([("own", 1500), ("GOLD", 1500)], 1500, None),
    ([("own", 1150), ("GOLD", 1400), ("K", 1500)], 1150, None),
]


@pytest.mark.parametrize(("rows", "price", "min_reached"), SCENES)
async def test_product_not_lowered_by_the_rule_behaves_as_with_setting_off(
    rig: Rig,
    redis_client: Redis,
    redis_prefix: str,
    rows: list[tuple[str, int]],
    price: int,
    min_reached: str | None,
) -> None:
    """Включённая настройка у товара без перестановки (нет продавца выше с ценой выше нашей,
    правило цену не снижало): решение и журнал те же, что при выключенной, меток нет."""
    seen: list[tuple[Any, ...]] = []
    for bonus in (False, True):
        p = await setup(
            rig,
            redis_client,
            redis_prefix,
            rows,
            price=price,
            bonus=bonus,
            min_reached=min_reached,
        )
        await check(p)
        assert await marks(p) == []
        seen.append(((await decision(p))[:3], await journal(p)))
    assert seen[0] == seen[1]
