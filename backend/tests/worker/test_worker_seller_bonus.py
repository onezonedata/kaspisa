"""Т27-Т35 этапа 29: цикл товара с правилом бонусов продавца (ADR 0048)."""

# ruff: noqa: F401, F811  (фикстуры импортируются из worker_testing; conftest.py здесь нельзя)

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from worker_testing import (
    FakeKaspiClient,
    Rig,
    execute,
    fetch,
    redis_client,
    redis_prefix,
    rig,
    run_one_slice,
    worker_cipher,
    worker_database_url,
)
from writer_testing import Prepared, add_sent_rows, hold_lease, prepare

from kaspisa.kaspi.models import Offer, OffersPage
from kaspisa.worker.constants import PRICE_WRITE_LIMIT
from kaspisa.worker.cycle import check_product

K_MARK = [{"merchant_id": "K", "price": 1220, "min_price": 1100}]


def _offer(merchant: str, price: int) -> Offer:
    return Offer.model_validate({"merchantId": merchant, "merchantName": merchant, "price": price})


async def _setup(
    rig: Rig,
    redis: Redis,
    prefix: str,
    rows: list[tuple[str, int]],
    *,
    price: int,
    bonus: bool = True,
    dry_run: bool = True,
    low: int = 1100,
    high: int = 2000,
    min_reached: str | None = None,
    total: int | None = None,
) -> Prepared:
    """Магазин с товаром 1100-2000, шаг 1, «Ниже конкурента»; страница продавцов задана строками
    (`own` - свой магазин) в порядке Kaspi, своя цена в строке списка - `price`."""
    p = await prepare(rig, redis, prefix, dry_run=dry_run, client=FakeKaspiClient())
    await execute(
        rig,
        "UPDATE product SET min_price=:lo, max_price=:hi WHERE id=:i",
        lo=low,
        hi=high,
        i=p.product_id,
    )
    await execute(rig, "UPDATE shop SET seller_bonus=:b WHERE id=:i", b=bonus, i=p.shop.shop_id)
    p.sctx.shop.seller_bonus = bonus
    if min_reached is not None:
        await execute(
            rig, "UPDATE shop SET min_reached=:m WHERE id=:i", m=min_reached, i=p.shop.shop_id
        )
        p.sctx.shop.min_reached = min_reached
    p.client.price = price
    _page(p, rows, total=total)
    return p


def _page(p: Prepared, rows: list[tuple[str, int]], *, total: int | None = None) -> None:
    offers = [_offer(p.shop.merchant_uid if m == "own" else m, price) for m, price in rows]
    p.client.offers_page = OffersPage(offers=offers, total=len(offers) if total is None else total)


async def _check(p: Prepared, *, after: int = 61) -> Any:
    """Один цикл товара; время между циклами идёт вперёд."""
    p.clock.advance(after)
    await hold_lease(p.rig, p.shop, "w1", p.clock.now + timedelta(days=3650))
    return await check_product(p.sctx, await p.product())


async def _rows(p: Prepared) -> list[tuple[Any, ...]]:
    """Журнал товара: (result, reason, old, new, competitor_name)."""
    return await fetch(
        p.rig,
        "SELECT result, reason, old_price, new_price, competitor_name "
        "FROM price_change WHERE product_id=:i ORDER BY id",
        i=p.product_id,
    )


async def _decision(p: Prepared) -> tuple[Any, ...]:
    return (
        await fetch(
            p.rig,
            "SELECT decision_reason, decision_target_price, decision_place, bonus_unreachable "
            "FROM product WHERE id=:i",
            i=p.product_id,
        )
    )[0]


async def _marks(p: Prepared) -> Any:
    return (
        await fetch(p.rig, "SELECT bonus_unreachable FROM product WHERE id=:i", i=p.product_id)
    )[0][0]


async def _set_marks(p: Prepared, raw: object) -> None:
    await execute(
        p.rig,
        "UPDATE product SET bonus_unreachable = CAST(:v AS jsonb) WHERE id=:i",
        v=json.dumps(raw),
        i=p.product_id,
    )


async def _add_sent(
    p: Prepared, reason: str, old: int, new: int, *, minutes_ago: int, result: str = "applied"
) -> None:
    await execute(
        p.rig,
        "INSERT INTO price_change (tenant_id, shop_id, product_id, created_at, old_price, "
        "new_price, reason, result) VALUES (:t, :s, :p, :c, :o, :n, :r, :res)",
        t=p.shop.tenant_id,
        s=p.shop.shop_id,
        p=p.product_id,
        c=p.clock.now - timedelta(minutes=minutes_ago),
        o=old,
        n=new,
        r=reason,
        res=result,
    )


STEP_PAGE = [("K", 1220), ("own", 1218), ("GOLD", 1219)]


async def test_step_down_is_journaled_with_seller_name(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т27: страница с перестановкой - строка журнала `bonus_step_down` с именем продавца
    выше; в товаре та же причина."""
    p = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1218)
    await _check(p)
    assert await _rows(p) == [("dry_run", "bonus_step_down", 1218, 1217, "K")]
    reason, target, place, marks = await _decision(p)
    assert (reason, target, place, marks) == ("bonus_step_down", 1217, None, [])
    # место - номер строки в ответе Kaspi (ADR 0048)
    assert (await fetch(rig, "SELECT position FROM product WHERE id=:i", i=p.product_id)) == [(2,)]


async def test_setting_is_read_from_database_by_the_slice(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т27: настоящий слайс читает настройку из базы (без подмены в контексте)."""
    p = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1218)
    assert await run_one_slice(p.ctx, p.database)
    assert [r[:4] for r in await _rows(p)] == [("dry_run", "bonus_step_down", 1218, 1217)]


async def test_next_place_mark_is_stored_and_prevents_circle(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т28: случай 4 - метка в товаре, цена 1218; при той же странице и цене 1218 - «не менять»,
    метка на месте. В режиме без записи цена не меняется, метка сохраняется."""
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        [("K", 1220), ("own", 1100), ("GOLD", 1219)],
        price=1100,
        min_reached="next_place",
    )
    await _check(p)
    assert await _rows(p) == [("dry_run", "bonus_next_place", 1100, 1218, "GOLD")]
    assert await _marks(p) == K_MARK
    # режим без записи: цена осталась 1100, расчёт повторяется с тем же итогом
    await _check(p)
    reason, target, place, marks = await _decision(p)
    assert (reason, target, place, marks) == ("bonus_next_place", 1218, None, K_MARK)
    # цену подняли до 1218: страница та же, K с меткой выше нас - держим, круга нет
    p.client.price = 1218
    _page(p, [("K", 1220), ("own", 1218), ("GOLD", 1219)])
    await _check(p)
    reason, target, place, marks = await _decision(p)
    assert (reason, target, place, marks) == ("already_at_target", 1218, None, K_MARK)
    assert [r[1] for r in await _rows(p)].count("bonus_step_down") == 0


async def test_bonus_off_keeps_old_decisions_and_asks_nothing(
    rig: Rig, redis_client: Redis, redis_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Т29: настройка выключена - на странице с перестановкой прежнее решение и журнал, метки
    пусты, запросов `last_sent` и `has_sent_since` нет."""
    from kaspisa.db.repositories import PriceChangeRepository

    calls: list[str] = []

    async def spy_last(self: Any, product_id: int) -> Any:
        calls.append("last_sent")
        return None

    async def spy_has(self: Any, product_id: int, since: Any) -> bool:
        calls.append("has_sent_since")
        return False

    monkeypatch.setattr(PriceChangeRepository, "last_sent", spy_last)
    monkeypatch.setattr(PriceChangeRepository, "has_sent_since", spy_has)
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        [("K", 1220), ("own", 1219), ("Z", 1224)],
        price=1219,
        bonus=False,
    )
    await _check(p)
    reason, _, _, marks = await _decision(p)
    assert (reason, marks) == ("already_at_target", [])
    assert [r[1:4] for r in await _rows(p)] == [("already_at_target", 1219, 1219)]
    assert calls == []


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        (("bonus_step_down", 1112, 1111), (1112, "bonus_probe_up")),
        (("bonus_probe_up", 1110, 1111), (1112, "bonus_probe_up")),
        (("undercut_first", 1112, 1111), (1218, "undercut_first")),
        (("bonus_step_down", 1112, 1105), (1218, "undercut_first")),
    ],
)
async def test_probe_up_only_when_last_sent_change_was_bonus(
    rig: Rig,
    redis_client: Redis,
    redis_prefix: str,
    last: tuple[str, int, int],
    expected: tuple[int, str],
) -> None:
    """Т30: бонусная борьба - последнее отправленное изменение `bonus_*` с новой ценой, равной
    текущей; иначе цена идёт сразу к обычной цели."""
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        [("own", 1111), ("K", 1220), ("GOLD", 1219)],
        price=1111,
    )
    await _add_sent(p, *last, minutes_ago=20)
    await _check(p)
    rows = await _rows(p)
    assert rows[-1][:4] == ("dry_run", expected[1], 1111, expected[0])


async def test_card_stale_waits_and_writes_no_journal_row(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т31: цена в карточке не равна текущей, отправка 5 минут назад - `bonus_card_stale` в
    товаре, строки журнала нет; отправка 16 минут назад - обычное решение."""
    p = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1217)
    await _add_sent(p, "bonus_step_down", 1218, 1217, minutes_ago=5)
    await _check(p)
    assert len(await _rows(p)) == 1  # только вставленная отправка
    assert (await _decision(p))[:2] == ("bonus_card_stale", None)

    late = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1217)
    await _add_sent(late, "bonus_step_down", 1218, 1217, minutes_ago=16)
    await _check(late)
    assert (await _rows(late))[-1][:4] == ("dry_run", "undercut_first", 1217, 1218)


@pytest.mark.parametrize("reason", ["undercut_first", "bonus_next_place", "bonus_recommended"])
async def test_card_wait_only_after_bonus_step_or_probe(
    rig: Rig, redis_client: Redis, redis_prefix: str, reason: str
) -> None:
    """Т31 (дельта 1): последняя отправка не `bonus_step_down`/`bonus_probe_up` - товар не в
    борьбе; цена в карточке не равна текущей, отправка 5 минут назад - обычное решение."""
    p = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1217)
    await _add_sent(p, reason, 1218, 1217, minutes_ago=5)
    await _check(p)
    assert (await _decision(p))[0] != "bonus_card_stale"
    assert (await _rows(p))[-1][:4] == ("dry_run", "undercut_first", 1217, 1218)


async def _probe_page(p: Prepared, quota_rows: int) -> None:
    """Товар в борьбе и `quota_rows` отправок магазина за окно квоты (с учётом борьбы)."""
    if quota_rows > 1:
        await add_sent_rows(
            p.rig, p.shop, quota_rows - 1, p.clock.now - timedelta(minutes=25), result="applied"
        )
    await _add_sent(p, "bonus_step_down", 1112, 1111, minutes_ago=20)


async def test_probe_paused_at_half_of_quota(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Т32: проба вверх при 125 отправках за окно - `bonus_probe_paused`, одна строка журнала;
    при 124 - идёт. Шаг вниз и обычные решения при 125 не ограничиваются."""
    half = PRICE_WRITE_LIMIT // 2
    probe = [("own", 1111), ("K", 1220), ("GOLD", 1219)]

    p = await _setup(rig, redis_client, redis_prefix, probe, price=1111)
    await _probe_page(p, half)
    await _check(p)
    await _check(p)
    assert (await _decision(p))[:2] == ("bonus_probe_paused", 1112)
    reasons = [r[1] for r in await _rows(p)]
    assert reasons.count("bonus_probe_paused") == 1  # повтор строку не добавляет
    assert "bonus_probe_up" not in reasons

    free = await _setup(rig, redis_client, redis_prefix, probe, price=1111)
    await _probe_page(free, half - 1)
    await _check(free)
    assert (await _rows(free))[-1][:4] == ("dry_run", "bonus_probe_up", 1111, 1112)

    down = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1218)
    await add_sent_rows(
        rig, down.shop, half, down.clock.now - timedelta(minutes=25), result="applied"
    )
    await _check(down)
    assert (await _rows(down))[-1][:4] == ("dry_run", "bonus_step_down", 1218, 1217)


@pytest.mark.parametrize("raw", [{}, [1], [{"merchant_id": "K"}]])
async def test_corrupt_marks_do_not_break_cycle_and_are_rewritten(
    rig: Rig, redis_client: Redis, redis_prefix: str, raw: object
) -> None:
    """Т33: испорченная память - расчёт без меток, цикл не падает, в столбце корректный список."""
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        [("K", 1220), ("own", 1100), ("GOLD", 1219)],
        price=1100,
        min_reached="next_place",
    )
    await _set_marks(p, raw)
    await _check(p)
    assert (await _rows(p))[-1][:4] == ("dry_run", "bonus_next_place", 1100, 1218)
    assert await _marks(p) == K_MARK


@pytest.mark.parametrize(
    "marks",
    [
        [{"merchant_id": "ghost", "price": 5000, "min_price": 9999}],
        [{"merchant_id": "K", "price": 1, "min_price": 1}],
        [
            {"merchant_id": "K", "price": 1220, "min_price": 1100},
            {"merchant_id": "GOLD", "price": 1219, "min_price": 1100},
            {"merchant_id": "own", "price": 1100, "min_price": 1100},
        ],
    ],
)
@pytest.mark.parametrize(
    "scene",
    [
        ([("K", 1220), ("own", 1218), ("GOLD", 1219)], 1218),
        ([("K", 1220), ("own", 1100), ("GOLD", 1219)], 1100),
        ([("own", 1500), ("K", 1220), ("GOLD", 1219)], 1500),
        ([("own", 1100), ("K", 1220)], 1100),
    ],
)
@pytest.mark.parametrize("min_reached", ["next_place", "min_price", "recommended"])
async def test_marks_from_database_keep_written_price_in_bounds(
    rig: Rig,
    redis_client: Redis,
    redis_prefix: str,
    marks: list[dict[str, Any]],
    scene: tuple[list[tuple[str, int]], int],
    min_reached: str,
) -> None:
    """Т34: любые метки в базе и любая страница - цена, ушедшая в запись, в [min, max]."""
    rows, price = scene
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        rows,
        price=price,
        dry_run=False,
        min_reached=min_reached,
    )
    await _set_marks(p, marks)
    await _check(p)
    sent = [value for _, prices in p.client.sent for value in prices.values()]
    assert all(1100 <= value <= 2000 for value in sent)
    assert len(sent) <= 1


@pytest.mark.parametrize("total", [0, 25])
async def test_empty_page_keeps_marks(
    rig: Rig, redis_client: Redis, redis_prefix: str, total: int
) -> None:
    """Т35: пустая страница (при `total` 0 и 25) - `own_offer_missing`, метки на месте."""
    p = await _setup(rig, redis_client, redis_prefix, [], price=1100, total=total)
    await _set_marks(p, K_MARK)
    await _check(p)
    assert (await _decision(p))[0] == "own_offer_missing"
    assert await _marks(p) == K_MARK


async def test_engine_rejection_keeps_marks(
    rig: Rig, redis_client: Redis, redis_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Т35: вход отвергнут движком - пропуск `engine_rejected`, метки на месте."""

    def reject(*_: Any, **__: Any) -> Any:
        raise ValueError("вход отвергнут")

    monkeypatch.setattr("kaspisa.worker.cycle.decide_price", reject)
    p = await _setup(rig, redis_client, redis_prefix, STEP_PAGE, price=1218)
    await _set_marks(p, K_MARK)
    await _check(p)
    skip = await fetch(rig, "SELECT skip_reason FROM product WHERE id=:i", i=p.product_id)
    assert skip == [("engine_rejected",)]
    assert await _marks(p) == K_MARK


async def test_pause_covers_last_raise_to_ordinary_target(
    rig: Rig, redis_client: Redis, redis_prefix: str
) -> None:
    """Н14 (ревью Н1): подъём товара в борьбе, попавший ровно в обычную цель, при половине
    квоты тоже откладывается; вне борьбы и при снижении пауза не действует."""
    half = PRICE_WRITE_LIMIT // 2
    page = [("own", 1199), ("GOLD", 1219)]  # шаг 19: цель 1219 - 19 = 1200 = 1199 + шаг

    async def prepared(rows: list[tuple[str, int]]) -> Prepared:
        return await _setup(rig, redis_client, redis_prefix, rows, price=1199)

    # проба попадает ровно в цель 1200 -> обычная причина, но подъём в борьбе
    p = await prepared(page)
    await execute(rig, "UPDATE product SET step=19 WHERE id=:i", i=p.product_id)
    await _probe_page_at(p, half, new=1199)
    await _check(p)
    assert (await _decision(p))[:2] == ("bonus_probe_paused", 1200)
    assert [r[1] for r in await _rows(p)].count("undercut_first") == 0

    free = await prepared(page)
    await execute(rig, "UPDATE product SET step=19 WHERE id=:i", i=free.product_id)
    await _probe_page_at(free, half - 1, new=1199)
    await _check(free)
    assert (await _rows(free))[-1][:4] == ("dry_run", "undercut_first", 1199, 1200)

    outside = await prepared(page)  # не в борьбе: сразу к цели, пауза не нужна
    await add_sent_rows(
        rig, outside.shop, half, outside.clock.now - timedelta(minutes=25), result="applied"
    )
    await _check(outside)
    assert (await _rows(outside))[-1][:4] == ("dry_run", "undercut_first", 1199, 1218)


async def _probe_page_at(p: Prepared, quota_rows: int, *, new: int) -> None:
    if quota_rows > 1:
        await add_sent_rows(
            p.rig, p.shop, quota_rows - 1, p.clock.now - timedelta(minutes=25), result="applied"
        )
    await _add_sent(p, "bonus_step_down", new + 10, new, minutes_ago=20)


@pytest.mark.parametrize(
    ("min_reached", "reason", "new_price"),
    [("recommended", "bonus_recommended", 2000), ("next_place", "bonus_next_place", 1218)],
)
async def test_pause_does_not_touch_min_reached_options(
    rig: Rig, redis_client: Redis, redis_prefix: str, min_reached: str, reason: str, new_price: int
) -> None:
    """Н14: пауза откладывает только пробу вверх; случаи 3 и 4 на минимальной при половине
    квоты не откладываются, хотя цена растёт."""
    p = await _setup(
        rig,
        redis_client,
        redis_prefix,
        [("K", 1220), ("own", 1100), ("GOLD", 1219)],
        price=1100,
        min_reached=min_reached,
    )
    await _probe_page_at(p, PRICE_WRITE_LIMIT // 2, new=1100)  # товар в борьбе, квота 125
    await _check(p)
    assert (await _rows(p))[-1][:4] == ("dry_run", reason, 1100, new_price)
    assert "bonus_probe_paused" not in [r[1] for r in await _rows(p)]
