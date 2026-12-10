"""Многоцикловые трассы правила бонусов (ADR 0048): цена решения подаётся на следующий вход.

Модель: K (цена 1220) скрывает бонус E и стоит выше нас в карточке, пока E <= цена нашего
магазина в карточке; GOLD 1219 без бонуса. Карточка отстаёт от кабинета на LAG расчётов
после каждой записи; в это время `card_settling` истинно. Каждая запись подтверждается до
следующего расчёта. Минимальная 1100, рекомендованная 2000, шаг 1.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kaspisa.pricing import (
    Decision,
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
    Unreachable,
    decide_price,
)

ME = "me"
LO, HI = 1100, 2000
LAG = 2
BONUS_REASONS = {Reason.BONUS_STEP_DOWN, Reason.BONUS_PROBE_UP}


@dataclass
class Shop:
    """Состояние товара между расчётами: то, что хранит обработчик."""

    bonus_hidden: int  # E: цена K с бонусом
    option: MinReached
    cur: int
    strategy: Strategy = Strategy.BELOW
    write: bool = True  # False — режим «проверка без записи»
    pass_marks: bool = True
    card: int = 0
    lag_left: int = 0
    marks: tuple[Unreachable, ...] = ()
    last: tuple[Reason, int] | None = None  # причина и цена последней записи
    log: list[Decision] = field(default_factory=list)
    writes: list[tuple[int, Reason]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.card = self.cur

    def page(self) -> list[Offer]:
        own = Offer(ME, self.card)
        if self.bonus_hidden <= self.card:
            return [Offer("K", 1220), own, Offer("GOLD", 1219)]
        return [own, Offer("GOLD", 1219), Offer("K", 1220)]

    def tick(self) -> Decision:
        settings = PricingSettings(self.strategy, self.option, LO, HI, 1, ME, seller_bonus=True)
        engaged = (
            self.last is not None and self.last[0] in BONUS_REASONS and self.last[1] == self.cur
        )
        d = decide_price(
            self.cur,
            self.page(),
            settings,
            unreachable=self.marks if self.pass_marks else (),
            bonus_engaged=engaged,
            card_settling=self.card != self.cur,
        )
        self.log.append(d)
        self.marks = d.unreachable
        if self.lag_left > 0:
            self.lag_left -= 1
            if self.lag_left == 0:
                self.card = self.cur
        if d.new_price is not None and self.write:
            self.cur = d.new_price
            self.last = (d.reason, d.new_price)
            self.writes.append((d.new_price, d.reason))
            self.lag_left = LAG
        return d

    def run(self, ticks: int) -> None:
        for _ in range(ticks):
            self.tick()


# --- случаи 1 и 5 -----------------------------------------------------------------------------


def test_case1_descends_by_step_until_bypass() -> None:
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1218)
    shop.run(400)
    first = shop.writes[: 1218 - 1110]
    assert [p for p, _ in first] == list(range(1217, 1109, -1))
    assert all(r is Reason.BONUS_STEP_DOWN for _, r in first)


def test_case1_waits_for_card_between_steps() -> None:
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1218)
    shop.run(3)  # запись 1217, затем два ожидания
    assert shop.writes == [(1217, Reason.BONUS_STEP_DOWN)]
    assert [d.reason for d in shop.log] == [
        Reason.BONUS_STEP_DOWN,
        Reason.BONUS_CARD_STALE,
        Reason.BONUS_CARD_STALE,
    ]


def test_case5_swings_by_one_step_after_bypass() -> None:
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1218)
    shop.run(400)
    tail = shop.writes[1218 - 1110 :]
    assert len(tail) >= 8
    assert [p for p, _ in tail[:8]] == [1111, 1110, 1111, 1110, 1111, 1110, 1111, 1110]
    for p, r in tail:
        assert (p == 1111) == (r is Reason.BONUS_PROBE_UP)
        assert (p == 1110) == (r is Reason.BONUS_STEP_DOWN)


def test_case5_swings_for_match_strategy_too() -> None:
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1219, strategy=Strategy.MATCH)
    shop.run(400)
    prices = [p for p, _ in shop.writes]
    assert prices[: 1219 - 1110] == list(range(1218, 1109, -1))
    assert prices[1219 - 1110 : 1219 - 1110 + 4] == [1111, 1110, 1111, 1110]


def test_entering_fight_after_ordinary_write() -> None:
    """Вход в борьбу: обычная запись, ожидание без BONUS_CARD_STALE, затем шаг вниз."""
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1500)
    shop.run(1 + LAG + 1)
    assert [d.reason for d in shop.log] == [
        Reason.UNDERCUT_FIRST,
        Reason.ALREADY_AT_TARGET,
        Reason.ALREADY_AT_TARGET,
        Reason.BONUS_STEP_DOWN,
    ]
    assert shop.writes == [(1218, Reason.UNDERCUT_FIRST), (1217, Reason.BONUS_STEP_DOWN)]
    # С этого шага товар в борьбе: дальше ожидание карточки действует.
    shop.run(1)
    assert shop.log[-1].reason is Reason.BONUS_CARD_STALE


def test_product_not_in_bonus_fight_rises_to_target_in_one_step() -> None:
    """Цену 1110 поставили в кабинете, борьбы не было: сразу к обычной цели."""
    shop = Shop(bonus_hidden=1111, option=MinReached.NEXT_PLACE, cur=1110)
    d = shop.tick()
    assert (d.new_price, d.reason) == (1218, Reason.UNDERCUT_FIRST)


def test_bonus_fight_ends_after_ordinary_decision() -> None:
    """Проба дошла до обычной цели: дальше цена сидит, борьба окончена."""
    shop = Shop(bonus_hidden=5000, option=MinReached.NEXT_PLACE, cur=1217)  # K никогда не выше
    shop.last = (Reason.BONUS_PROBE_UP, 1217)
    shop.run(1)
    assert shop.writes == [(1218, Reason.UNDERCUT_FIRST)]
    shop.run(10)
    assert shop.writes == [(1218, Reason.UNDERCUT_FIRST)]


# --- случай 2 ---------------------------------------------------------------------------------


def test_case2_descends_and_holds_minimum() -> None:
    shop = Shop(bonus_hidden=1000, option=MinReached.MIN_PRICE, cur=1218)
    shop.run(500)
    assert shop.cur == LO
    assert [p for p, _ in shop.writes] == list(range(1217, 1099, -1))
    n = len(shop.writes)
    shop.run(10)
    assert len(shop.writes) == n
    assert shop.log[-1].reason is Reason.AT_MIN_PRICE
    assert all(d.reason is Reason.AT_MIN_PRICE for d in shop.log[-5:])
    assert min(d.new_price for d in shop.log if d.new_price is not None) >= LO


# --- случай 3 ---------------------------------------------------------------------------------


def test_case3_cycles_through_recommended() -> None:
    shop = Shop(bonus_hidden=1000, option=MinReached.RECOMMENDED, cur=1218)
    shop.run(1200)
    reasons = [r for _, r in shop.writes]
    prices = [p for p, _ in shop.writes]
    assert reasons.count(Reason.BONUS_RECOMMENDED) >= 2  # круг принят пользователем
    first = prices.index(2000)
    assert prices[first - 1] == 1100
    assert shop.writes[first + 1] == (1218, Reason.UNDERCUT_FIRST)  # сразу к обычной цели (Н5)
    assert shop.writes[first + 2] == (1217, Reason.BONUS_STEP_DOWN)
    assert all(LO <= p <= HI for p in prices)


def test_case3_waiting_after_ordinary_write_is_already_at_target() -> None:
    """Дельта 1: после UNDERCUT_FIRST товар не в борьбе, ожидания карточки нет."""
    shop = Shop(bonus_hidden=1000, option=MinReached.RECOMMENDED, cur=1100)
    shop.run(1)  # BONUS_RECOMMENDED -> 2000
    shop.run(1)  # карточка отстаёт: обычное снижение к цели
    assert shop.writes == [(2000, Reason.BONUS_RECOMMENDED), (1218, Reason.UNDERCUT_FIRST)]
    shop.run(LAG)
    assert [d.reason for d in shop.log[-LAG:]] == [Reason.ALREADY_AT_TARGET] * LAG
    assert Reason.BONUS_CARD_STALE not in {d.reason for d in shop.log}


# --- случай 4 ---------------------------------------------------------------------------------


def test_case4_no_loop_after_next_place() -> None:
    shop = Shop(bonus_hidden=1000, option=MinReached.NEXT_PLACE, cur=1218)
    shop.run(500)
    prices = [p for p, _ in shop.writes]
    assert prices == [*range(1217, 1099, -1), 1218]
    assert shop.writes[-1] == (1218, Reason.BONUS_NEXT_PLACE)
    assert shop.cur == 1218
    # Расчёты 4 и далее: цена 1218, метка на месте, записей нет.
    assert shop.marks == (Unreachable("K", 1220, LO),)
    assert [d.reason for d in shop.log[-5:]] == [Reason.ALREADY_AT_TARGET] * 5
    assert all(d.place is None for d in shop.log[-5:])
    # Дельта 1: ожидание после записи BONUS_NEXT_PLACE — обычное решение, не BONUS_CARD_STALE.
    write_tick = next(
        n for n, d in enumerate(shop.log) if d.reason is Reason.BONUS_NEXT_PLACE and d.new_price
    )
    assert [d.reason for d in shop.log[write_tick + 1 : write_tick + 1 + LAG]] == [
        Reason.ALREADY_AT_TARGET
    ] * LAG


def test_case4_same_trace_without_marks_loops() -> None:
    """Контроль: если метки не передавать, на 1218 бот снова снижает цену (круг)."""
    shop = Shop(bonus_hidden=1000, option=MinReached.NEXT_PLACE, cur=1218, pass_marks=False)
    shop.run(500)
    prices = [p for p, _ in shop.writes]
    nxt = prices.index(1218)
    assert prices[nxt + 1] == 1217
    assert shop.writes[nxt + 1][1] is Reason.BONUS_STEP_DOWN


def test_case4_without_write_repeats_same_decision_and_keeps_mark() -> None:
    shop = Shop(bonus_hidden=1000, option=MinReached.NEXT_PLACE, cur=1100, write=False)
    shop.run(6)
    for d in shop.log:
        assert (d.new_price, d.reason) == (1218, Reason.BONUS_NEXT_PLACE)
        assert d.unreachable == (Unreachable("K", 1220, LO),)
    assert shop.cur == 1100


def test_case4_marked_seller_raises_price_descends_again() -> None:
    """K поднял цену выше метки: метка снимается, спуск заново и новая метка."""
    shop = Shop(bonus_hidden=1000, option=MinReached.NEXT_PLACE, cur=1218)
    shop.run(500)
    assert shop.marks == (Unreachable("K", 1220, LO),)
    original_page = shop.page

    def raised() -> list[Offer]:
        return [Offer("K", 1225) if o.merchant_id == "K" else o for o in original_page()]

    shop.page = raised  # type: ignore[method-assign]
    shop.run(1)
    assert shop.log[-1].reason is Reason.BONUS_STEP_DOWN
    assert shop.log[-1].new_price == 1217
    assert shop.log[-1].unreachable == ()
    shop.run(500)
    assert shop.cur == 1218
    assert shop.marks == (Unreachable("K", 1225, LO),)
