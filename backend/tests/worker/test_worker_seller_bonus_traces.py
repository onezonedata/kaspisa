"""Многоцикловые трассы правила бонусов на уровне обработчика (ADR 0048).

Настоящий `check_product` с базой и записью цены: цена каждой записи подаётся в следующий цикл
как цена кабинета, карточка Kaspi показывает её с задержкой LAG циклов. Модель порядка: продавец K
(цена 1220) скрывает бонус и стоит выше нас, пока его скрытая цена E не больше цены нашего
магазина в карточке; GOLD 1219 без бонуса. Время между циклами - 2 минуты.
"""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

from datetime import timedelta

import pytest
from bonus_testing import (
    K_MARK,
    add_sent,
    check,
    decision,
    journal,
    marks,
    page,
    set_marks,
    setup,
)
from redis.asyncio import Redis
from worker_testing import (
    Rig,
    redis_client,
    redis_prefix,
    rig,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared

LAG = 7


class Trace:
    """Модель Kaspi вокруг одного товара: карточка отстаёт от кабинета на LAG циклов."""

    def __init__(self, p: Prepared, hidden: int, *, k_price: int = 1220) -> None:
        self.p = p
        self.hidden = hidden  # E: цена K с бонусом
        self.k_price = k_price
        self.card = p.client.price
        self.lag_left = 0
        self.writes: list[int] = []
        self.decisions: list[str | None] = []  # причина решения в товаре после каждого цикла

    def publish(self) -> None:
        own = ("own", self.card)
        if self.hidden <= self.card:
            rows = [("K", self.k_price), own, ("GOLD", 1219)]
        else:
            rows = [own, ("GOLD", 1219), ("K", self.k_price)]
        page(self.p, rows)

    async def tick(self) -> None:
        self.publish()
        sent_before = len(self.p.client.sent)
        await check(self.p, after=120)
        self.decisions.append((await decision(self.p))[0])
        if self.lag_left > 0:
            self.lag_left -= 1
            if self.lag_left == 0:
                self.card = self.p.client.price
        for _, prices in self.p.client.sent[sent_before:]:
            value = next(iter(prices.values()))
            self.writes.append(value)
            self.p.client.price = value
            self.lag_left = LAG

    async def run(self, ticks: int) -> None:
        for _ in range(ticks):
            await self.tick()


async def _reasons(p: Prepared) -> list[str]:
    return [row[1] for row in await journal(p) if row[0] != "no_change"]


async def test_case1_descends_one_step_per_card_update(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 1: цена из записи идёт в следующий цикл; шаг вниз ждёт обновления карточки,
    поэтому записи идут раз в LAG + 1 циклов, а не на каждом."""
    p = await setup(
        rig, redis_client, redis_prefix, [], price=1218, dry_run=False, min_reached="min_price"
    )
    trace = Trace(p, hidden=1100)  # K выше всегда
    await trace.run(2 * (LAG + 1) + 1)
    assert trace.writes == [1217, 1216, 1215]
    assert set(await _reasons(p)) == {"bonus_step_down"}
    # между записями товар ждёт карточку: причина видна в товаре, в журнал не пишется
    assert "bonus_card_stale" in trace.decisions
    assert all(row[1] != "bonus_card_stale" for row in await journal(p))
    assert len(await journal(p)) == 3


async def test_case5_swings_only_product_in_fight(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 5: K уходит ниже нас на цене 1214 (E = 1215) - бот пробует подняться на шаг, K
    снова выше - шаг вниз. Качели в один шаг, каждая запись - с причиной правила бонусов."""
    p = await setup(
        rig, redis_client, redis_prefix, [], price=1216, dry_run=False, min_reached="min_price"
    )
    trace = Trace(p, hidden=1215)
    await trace.run(4 * (LAG + 1) + 1)
    assert trace.writes == [1215, 1214, 1215, 1214, 1215]
    assert set(await _reasons(p)) == {"bonus_step_down", "bonus_probe_up"}
    assert max(trace.writes) - min(trace.writes) == 1


async def test_product_not_in_fight_goes_to_target_once_and_stays(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 5 не касается товара вне борьбы: выше нас нет продавца дороже, последнее изменение
    обычное - цена идёт сразу к цели (1218) одной записью, качелей нет."""
    p = await setup(
        rig,
        redis_client,
        redis_prefix,
        [],
        price=1110,
        dry_run=False,
        min_reached="min_price",
    )
    await add_sent(p, "undercut_first", 1130, 1110, minutes_ago=60)
    trace = Trace(p, hidden=5000)  # K ниже нас в порядке Kaspi: перестановки нет
    await trace.run(3 * (LAG + 1))
    assert trace.writes == [1218]
    assert await _reasons(p) == ["undercut_first", "undercut_first"]
    assert trace.decisions[-1] == "already_at_target"


async def test_case3_recommended_then_drops_to_target_and_circles(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 3: на минимальной бот ставит рекомендованную, на следующем цикле цена сразу падает
    до обычной цели, дальше идёт по шагу до минимальной и снова рекомендованная."""
    p = await setup(
        rig,
        redis_client,
        redis_prefix,
        [],
        price=1215,
        dry_run=False,
        low=1215,
        min_reached="recommended",
    )
    trace = Trace(p, hidden=1000)
    await trace.run(5 * (LAG + 1) + 1)
    assert trace.writes == [2000, 1218, 1217, 1216, 1215, 2000]
    reasons = await _reasons(p)
    assert reasons[:3] == ["bonus_recommended", "undercut_first", "bonus_step_down"]
    assert reasons[-1] == "bonus_recommended"


async def test_case4_mark_in_database_stops_the_circle(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 4: на минимальной K помечается и цена идёт к цели без него; метка читается из базы
    на каждом следующем цикле, повторных записей нет."""
    p = await setup(
        rig, redis_client, redis_prefix, [], price=1100, dry_run=False, min_reached="next_place"
    )
    trace = Trace(p, hidden=1000)
    await trace.run(4 * (LAG + 1))
    assert trace.writes == [1218]
    assert await _reasons(p) == ["bonus_next_place"]
    assert await marks(p) == K_MARK
    assert (await decision(p))[0] == "already_at_target"


async def test_case4_mark_dropped_when_seller_raises_price(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Случай 4: K поднял цену выше прежней - метка снимается, он снова блокер, бот снижает цену
    на шаг (возвращение к минимальной пойдёт заново)."""
    p = await setup(
        rig, redis_client, redis_prefix, [], price=1100, dry_run=False, min_reached="next_place"
    )
    trace = Trace(p, hidden=1000)
    await trace.run(3 * (LAG + 1))
    assert trace.writes == [1218]
    trace.k_price = 1225
    await trace.run(1)
    assert trace.writes == [1218, 1217]
    assert (await _reasons(p))[-1] == "bonus_step_down"
    assert await marks(p) == []


async def test_case4_dry_run_keeps_mark_and_repeats_decision(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Режим без записи: цена кабинета не растёт, метка остаётся, решение повторяется."""
    p = await setup(rig, redis_client, redis_prefix, [], price=1100, min_reached="next_place")
    trace = Trace(p, hidden=1000)
    await trace.run(5)
    assert await marks(p) == K_MARK
    assert (await decision(p))[:2] == ("bonus_next_place", 1218)
