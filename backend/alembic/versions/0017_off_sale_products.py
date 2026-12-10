"""Товары, снятые с продажи: отметки скрытия и подтверждающего чтения (ADR 0050).

Upgrade: `product.off_sale_at` (снят и скрыт), `product.availability_checked_at` (последнее
подтверждающее чтение); ограничение `off_sale_not_tracked`. Данных не переносит: столбцы пусты.
Downgrade: удаляет ограничение и столбцы и строки `product_notice` видов-событий
(`product_off_sale`, `product_back_on_sale`, `product_new`); прочие строки остаются.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("off_sale_at", "availability_checked_at")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("product", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "off_sale_not_tracked", "product", "off_sale_at IS NULL OR NOT tracked"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM product_notice WHERE kind IN "
        "('product_off_sale', 'product_back_on_sale', 'product_new')"
    )
    op.drop_constraint("off_sale_not_tracked", "product", type_="check")
    for name in reversed(COLUMNS):
        op.drop_column("product", name)
