"""Две стратегии, опция «при достижении минимальной цены», место в решении (ADR 0043).

Upgrade: стратегии `be_first` -> `below`, `match_first` и `hold_second` -> `match`; у магазинов
новая колонка `min_reached` (у всех `next_place`); с отслеживания снимаются товары, у которых
выключены автоснижение и автоповышение, и товары с выключенным автоснижением и включённым
автоповышением в магазине с выключенным автоповышением магазина (две группы считаются отдельно);
удаляются `shop.excluded_merchant_ids`, `shop.auto_raise_enabled`, `product.auto_decrease`,
`product.auto_raise`; у товара новая колонка `decision_place` (у старых решений `NULL`). Режим
бота магазина не меняется. Итоговые числа печатаются в stderr одной строкой без названий и id.
Downgrade: восстанавливает схему, но не данные: выключатели `false`, автоповышение магазина
`true`, список исключённых пуст, `below` -> `be_first`, `match` -> `match_first`; снятое
отслеживание не возвращается. Миграция необратима по исключённым магазинам, выключателям и
отслеживанию; возврат - из копии `update-*.dump`.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-06
"""

import sys
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STRATEGIES = "strategy IN ('be_first', 'match_first', 'hold_second')"
_NEW_STRATEGIES = "strategy IN ('below', 'match')"
_MIN_REACHED = "min_reached IN ('next_place', 'min_price', 'recommended')"


def _count(sql: str) -> int:
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


def upgrade() -> None:
    bind = op.get_bind()
    op.drop_constraint(op.f("ck_shop_strategy"), "shop", type_="check")
    bind.exec_driver_sql(
        "UPDATE shop SET strategy = CASE strategy WHEN 'be_first' THEN 'below' ELSE 'match' END"
    )
    op.alter_column("shop", "strategy", server_default="below")
    op.create_check_constraint("strategy", "shop", _NEW_STRATEGIES)
    op.add_column(
        "shop",
        sa.Column("min_reached", sa.String(16), nullable=False, server_default="next_place"),
    )
    op.create_check_constraint("min_reached", "shop", _MIN_REACHED)

    by_product = bind.exec_driver_sql(
        "UPDATE product SET tracked = false WHERE tracked AND NOT auto_decrease AND NOT auto_raise"
    ).rowcount
    by_shop = bind.exec_driver_sql(
        "UPDATE product p SET tracked = false FROM shop s "
        "WHERE s.id = p.shop_id AND p.tracked AND NOT p.auto_decrease AND p.auto_raise "
        "AND NOT s.auto_raise_enabled"
    ).rowcount
    left = _count("SELECT count(*) FROM product WHERE tracked")
    bounded = _count(
        "SELECT count(*) FROM product WHERE tracked "
        "AND min_price IS NOT NULL AND max_price IS NOT NULL"
    )
    live = _count(
        "SELECT count(*) FROM product p JOIN shop s ON s.id = p.shop_id "
        "WHERE p.tracked AND p.min_price IS NOT NULL AND p.max_price IS NOT NULL "
        "AND s.bot_mode = 'live'"
    )
    # print, а не logger: у логгера `alembic` стоит NullHandler, сообщение бы потерялось.
    print(
        f"снято с отслеживания: по выключателям товара — {by_product}, "
        f"по выключателю магазина — {by_shop}; осталось отслеживаемых — {left}, "
        f"из них с границами — {bounded}, из них в режиме «работает» — {live}",
        file=sys.stderr,
    )

    op.drop_column("shop", "excluded_merchant_ids")
    op.drop_column("shop", "auto_raise_enabled")
    op.drop_column("product", "auto_decrease")
    op.drop_column("product", "auto_raise")

    op.add_column("product", sa.Column("decision_place", sa.Integer()))
    op.create_check_constraint(
        "decision_place_with_reason",
        "product",
        "decision_place IS NULL OR decision_reason IS NOT NULL",
    )
    op.create_check_constraint(
        "decision_place_positive", "product", "decision_place IS NULL OR decision_place >= 1"
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_constraint(op.f("ck_product_decision_place_positive"), "product", type_="check")
    op.drop_constraint(op.f("ck_product_decision_place_with_reason"), "product", type_="check")
    op.drop_column("product", "decision_place")

    op.add_column(
        "product",
        sa.Column("auto_raise", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "product",
        sa.Column("auto_decrease", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "shop",
        sa.Column(
            "auto_raise_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )
    op.add_column(
        "shop",
        sa.Column(
            "excluded_merchant_ids",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )

    op.drop_constraint(op.f("ck_shop_min_reached"), "shop", type_="check")
    op.drop_column("shop", "min_reached")
    op.drop_constraint(op.f("ck_shop_strategy"), "shop", type_="check")
    bind.exec_driver_sql(
        "UPDATE shop SET strategy = CASE strategy WHEN 'below' THEN 'be_first' "
        "ELSE 'match_first' END"
    )
    op.alter_column("shop", "strategy", server_default="be_first")
    op.create_check_constraint("strategy", "shop", _OLD_STRATEGIES)
