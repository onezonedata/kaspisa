"""Примеры на очищенном ответе Kaspi docs/fixtures/kaspi/offers.json."""

from __future__ import annotations

import json
from pathlib import Path

from kaspisa.pricing import (
    MinReached,
    Offer,
    PricingSettings,
    Reason,
    Strategy,
    decide_price,
)

FIXTURE = Path(__file__).resolve().parents[3] / "docs" / "fixtures" / "kaspi" / "offers.json"
OWN = "90100001"  # Магазин 3


def load_offers() -> list[Offer]:
    """Разбирает ответ Kaspi в предложения (порядок Kaspi сохраняется)."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [Offer(str(o["merchantId"]), int(o["price"])) for o in data["offers"]]


def make(**kw: object) -> PricingSettings:
    base: dict[str, object] = {
        "strategy": Strategy.BELOW,
        "min_reached": MinReached.NEXT_PLACE,
        "min_price": 2000,
        "max_price": 5000,
        "step": 1,
        "own_merchant_id": OWN,
    }
    base.update(kw)
    return PricingSettings(**base)  # type: ignore[arg-type]


def test_f1_below_first_of_equals() -> None:
    d = decide_price(2998, load_offers(), make())
    assert (d.new_price, d.reason, d.place) == (2642, Reason.UNDERCUT_FIRST, 1)
    assert d.competitor is not None
    assert d.competitor.merchant_id == "90100003"


def test_f2_match() -> None:
    d = decide_price(2998, load_offers(), make(strategy=Strategy.MATCH))
    assert (d.new_price, d.reason, d.place) == (2643, Reason.MATCHED_FIRST, 1)


def test_f3_below_skips_two_at_min_next_place() -> None:
    # Двое по 2643 ниже минимальной 2700: пропущены, борьба за 3-е место; цель 2998 - 1.
    d = decide_price(3200, load_offers(), make(min_price=2700))
    assert (d.new_price, d.reason, d.place) == (2997, Reason.UNDERCUT_FIRST, 3)
    assert d.competitor == Offer("90100004", 2998)


def test_f4_min_price_option() -> None:
    d = decide_price(2998, load_offers(), make(min_price=2700, min_reached=MinReached.MIN_PRICE))
    assert (d.new_price, d.reason, d.place) == (2700, Reason.DROPPED_TO_MIN, None)
    assert d.competitor == Offer("90100003", 2643)


def test_f5_recommended_option() -> None:
    s = make(min_price=2700, min_reached=MinReached.RECOMMENDED)
    d = decide_price(2998, load_offers(), s)
    assert (d.new_price, d.reason) == (5000, Reason.MIN_REACHED_RECOMMENDED)
