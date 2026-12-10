"""Новые уведомления Telegram: данные для событий и состояний (ADR 0049).

Upgrade: `price_change.place`, `min_price`, `notify_pending` (+ частичный индекс ждущих строк);
`product.skip_since` (начало серии пропусков; у товаров с причиной пропуска равно `skipped_at`);
`shop.worker_seen_at` и три ключа эпизодов (`reauth_notified_at`, `idle_notified_at`,
`catalog_notified_at`); таблицы `product_notice` и `notification_state` (пустые) с запретом смены
`tenant_id`. Старые строки журнала получают `notify_pending = false`: событий они не дают.
Downgrade: удаляет таблицы и столбцы; отметки уведомлений теряются, повторное обновление снова
начинается с посева. Строки `notification_setting` не трогает.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("price_change", sa.Column("place", sa.Integer(), nullable=True))
    op.add_column("price_change", sa.Column("min_price", sa.Integer(), nullable=True))
    op.add_column(
        "price_change",
        sa.Column("notify_pending", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_check_constraint("place_positive", "price_change", "place IS NULL OR place >= 1")
    op.create_check_constraint(
        "min_price_positive", "price_change", "min_price IS NULL OR min_price >= 1"
    )
    op.create_index(
        "ix_price_change_notify_pending",
        "price_change",
        ["tenant_id", "id"],
        postgresql_where=sa.text("notify_pending"),
    )

    op.add_column("product", sa.Column("skip_since", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE product SET skip_since = skipped_at WHERE skip_reason IS NOT NULL")
    op.create_check_constraint(
        "skip_since_with_reason", "product", "(skip_reason IS NULL) = (skip_since IS NULL)"
    )

    op.add_column(
        "shop",
        sa.Column(
            "worker_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    for name in ("reauth_notified_at", "idle_notified_at", "catalog_notified_at"):
        op.add_column("shop", sa.Column(name, sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "product_notice",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("handled", sa.Boolean(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["product.tenant_id", "product.id"],
            name=op.f("fk_product_notice_tenant_id_product_id_product"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "product_id", "kind", name=op.f("pk_product_notice")),
    )
    op.execute(
        "CREATE TRIGGER product_notice_tenant_id_immutable BEFORE UPDATE OF tenant_id "
        "ON product_notice FOR EACH ROW EXECUTE FUNCTION forbid_tenant_change()"
    )

    op.create_table(
        "notification_state",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("digest_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("daily_on", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_notification_state_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_notification_state")),
    )
    op.execute(
        "CREATE TRIGGER notification_state_tenant_id_immutable BEFORE UPDATE OF tenant_id "
        "ON notification_state FOR EACH ROW EXECUTE FUNCTION forbid_tenant_change()"
    )


def downgrade() -> None:
    op.drop_table("notification_state")  # триггер уходит вместе с таблицей
    op.drop_table("product_notice")
    for name in ("catalog_notified_at", "idle_notified_at", "reauth_notified_at", "worker_seen_at"):
        op.drop_column("shop", name)
    op.drop_constraint("skip_since_with_reason", "product", type_="check")
    op.drop_column("product", "skip_since")
    op.drop_index("ix_price_change_notify_pending", table_name="price_change")
    op.drop_constraint("min_price_positive", "price_change", type_="check")
    op.drop_constraint("place_positive", "price_change", type_="check")
    op.drop_column("price_change", "notify_pending")
    op.drop_column("price_change", "min_price")
    op.drop_column("price_change", "place")
