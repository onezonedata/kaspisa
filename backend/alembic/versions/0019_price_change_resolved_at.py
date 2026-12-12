"""Время итога записи цены в журнале (ADR 0055).

Upgrade: `price_change.resolved_at` (когда бот выяснил окончательный итог отправленной записи),
без заполнения: у старых строк остаётся NULL.
Downgrade: удаляет столбец; данные столбца теряются, старый код их не знает.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "price_change", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("price_change", "resolved_at")
