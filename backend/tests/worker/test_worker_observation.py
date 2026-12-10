"""Т41: числа наблюдений товара (страницы карточки - ADR 0016)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kaspisa.kaspi.models import Offer, OffersPage
from kaspisa.pricing import (
    MinReached,
    PricingSettings,
    Reason,
    Strategy,
    Unreachable,
    decide_price,
)
from kaspisa.pricing import (
    Offer as PricingOffer,
)
from kaspisa.worker.observation import (
    card_longer,
    more_offers_unseen,
    observe,
    parse_unreachable,
    position_of,
    to_pricing_offers,
)

FIXTURES = Path(__file__).resolve().parents[3] / "docs" / "fixtures" / "kaspi"


def _offer(merchant: str, price: int, preorder: int = 0) -> Offer:
    return Offer.model_validate(
        {"merchantId": merchant, "merchantName": merchant, "price": price, "preorder": preorder}
    )


def _page(offers: list[Offer], total: int | None = None) -> OffersPage:
    return OffersPage(offers=offers, total=len(offers) if total is None else total)


def test_position_competitors_first_place() -> None:
    offers = [
        _offer("excluded", 80),
        _offer("a", 90),
        _offer("own", 100),
        _offer("b", 100),
        _offer("c", 120),
    ]
    result = observe(_page(offers, 30), own_merchant_id="own", own_price=100)
    assert result.position == 3  # номер строки в ответе Kaspi
    assert result.position_over is None
    assert result.competitors_count == 29  # total без своего магазина
    assert result.first_place_price == 80


def test_position_is_kaspi_row_number_not_price_rank() -> None:
    """ADR 0048: продавец с ценой выше стоит выше нас - место по порядку Kaspi, не по цене."""
    offers = [_offer("a", 1220), _offer("own", 1219), _offer("b", 1224)]
    result = observe(_page(offers, 3), own_merchant_id="own", own_price=1219)
    assert result.position == 2  # по цене было бы 1
    assert result.first_place_price == 1219  # минимум по прочитанным (ADR 0048, Н7)


def test_position_is_first_own_row() -> None:
    """Две строки своего магазина: берётся первая (Н13)."""
    offers = [_offer("a", 90), _offer("own", 100), _offer("own", 95)]
    assert position_of(offers, "own") == 2
    assert position_of([_offer("a", 90)], "own") is None


@pytest.mark.parametrize(
    ("total", "came", "own_row", "position", "over", "competitors"),
    [
        (22, 19, None, None, 20, 22),
        (22, 19, 3, 3, None, 21),
        (21, 19, None, None, 20, 21),
        (21, 19, 19, 19, None, 20),
        (21, 20, None, None, 20, 21),
        (21, 20, 20, 20, None, 20),
        (20, 19, None, None, None, 20),
        (2, 1, 1, 1, None, 1),
        (1, 1, 1, 1, None, 0),
        (25, 0, None, None, None, 25),
    ],
)
def test_count_and_place_when_page_is_short(
    total: int,
    came: int,
    own_row: int | None,
    position: int | None,
    over: int | None,
    competitors: int,
) -> None:
    """Т23: таблица 5.2 проекта - скрытый продавец делает страницу короче, чем `total`."""
    offers = [_offer(f"m{i}", 100 + i) for i in range(came)]
    if own_row is not None:
        offers[own_row - 1] = _offer("own", 100 + own_row - 1)
    seen = observe(_page(offers, total), own_merchant_id="own", own_price=500)
    assert (seen.position, seen.position_over, seen.competitors_count) == (
        position,
        over,
        competitors,
    )
    assert more_offers_unseen(_page(offers, total)) is (total > came)


def test_card_longer() -> None:
    """Т24: карточка длиннее страницы - `total` больше размера страницы, а не числа строк."""
    assert not card_longer(_page([_offer("a", 1)], 20))
    assert card_longer(_page([_offer("a", 1)], 21))
    assert not card_longer(_page([], 0))


def test_reordered_example_bot_sees_seller_above_with_higher_price() -> None:
    """Т5 (в части обработчика): на примере с перестановкой продавец выше с ценой выше виден;
    при включённой настройке решение - снижение на шаг, при выключенной - прежнее."""
    page = OffersPage.model_validate(
        json.loads((FIXTURES / "offers-reordered-browser-2026-12-07.json").read_text())
    )
    own = "90200102"
    assert position_of(page.offers, own) == 2
    offers = to_pricing_offers(page.offers)
    assert offers[0].price > offers[1].price and offers[0].merchant_id != own

    def settings(*, bonus: bool) -> PricingSettings:
        return PricingSettings(
            strategy=Strategy.BELOW,
            min_reached=MinReached.NEXT_PLACE,
            min_price=1100,
            max_price=2000,
            step=1,
            own_merchant_id=own,
            seller_bonus=bonus,
        )

    on = decide_price(1219, offers, settings(bonus=True), more_offers_unseen=True)
    assert (on.new_price, on.reason) == (1218, Reason.BONUS_STEP_DOWN)
    assert on.competitor == PricingOffer(merchant_id="90200101", price=1220)
    off = decide_price(1219, offers, settings(bonus=False), more_offers_unseen=True)
    assert off.new_price is None
    assert off.reason is Reason.ALREADY_AT_TARGET


def test_server_limit20_fixture() -> None:
    """Снятый с сервера ответ на `limit: 20`: 20 строк, `total` 21, свой магазин - вторая строка."""
    raw = json.loads((FIXTURES / "offers-server-2026-12-07-limit20.json").read_text())
    page = OffersPage.model_validate(raw)
    result = observe(page, own_merchant_id="90200002", own_price=1220)
    assert (result.position, result.position_over) == (2, None)
    assert result.competitors_count == 20
    assert result.first_place_price == 1219
    absent = observe(page, own_merchant_id="absent", own_price=1500)
    assert (absent.position, absent.position_over) == (None, 20)


def test_parse_unreachable_roundtrip() -> None:
    raw = [
        {"merchant_id": "k", "price": 1220, "min_price": 1100},
        {"merchant_id": "z", "price": 1500, "min_price": 900},
    ]
    assert parse_unreachable(raw) == [Unreachable("k", 1220, 1100), Unreachable("z", 1500, 900)]
    assert parse_unreachable([]) == []


@pytest.mark.parametrize(
    "raw",
    [
        {},
        "text",
        None,
        5,
        [1],
        [None],
        [{"merchant_id": "k"}],
        [{"merchant_id": "k", "price": 0, "min_price": 5}],
        [{"merchant_id": "k", "price": 5, "min_price": 0}],
        [{"merchant_id": "k", "price": "5", "min_price": 5}],
        [{"merchant_id": "k", "price": True, "min_price": 5}],
        [{"merchant_id": 7, "price": 5, "min_price": 5}],
        [{"merchant_id": "", "price": 5, "min_price": 5}],
        [{"merchant_id": "k", "price": 5.5, "min_price": 5}],
        # один хороший элемент не спасает список с плохим
        [
            {"merchant_id": "k", "price": 5, "min_price": 5},
            {"merchant_id": "z", "price": -1, "min_price": 5},
        ],
    ],
)
def test_parse_unreachable_corrupt_gives_empty(raw: object) -> None:
    """Т33: любая ошибка формата даёт пустой список, исключения нет."""
    assert parse_unreachable(raw) == []


def test_alone_in_card() -> None:
    result = observe(_page([_offer("own", 100)]), own_merchant_id="own", own_price=100)
    assert (result.position, result.position_over) == (1, None)
    assert (result.competitors_count, result.first_place_price) == (0, 100)


def test_own_absent_beyond_read_pages_is_over() -> None:
    """Своего магазина нет на двух страницах, карточка длиннее - позиция «20+»."""
    offers = [_offer(f"m{i}", 100 + i) for i in range(20)]
    result = observe(_page(offers, 57), own_merchant_id="own", own_price=500)
    assert (result.position, result.position_over) == (None, 20)
    assert result.competitors_count == 57  # своего магазина в выдаче не видно
    assert result.first_place_price == 100


def test_own_absent_from_whole_card_has_no_position() -> None:
    """Карточка прочитана целиком, своего магазина нет - позиции нет (не «N+»)."""
    result = observe(_page([_offer("a", 120)]), own_merchant_id="own", own_price=100)
    assert (result.position, result.position_over) == (None, None)
    assert (result.competitors_count, result.first_place_price) == (1, 100)


def test_more_offers_unseen() -> None:
    assert more_offers_unseen(_page([_offer("a", 1)], 2))
    assert not more_offers_unseen(_page([_offer("a", 1)], 1))
    assert not more_offers_unseen(_page([], 0))


def test_server_fixture() -> None:
    """Снятый с сервера ответ: свой магазин Magazin5 (2 999) - третий из четырёх."""
    raw = json.loads((FIXTURES / "offers-server-2026-11-15.json").read_text())
    page = OffersPage.model_validate(raw)
    result = observe(page, own_merchant_id="Magazin5", own_price=2999)
    assert (result.position, result.position_over) == (3, None)
    assert (result.competitors_count, result.first_place_price) == (3, 2998)
    assert not more_offers_unseen(page)


def test_pricing_offers_keep_all_sellers() -> None:
    converted = to_pricing_offers([_offer("own", 100), _offer("a", 90)])
    assert [(o.merchant_id, o.price) for o in converted] == [("own", 100), ("a", 90)]


def test_preorder_seller_is_a_competitor() -> None:
    """Продавец с предзаказом - обычный конкурент (решение пользователя 2026-11-17)."""
    offers = [_offer("pre", 900, preorder=7), _offer("own", 1000)]
    settings = PricingSettings(
        strategy=Strategy.BELOW,
        min_reached=MinReached.NEXT_PLACE,
        min_price=500,
        max_price=2000,
        step=1,
        own_merchant_id="own",
    )
    decision = decide_price(1000, to_pricing_offers(offers), settings)
    assert (decision.new_price, decision.reason) == (899, Reason.UNDERCUT_FIRST)
    seen = observe(_page(offers), own_merchant_id="own", own_price=1000)
    assert (seen.position, seen.competitors_count, seen.first_place_price) == (2, 1, 900)


def test_empty_page_with_total_has_no_position() -> None:
    result = observe(_page([], 30), own_merchant_id="own", own_price=100)
    assert (result.position, result.position_over, result.competitors_count) == (None, None, 30)


def test_cheapest_competitor_skips_own() -> None:
    """ADR 0030, 0043: самый дешёвый конкурент - без своего магазина, первый по порядку."""
    from kaspisa.worker.observation import cheapest_competitor

    offers = [
        _offer("own", 50),
        _offer("x", 60),
        _offer("a", 90),
        _offer("b", 90),
        _offer("c", 120),
    ]
    found = cheapest_competitor(offers, "own")
    assert found is not None
    assert (found.merchant_id, found.price) == ("x", 60)
    assert cheapest_competitor([_offer("own", 50)], "own") is None
    assert cheapest_competitor([], "own") is None
