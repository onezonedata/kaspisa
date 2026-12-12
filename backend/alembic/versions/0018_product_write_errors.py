"""Серия ошибок записи по товару (ADR 0053, ADR 0054).

Upgrade: `product.write_error_streak` (серия итоговых ошибок записи подряд, не меньше 0) с
ограничением. Данных не меняет.
Downgrade: обнуляет `shop.write_error_streak` (старый код получает серию короче, а не длиннее),
удаляет строки `product_notice` видов `product_write_errors` и `product_store_anomalies` (старый
код таких видов не знает), затем ограничение и столбец.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "product",
        sa.Column("write_error_streak", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        op.f("ck_product_write_error_streak_not_negative"), "product", "write_error_streak >= 0"
    )


def downgrade() -> None:
    op.execute("UPDATE shop SET write_error_streak = 0")
    op.execute(
        "DELETE FROM product_notice "
        "WHERE kind IN ('product_write_errors', 'product_store_anomalies')"
    )
    op.drop_constraint(op.f("ck_product_write_error_streak_not_negative"), "product", type_="check")
    op.drop_column("product", "write_error_streak")
