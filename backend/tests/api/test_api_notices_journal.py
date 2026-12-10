"""Т46-Т50, Т54-Т57, Т76, Т80 этапа 30: события записи Г1-Г7 и В3 из журнала (ADR 0049)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from api_notices_testing import (
    change_flags,
    choose_at,
    digest,
    enable_all,
    notice,
    seed,
    setup,
    telegram,
    texts,
    tracked,
    write_change,
)
from api_notify_testing import clock_of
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

from kaspisa.api import ApiDeps, notices
from kaspisa.db import NotificationKind, PriceChange, PriceChangeRepository, PriceChangeResult

__all__ = [
    "api_cipher",
    "api_database_url",
    "deps",
    "raw_engine",
    "redis_client",
    "redis_prefix",
]

K = NotificationKind
UNDERCUT = "undercut_first"
MATCHED = "matched_first"
BONUS = [
    "bonus_step_down",
    "bonus_probe_up",
    "bonus_recommended",
    "bonus_next_place",
    "bonus_card_stale",
    "bonus_probe_paused",
]
NOT_FIRST = "бот борется не за первое место"
MIN_FLOOR = "минимальная цена — дальше снижать некуда"


def _row(reason: str, **values: Any) -> PriceChange:
    """Строка журнала без базы: `journal_marks` читает только её поля."""
    values.setdefault("capped_at_max", False)
    return PriceChange(reason=reason, **values)


# --- Т46, Т47 ---

MARKS = [
    ("no_competitors_raised_to_max", {}, [K.RECOMMENDED_NO_COMPETITORS]),
    ("all_below_min_recommended", {}, [K.RECOMMENDED_ALL_AT_MIN]),
    ("min_reached_recommended", {}, [K.RECOMMENDED_BY_OPTION]),
    ("dropped_to_min", {}, [K.MIN_BY_OPTION]),
    (UNDERCUT, {"capped_at_max": True}, [K.CAPPED_AT_RECOMMENDED]),
    (MATCHED, {"capped_at_max": True}, [K.CAPPED_AT_RECOMMENDED]),
    (UNDERCUT, {"target_price": 9000, "min_price": 9000}, [K.MIN_FLOOR]),
    (MATCHED, {"target_price": 9000, "min_price": 9000}, [K.MIN_FLOOR]),
    (UNDERCUT, {"place": 2}, [K.NOT_FIRST_PLACE]),
    (MATCHED, {"place": 5}, [K.NOT_FIRST_PLACE]),
    (
        UNDERCUT,
        {"target_price": 9000, "min_price": 9000, "place": 2, "capped_at_max": True},
        [K.CAPPED_AT_RECOMMENDED, K.MIN_FLOOR, K.NOT_FIRST_PLACE],
    ),
    (UNDERCUT, {"place": 1}, []),
    (UNDERCUT, {}, []),
    (UNDERCUT, {"target_price": 9100, "min_price": 9000}, []),
    (UNDERCUT, {"target_price": 9000}, []),  # минимальной цены в строке нет
    (UNDERCUT, {"min_price": 9000}, []),  # цели нет
    ("dropped_to_min", {"capped_at_max": True, "place": 3}, [K.MIN_BY_OPTION]),
    ("no_competitors_raised_to_max", {"place": 2}, [K.RECOMMENDED_NO_COMPETITORS]),
    ("own_offer_missing", {"place": 2}, []),
]


@pytest.mark.parametrize(("reason", "values", "expected"), MARKS)
def test_journal_marks_follow_the_table(
    reason: str, values: dict[str, Any], expected: list[NotificationKind]
) -> None:
    """Т46: пометки Г1-Г7 по строке журнала, в порядке `NotificationKind`."""
    assert notices.journal_marks(_row(reason, **values)) == expected


@pytest.mark.parametrize("reason", BONUS)
def test_bonus_reasons_give_no_marks(reason: str) -> None:
    """Т46: причины бонусов продавца пометок не дают, что бы ни стояло в строке."""
    row = _row(reason, target_price=9000, min_price=9000, place=2, capped_at_max=True)
    assert notices.journal_marks(row) == []


async def test_min_floor_uses_minimum_stored_in_the_row(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т47: минимум товара потом изменён - пометка та же; в строке минимума нет - пометки нет."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, min_price=9000)
    bare = await tracked(raw_engine, tenant, shop, min_price=None)
    await write_change(deps, tenant, product, target_price=9000, new_price=9000)
    await write_change(deps, tenant, bare, target_price=9000, new_price=9000)
    await sql_exec(raw_engine, "UPDATE product SET min_price = 8000 WHERE id = :p", p=product)
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    assert MIN_FLOOR in sent[0]
    assert sent[0].count("«Товар»") == 1  # пометка только у товара с минимумом в строке


# --- Т48 ---


async def test_min_floor_and_not_first_place_share_one_product_line(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т48: Г6 и Г7 у одной строки журнала - одна строка сводки с обеими пометками."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, title="Кабель", min_price=9000)
    await write_change(
        deps, tenant, product, old_price=10000, new_price=9000, target_price=9000, place=2
    )
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
    assert len(sent) == 1
    lines = [line for line in sent[0].splitlines() if "«Кабель»" in line]
    assert len(lines) == 1
    assert "10000 → 9000 тенге" in lines[0]
    assert f"{MIN_FLOOR}; {NOT_FIRST}" in lines[0]


# --- Т49, Т50 ---


async def test_unconfirmed_with_open_hold_waits(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т49: `unconfirmed` при открытом запрете - ни Г, ни В3; признак остаётся."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    change = await write_change(
        deps,
        tenant,
        product,
        reason="no_competitors_raised_to_max",
        result=PriceChangeResult.UNCONFIRMED,
        hold="receipt",
    )
    with telegram() as mock:
        await digest(deps)
        await digest(deps, 600)
        assert texts(mock) == []
    assert (await change_flags(raw_engine, tenant))[change] == ("unconfirmed", True)


async def test_applied_in_time_gives_marks_in_next_digest(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т50: строка стала `applied` вовремя - пометки Г в следующей сводке, признак снят."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, title="Чехол")
    change = await write_change(
        deps, tenant, product, reason="no_competitors_raised_to_max", old_price=12990,
        new_price=13490,
    )  # fmt: skip
    with telegram() as mock:
        await digest(deps)
        sent = texts(mock)
        await digest(deps, 301)
        assert texts(mock) == sent  # повтора нет
    assert len(sent) == 1
    assert "«Чехол», 12990 → 13490 тенге: рекомендованная цена — конкурентов нет" in sent[0]
    assert (await change_flags(raw_engine, tenant))[change] == ("applied", False)


# --- Т54 ---

DRY_CASES = [
    ("no_competitors_raised_to_max", {}),
    ("all_below_min_recommended", {}),
    ("min_reached_recommended", {}),
    ("dropped_to_min", {}),
    (UNDERCUT, {"capped_at_max": True}),
    (UNDERCUT, {"target_price": 9000}),
    (MATCHED, {"place": 2}),
]


@pytest.mark.parametrize(("reason", "values"), DRY_CASES)
async def test_dry_run_rows_give_nothing(
    deps: ApiDeps, raw_engine: AsyncEngine, reason: str, values: dict[str, Any]
) -> None:
    """Т54: строки `dry_run` признака не имеют, сводка молчит, строки Г7 нет."""
    tenant, shop = await setup(deps, raw_engine, bot_mode="dry_run")
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, min_price=9000)
    change = await write_change(
        deps, tenant, product, reason=reason, result=PriceChangeResult.DRY_RUN, **values
    )
    with telegram() as mock:
        await digest(deps)
        await digest(deps, 301)
        assert texts(mock) == []
    assert (await change_flags(raw_engine, tenant))[change] == ("dry_run", False)
    assert await notice(raw_engine, tenant, product, K.NOT_FIRST_PLACE) is None


# --- Т55, Т80 ---


async def _g7_digest(deps: ApiDeps, seconds: float = 301) -> list[str]:
    """Один проход сводки и тексты сообщений, пришедших за него."""
    with telegram() as mock:
        await digest(deps, seconds)
        return texts(mock)


async def test_not_first_place_is_an_entry_not_every_write(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т55: места 2, затем 3 - одна пометка; место 1, затем 2 - снова (с учётом часа)."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, place=2)
    first = await _g7_digest(deps)
    assert len(first) == 1
    assert NOT_FIRST in first[0]
    assert "место 2" not in first[0]  # числа места в тексте нет (Н15)
    assert "2 место" not in first[0]
    await write_change(deps, tenant, product, place=3)
    assert await _g7_digest(deps) == []
    await write_change(deps, tenant, product, place=1)
    assert await _g7_digest(deps) == []
    await write_change(deps, tenant, product, place=2)
    assert await _g7_digest(deps) == []  # не прошёл час от прошлой пометки
    await write_change(deps, tenant, product, place=1)
    await _g7_digest(deps)
    await write_change(deps, tenant, product, place=2, at=clock_of(deps).now + timedelta(hours=1))
    clock_of(deps).advance(3600)
    again = await _g7_digest(deps)
    assert len(again) == 1
    assert NOT_FIRST in again[0]


@pytest.mark.parametrize(
    ("middle", "middle_text"),
    [
        ({"reason": "bonus_next_place"}, None),
        ({"reason": "no_competitors_raised_to_max"}, "рекомендованная цена — конкурентов нет"),
    ],
    ids=["bonus", "recommended"],
)
async def test_rows_without_place_do_not_reset_not_first_place(
    deps: ApiDeps, raw_engine: AsyncEngine, middle: dict[str, Any], middle_text: str | None
) -> None:
    """Т80: запись без места состояние Г7 не меняет; через час запись с местом 2 - без пометки."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, place=2)
    first = await _g7_digest(deps)
    assert len(first) == 1
    assert NOT_FIRST in first[0]
    await write_change(deps, tenant, product, **middle)
    between = await _g7_digest(deps)
    if middle_text is None:
        assert between == []
    else:
        assert len(between) == 1
        assert middle_text in between[0]
        assert NOT_FIRST not in between[0]
    row = await notice(raw_engine, tenant, product, K.NOT_FIRST_PLACE)
    assert row is not None
    assert row["active"] is True
    clock_of(deps).advance(3600)
    await write_change(deps, tenant, product, place=2)
    assert await _g7_digest(deps) == []


async def test_row_with_place_one_resets_not_first_place(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т80, контроль: строка с местом 1 - выход; через 61 минуту место 2 даёт пометку."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, place=2)
    await _g7_digest(deps)
    await write_change(deps, tenant, product, place=1)
    await _g7_digest(deps)
    clock_of(deps).advance(61 * 60)
    await write_change(deps, tenant, product, place=2)
    again = await _g7_digest(deps)
    assert len(again) == 1
    assert NOT_FIRST in again[0]


# --- Т56, Т57 ---


async def test_row_before_the_kind_was_enabled_gives_no_mark(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т56: строка журнала, созданная до включения вида, пометки не даёт; после - даёт."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    now = clock_of(deps).now
    await choose_at(deps, tenant, K.CAPPED_AT_RECOMMENDED, True, now)
    product = await tracked(raw_engine, tenant, shop)
    await write_change(deps, tenant, product, capped_at_max=True, at=now - timedelta(minutes=5))
    assert await _g7_digest(deps) == []
    await write_change(deps, tenant, product, capped_at_max=True, at=clock_of(deps).now)
    sent = await _g7_digest(deps)
    assert len(sent) == 1
    assert "цена ограничена рекомендованной" in sent[0]


async def test_row_older_than_a_day_is_dropped_without_marks(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """Т57: строка журнала старше 24 часов гасится без пометок."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    old = await write_change(
        deps,
        tenant,
        product,
        reason="no_competitors_raised_to_max",
        at=clock_of(deps).now - timedelta(hours=25),
    )
    assert await _g7_digest(deps) == []
    assert (await change_flags(raw_engine, tenant))[old] == ("applied", False)


# --- В3, Т53, Т76 ---


async def test_unconfirmed_without_hold_is_write_unconfirmed_when_enabled(
    deps: ApiDeps, raw_engine: AsyncEngine
) -> None:
    """В3 по окончательному итогу: пометка один раз; признак снят."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop, title="Наушники")
    change = await write_change(
        deps, tenant, product, new_price=9500, result=PriceChangeResult.UNCONFIRMED
    )
    sent = await _g7_digest(deps)
    assert len(sent) == 1
    assert "итог записи цены неизвестен: Kaspi не подтвердил цену 9500 тенге" in sent[0]
    assert await _g7_digest(deps) == []
    assert (await change_flags(raw_engine, tenant))[change] == ("unconfirmed", False)


async def test_write_unconfirmed_is_off_by_default(deps: ApiDeps, raw_engine: AsyncEngine) -> None:
    """Т53: В3 выключен по умолчанию - строка гасится без сообщения."""
    tenant, shop = await setup(deps, raw_engine)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    change = await write_change(deps, tenant, product, result=PriceChangeResult.UNCONFIRMED)
    assert await _g7_digest(deps) == []
    assert (await change_flags(raw_engine, tenant))[change] == ("unconfirmed", False)


async def test_result_changed_between_read_and_clear_gives_no_write_unconfirmed(
    deps: ApiDeps, raw_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Т76: итог стал `applied` между чтением и снятием признака - В3 нет, пометка Г придёт."""
    tenant, shop = await setup(deps, raw_engine)
    await enable_all(deps, tenant)
    await seed(deps)
    product = await tracked(raw_engine, tenant, shop)
    change = await write_change(
        deps,
        tenant,
        product,
        reason="no_competitors_raised_to_max",
        result=PriceChangeResult.UNCONFIRMED,
    )
    original = PriceChangeRepository.clear_notice
    raced = False

    async def racing(self: PriceChangeRepository, change_id: int, result: str) -> bool:
        nonlocal raced
        if not raced:  # подтверждение успевает между чтением строки и снятием признака
            raced = True
            await sql_exec(
                raw_engine, "UPDATE price_change SET result = 'applied' WHERE id = :i", i=change_id
            )
        return await original(self, change_id, result)

    monkeypatch.setattr(PriceChangeRepository, "clear_notice", racing)
    first = await _g7_digest(deps)
    assert raced
    assert first == []  # В3 не отправлена
    assert (await change_flags(raw_engine, tenant))[change] == ("applied", True)
    second = await _g7_digest(deps)
    assert len(second) == 1
    assert "рекомендованная цена — конкурентов нет" in second[0]
    assert "итог записи цены неизвестен" not in second[0]
