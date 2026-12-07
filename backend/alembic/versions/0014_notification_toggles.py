"""Переключатели уведомлений и настройки магазина в журнале действий (ADR 0044).

Upgrade: таблица `notification_setting` (пустая: все уведомления включены) с запретом смены
`tenant_id`; столбец `owner_event.changes` (JSONB, массив) и пять новых видов события в CHECK
(ADR 0044, ADR 0045).
Downgrade: удаляет строки `owner_event` пяти новых видов (число печатается в stderr, сами строки
нет: в них адреса и IP), столбец `changes` и таблицу выбора; выбор уведомлений при откате теряется.
Откат - ручная операция; удалённые события остаются в `update-*.dump`.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-07
"""

import sys
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = (
    "'login', 'password_confirm_failed', 'bot_mode_changed', 'bounds_changed', "
    "'user_added', 'user_removed'"
)
_NEW_KIND_LIST = (
    "shop_settings_changed",
    "shop_credentials_changed",
    "notifications_changed",
    "shop_added",
    "shop_removed",
)
_ALL_KINDS = _OLD_KINDS + ", " + ", ".join(f"'{kind}'" for kind in _NEW_KIND_LIST)


def _recreate_kind_check(kinds: str) -> None:
    # имя «kind» расширяется соглашением до ck_owner_event_kind
    op.drop_constraint("kind", "owner_event", type_="check")
    op.create_check_constraint("kind", "owner_event", f"kind IN ({kinds})")


def upgrade() -> None:
    op.create_table(
        "notification_setting",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_notification_setting_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "kind", name=op.f("pk_notification_setting")),
    )
    op.execute(
        "CREATE TRIGGER notification_setting_tenant_id_immutable BEFORE UPDATE OF tenant_id "
        "ON notification_setting FOR EACH ROW EXECUTE FUNCTION forbid_tenant_change()"
    )
    op.add_column("owner_event", sa.Column("changes", postgresql.JSONB()))
    op.create_check_constraint(
        "changes_is_array",
        "owner_event",
        "changes IS NULL OR jsonb_typeof(changes) = 'array'",
    )
    _recreate_kind_check(_ALL_KINDS)


def downgrade() -> None:
    bind = op.get_bind()
    kinds = sa.bindparam("kinds", value=list(_NEW_KIND_LIST), expanding=True)
    doomed = bind.execute(
        sa.text("SELECT count(*) FROM owner_event WHERE kind IN :kinds").bindparams(kinds)
    ).scalar_one()
    print(f"будет удалено строк owner_event: {doomed}", file=sys.stderr)
    bind.execute(sa.text("DELETE FROM owner_event WHERE kind IN :kinds").bindparams(kinds))
    _recreate_kind_check(_OLD_KINDS)
    op.drop_constraint("changes_is_array", "owner_event", type_="check")
    op.drop_column("owner_event", "changes")
    op.drop_table("notification_setting")  # триггер уходит вместе с таблицей
