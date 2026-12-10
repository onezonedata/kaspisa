"""Типы входа и выхода движка цен. Все цены и шаг — целые тенге."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Strategy(StrEnum):
    """Стратегия магазина (ADR 0043)."""

    BELOW = "below"  # «Ниже конкурента»: цена конкурента минус шаг, не ниже минимальной
    MATCH = "match"  # «Равняться на конкурента»: цена конкурента, не ниже минимальной


class MinReached(StrEnum):
    """Что делать, когда цена конкурента достигла минимальной (ADR 0043).

    Достигла минимальной: для BELOW — цена конкурента ≤ минимальной, для MATCH — < минимальной.
    """

    NEXT_PLACE = "next_place"  # бороться за следующее место
    MIN_PRICE = "min_price"  # опустить до минимальной
    RECOMMENDED = "recommended"  # поставить рекомендованную цену


class Reason(StrEnum):
    """Причина решения; называет сработавшее правило product.md (правила 1-6)."""

    # Цена ставится.
    UNDERCUT_FIRST = "undercut_first"  # правило 2: k-й конкурент, цена минус шаг
    MATCHED_FIRST = "matched_first"  # правило 3: k-й конкурент, цена как у него
    DROPPED_TO_MIN = "dropped_to_min"  # правило 4б: опция «опустить до минимальной»
    MIN_REACHED_RECOMMENDED = "min_reached_recommended"  # правило 4в: рекомендованная
    ALL_BELOW_MIN_RECOMMENDED = "all_below_min_recommended"  # правило 4а: все достигли минимальной
    NO_COMPETITORS_RAISED_TO_MAX = "no_competitors_raised_to_max"  # правило 1: рекомендованная
    # Цена не меняется (NO_CHANGE_REASONS).
    OWN_OFFER_MISSING = "own_offer_missing"  # защита: список недостоверен
    OUT_OF_BOUNDS = "out_of_bounds"  # защита: текущая цена вне границ
    # Список продавцов неполный (ADR 0016), прочитанных конкурентов нет: правило 1 не применяется.
    COMPETITORS_UNSEEN = "competitors_unseen"
    AT_MIN_PRICE = "at_min_price"  # правило 6: опция «минимальная», цель = минимальная = текущая
    ALREADY_AT_TARGET = "already_at_target"  # правило 6
    # Границы цены не заданы (ADR 0030). Движок её не возвращает: решение собирает обработчик.
    BOUNDS_MISSING = "bounds_missing"
    # Правило бонусов продавца (ADR 0048); действует только при PricingSettings.seller_bonus.
    BONUS_STEP_DOWN = (
        "bonus_step_down"  # случай 1: цена на шаг ниже, продавец с ценой выше стоит выше
    )
    BONUS_PROBE_UP = "bonus_probe_up"  # случай 5: обошли, проба поднять цену на шаг
    BONUS_RECOMMENDED = "bonus_recommended"  # случай 3: на минимальной обойти не удалось
    BONUS_NEXT_PLACE = "bonus_next_place"  # случай 4: цена посчитана без недостижимого продавца
    BONUS_CARD_STALE = "bonus_card_stale"  # карточка ещё не показала нашу цену, ждём
    # Проба вверх отложена из-за квоты записи. Движок её не возвращает: решение собирает обработчик.
    BONUS_PROBE_PAUSED = "bonus_probe_paused"


# Закрытый список причин исхода «не менять» (ADR 0043); у каждой причины new_price is None.
NO_CHANGE_REASONS: frozenset[Reason] = frozenset(
    {
        Reason.OWN_OFFER_MISSING,
        Reason.OUT_OF_BOUNDS,
        Reason.COMPETITORS_UNSEEN,
        Reason.AT_MIN_PRICE,
        Reason.ALREADY_AT_TARGET,
        Reason.BOUNDS_MISSING,
        Reason.BONUS_CARD_STALE,
        Reason.BONUS_PROBE_PAUSED,
    }
)


@dataclass(frozen=True, slots=True)
class Offer:
    """Предложение продавца в карточке товара."""

    merchant_id: str
    price: int


@dataclass(frozen=True, slots=True)
class PricingSettings:
    """Настройки расчёта. Повышение цены разрешено всегда, но не выше max_price."""

    strategy: Strategy
    min_reached: MinReached
    min_price: int
    max_price: int  # рекомендованная цена: выше неё бот не ставит никогда
    step: int  # используется стратегией BELOW и правилом бонусов при любой стратегии
    own_merchant_id: str
    seller_bonus: bool = False  # правило бонусов продавца (ADR 0048); по умолчанию выключено


@dataclass(frozen=True, slots=True)
class Unreachable:
    """Метка «продавец недостижим на минимальной цене» (ADR 0048, случай 4).

    price — цена продавца в момент метки, min_price — минимальная цена товара в тот момент.
    Метку хранит обработчик между циклами; движок получает её на вход и возвращает в решении.
    """

    merchant_id: str
    price: int
    min_price: int


@dataclass(frozen=True, slots=True)
class Decision:
    """Решение движка.

    new_price is None означает «не менять»; тогда reason входит в NO_CHANGE_REASONS.
    Если цена задана, она лежит в [min_price, max_price] и не равна текущей: бот никогда
    не ставит цену вне границ. Текущую цену вне границ бот не меняет (OUT_OF_BOUNDS).

    target_price — цель правил 1-5 (в границах); None у OWN_OFFER_MISSING, OUT_OF_BOUNDS,
    COMPETITORS_UNSEEN и BOUNDS_MISSING. competitor — k-й конкурент у UNDERCUT_FIRST и
    MATCHED_FIRST, самый дешёвый — у остальных решений по конкурентам.

    place — место, за которое борется бот: 1 + число самых дешёвых конкурентов, пропущенных
    из-за того, что их цена достигла минимальной. Задано у UNDERCUT_FIRST, MATCHED_FIRST и
    ALREADY_AT_TARGET с той же целью; иначе None. Места считаются без учёта ничьих: при равной
    цене порядок определяет Kaspi.
    """

    new_price: int | None
    reason: Reason
    target_price: int | None = None
    competitor: Offer | None = None
    capped_at_max: bool = False
    place: int | None = None
    # Метки недостижимых продавцов, которые обработчик сохраняет до следующего цикла.
    unreachable: tuple[Unreachable, ...] = ()
