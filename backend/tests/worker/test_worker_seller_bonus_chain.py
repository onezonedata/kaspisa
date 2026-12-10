"""Т34 этапа 29: цепочка «метки из базы -> разбор -> движок» держит границы цены (ADR 0048).

Пока в обработчик не пришло ничего, кроме содержимого столбца `bonus_unreachable` и страницы,
цена из решения лежит в [минимальная, рекомендованная] при любых метках: чужих, устаревших,
испорченных. Цикл с базой на примерах — `test_worker_seller_bonus.py`.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from kaspisa.kaspi.models import Offer as KaspiOffer
from kaspisa.pricing import MinReached, PricingSettings, Strategy, decide_price
from kaspisa.worker.observation import parse_unreachable, to_pricing_offers

MERCHANTS = ["own", "a", "b", "c", "d"]

json_marks = st.lists(
    st.one_of(
        st.fixed_dictionaries(
            {
                "merchant_id": st.sampled_from(MERCHANTS),
                "price": st.integers(min_value=1, max_value=5000),
                "min_price": st.integers(min_value=1, max_value=5000),
            }
        ),
        st.fixed_dictionaries({"merchant_id": st.sampled_from(MERCHANTS)}),
        st.integers(),
        st.none(),
    ),
    max_size=6,
)
raw_column = st.one_of(json_marks, st.dictionaries(st.text(max_size=3), st.integers()), st.none())


@st.composite
def pages(draw: st.DrawFn) -> list[KaspiOffer]:
    merchants = draw(st.permutations(MERCHANTS))
    count = draw(st.integers(min_value=1, max_value=len(MERCHANTS)))
    return [
        KaspiOffer.model_validate(
            {
                "merchantId": merchant,
                "merchantName": merchant,
                "price": draw(st.integers(min_value=1, max_value=3000)),
            }
        )
        for merchant in merchants[:count]
    ]


@settings(max_examples=300, deadline=None)
@given(
    raw=raw_column,
    page=pages(),
    low=st.integers(min_value=100, max_value=1500),
    spread=st.integers(min_value=0, max_value=1500),
    step=st.integers(min_value=1, max_value=50),
    strategy=st.sampled_from(Strategy),
    min_reached=st.sampled_from(MinReached),
    cur_offset=st.integers(min_value=0, max_value=1500),
    engaged=st.booleans(),
    settling=st.booleans(),
    unseen=st.booleans(),
)
def test_marks_from_column_never_push_price_out_of_bounds(
    raw: object,
    page: list[KaspiOffer],
    low: int,
    spread: int,
    step: int,
    strategy: Strategy,
    min_reached: MinReached,
    cur_offset: int,
    engaged: bool,
    settling: bool,
    unseen: bool,
) -> None:
    high = low + spread
    current = low + min(cur_offset, spread)
    config = PricingSettings(
        strategy=strategy,
        min_reached=min_reached,
        min_price=low,
        max_price=high,
        step=step,
        own_merchant_id="own",
        seller_bonus=True,
    )
    decision = decide_price(
        current,
        to_pricing_offers(page),
        config,
        more_offers_unseen=unseen,
        unreachable=parse_unreachable(raw),
        bonus_engaged=engaged,
        card_settling=settling,
    )
    if decision.new_price is not None:
        assert low <= decision.new_price <= high
        assert decision.new_price != current
