"""Цена с учётом бонусов продавца (ADR 0048).

Upgrade: `shop.seller_bonus` (логическое, по умолчанию выключено: у существующих магазинов
решения бота не меняются) и `product.bonus_unreachable` (JSONB, по умолчанию пустой массив:
метки недостижимых продавцов).
Downgrade: удаляет оба столбца; метки и выбор настройки теряются.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shop",
        sa.Column("seller_bonus", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "product",
        sa.Column(
            "bonus_unreachable",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("product", "bonus_unreachable")
    op.drop_column("shop", "seller_bonus")
