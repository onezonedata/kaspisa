"""Модели данных. Расшифрованных значений и relationship() в моделях нет."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kaspisa.db.base import Base
from kaspisa.pricing.types import MinReached, Strategy


class ShopConnectionState(StrEnum):
    """Состояние подключения магазина к Kaspi."""

    NOT_CONNECTED = "not_connected"
    AWAITING_CODE = "awaiting_code"
    CONNECTED = "connected"
    REAUTH_REQUIRED = "reauth_required"


class BotMode(StrEnum):
    """Режим бота магазина (ADR 0024): выключен, проверка без записи, работает."""

    OFF = "off"
    DRY_RUN = "dry_run"
    LIVE = "live"


class OwnerEventKind(StrEnum):
    """Вид события журнала действий владельца (ADR 0024)."""

    LOGIN = "login"
    PASSWORD_CONFIRM_FAILED = "password_confirm_failed"  # noqa: S105 (код события, не пароль)
    BOT_MODE_CHANGED = "bot_mode_changed"
    BOUNDS_CHANGED = "bounds_changed"
    USER_ADDED = "user_added"
    USER_REMOVED = "user_removed"
    SHOP_SETTINGS_CHANGED = "shop_settings_changed"
    SHOP_CREDENTIALS_CHANGED = "shop_credentials_changed"
    NOTIFICATIONS_CHANGED = "notifications_changed"
    SHOP_ADDED = "shop_added"
    SHOP_REMOVED = "shop_removed"


class SaleKind(StrEnum):
    """Вид-событие `product_notice`: снятие, возврат, новый товар (ADR 0050), ошибки записи (0053).

    Не `NotificationKind`: у этих видов нет своих переключателей в настройках. Переключатель
    задаёт таблица `SALE_TOGGLE` в `api/notices.py`: В4 для снятия, возврата и нового товара,
    Б1 для выключения товара после ошибок записи или изменения складов (ADR 0054).
    """

    OFF_SALE = "product_off_sale"  # бот выключил товар: снят с продажи
    BACK = "product_back_on_sale"  # скрытый товар снова в продаже
    NEW = "product_new"  # в выдаче артикул, которого в базе не было
    WRITE_ERRORS = "product_write_errors"  # бот выключил товар: Kaspi не применил цену 3 раза
    STORE_ANOMALIES = "product_store_anomalies"  # бот выключил товар: Kaspi изменил склады


class NotificationKind(StrEnum):
    """Вид уведомления Telegram, который владелец может включить и выключить (ADR 0044).

    В базе только код (`Text`): новые виды добавляются без миграции.
    """

    NEW_DEVICE = "new_device"  # А1
    MIN_PRICE_LOWERED = "min_price_lowered"  # А2
    BOT_LIVE = "bot_live"  # А3
    USER_ADDED = "user_added"  # А4
    USER_REMOVED = "user_removed"  # А5
    SHOP_ADDED_REMOVED = "shop_added_removed"  # А7
    BOT_HALTED = "bot_halted"  # Б1
    NEW_VERSION = "new_version"  # Б5
    STOCK_RESET = "stock_reset"  # В1
    # Этап 30 (ADR 0049). Порядок значений - порядок пометок в сводке.
    REAUTH_NEEDED = "reauth_needed"  # Б2
    WORKER_IDLE = "worker_idle"  # Б3
    CATALOG_STALE = "catalog_stale"  # Б4
    WRITE_REFUSED = "write_refused"  # В2
    WRITE_UNCONFIRMED = "write_unconfirmed"  # В3
    PRODUCT_MISSING = "product_missing"  # В4
    CHECK_FAILING = "check_failing"  # В5
    RECOMMENDED_NO_COMPETITORS = "recommended_no_competitors"  # Г1
    RECOMMENDED_ALL_AT_MIN = "recommended_all_at_min"  # Г2
    RECOMMENDED_BY_OPTION = "recommended_by_option"  # Г3
    CAPPED_AT_RECOMMENDED = "capped_at_recommended"  # Г4
    MIN_BY_OPTION = "min_by_option"  # Г5
    MIN_FLOOR = "min_floor"  # Г6
    NOT_FIRST_PLACE = "not_first_place"  # Г7
    OWN_OFFER_MISSING = "own_offer_missing"  # Г8
    PRICE_OUT_OF_BOUNDS = "price_out_of_bounds"  # Г9
    BOUNDS_MISSING = "bounds_missing"  # Г10
    COMPETITORS_UNSEEN = "competitors_unseen"  # Г11
    DAILY_SUMMARY = "daily_summary"  # Г12


# Виды, выключенные по умолчанию: без строки выбора сообщения не приходят (ADR 0049).
NOTIFICATIONS_OFF_BY_DEFAULT: frozenset[NotificationKind] = frozenset(
    {
        NotificationKind.CATALOG_STALE,
        NotificationKind.WRITE_UNCONFIRMED,
        NotificationKind.CHECK_FAILING,
        NotificationKind.CAPPED_AT_RECOMMENDED,
        NotificationKind.BOUNDS_MISSING,
        NotificationKind.COMPETITORS_UNSEEN,
        NotificationKind.DAILY_SUMMARY,
    }
)


class PriceChangeResult(StrEnum):
    """Чем закончилась запись цены."""

    APPLIED = "applied"
    DRY_RUN = "dry_run"
    FAILED = "failed"
    UNCONFIRMED = "unconfirmed"
    # решение «не менять»: строка журнала с `new_price = old_price` (ADR 0020)
    NO_CHANGE = "no_change"


class SkipReason(StrEnum):
    """Почему последняя проверка товара пропущена (ADR 0017); в базе только код."""

    LISTING_MISSING = "listing_missing"
    OWN_PRICE_UNKNOWN = "own_price_unknown"
    ENGINE_REJECTED = "engine_rejected"
    RESPONSE_FORMAT = "response_format"
    KASPI_ERROR = "kaspi_error"


class PriceWriteStatus(StrEnum):
    """Состояние отправленной записи цены (запрет и подтверждение)."""

    SENDING = "sending"
    RECEIPT = "receipt"
    UNKNOWN = "unknown"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"


def _in_list(column: str, values: type[StrEnum]) -> str:
    items = ", ".join(f"'{v.value}'" for v in values)
    return f"{column} IN ({items})"


class Tenant(Base):
    __tablename__ = "tenant"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"Tenant(id={self.id})"


class User(Base):
    __tablename__ = "app_user"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        UniqueConstraint("email", name="uq_app_user_email"),
        Index("ix_app_user_tenant_id", "tenant_id"),
        # Администратор в арендаторе не больше одного (ADR 0039).
        Index(
            "uq_app_user_tenant_id_admin",
            "tenant_id",
            unique=True,
            postgresql_where=text("is_admin"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tenant.id", ondelete="CASCADE", name="fk_app_user_tenant_id_tenant")
    )
    email: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    # Роль ставит только `register_first`; API смены роли нет (ADR 0039).
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"User(id={self.id}, tenant_id={self.tenant_id})"


DEFAULT_CITY_ID = "710000000"  # Астана: город сверки нового магазина (ADR 0032)


class Shop(Base):
    __tablename__ = "shop"
    __table_args__ = (
        CheckConstraint(_in_list("connection_state", ShopConnectionState), name="connection_state"),
        CheckConstraint(_in_list("strategy", Strategy), name="strategy"),
        CheckConstraint(_in_list("min_reached", MinReached), name="min_reached"),
        CheckConstraint("default_step >= 1", name="default_step_positive"),
        CheckConstraint(_in_list("bot_mode", BotMode), name="bot_mode"),
        CheckConstraint(
            "connection_state <> 'connected' "
            "OR (merchant_uid IS NOT NULL AND session_enc IS NOT NULL)",
            name="connected_requires_session",
        ),
        CheckConstraint("(halt_reason IS NULL) = (halted_at IS NULL)", name="halt_both_or_none"),
        CheckConstraint("login_error_streak >= 0", name="login_error_streak_not_negative"),
        CheckConstraint("write_error_streak >= 0", name="write_error_streak_not_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_shop_tenant_id_id"),
        Index("ix_shop_claimed_until", "claimed_until"),
        Index(
            "uq_shop_merchant_uid",
            "merchant_uid",
            unique=True,
            postgresql_where=text("merchant_uid IS NOT NULL"),
        ),
        Index("ix_shop_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tenant.id", ondelete="CASCADE", name="fk_shop_tenant_id_tenant")
    )
    merchant_uid: Mapped[str | None] = mapped_column(Text)
    login_enc: Mapped[bytes] = mapped_column(LargeBinary)
    password_enc: Mapped[bytes] = mapped_column(LargeBinary)
    session_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    connection_state: Mapped[str] = mapped_column(
        String(32), default=ShopConnectionState.NOT_CONNECTED.value, server_default="not_connected"
    )
    connection_error: Mapped[str | None] = mapped_column(Text)
    connection_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    connection_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    strategy: Mapped[str] = mapped_column(
        String(32), default=Strategy.BELOW.value, server_default="below"
    )
    # Что делать, когда цена конкурента достигла минимальной (ADR 0043).
    min_reached: Mapped[str] = mapped_column(
        String(16), default=MinReached.NEXT_PLACE.value, server_default="next_place"
    )
    # Правило бонусов продавца (ADR 0048): по умолчанию выключено.
    seller_bonus: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    city_id: Mapped[str | None] = mapped_column(Text)
    default_step: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    bot_mode: Mapped[str] = mapped_column(
        String(16), default=BotMode.OFF.value, server_default="off"
    )
    # Аренда магазина обработчиком и срок пропуска (см. ADR 0008).
    claimed_by: Mapped[str | None] = mapped_column(Text)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Остановка бота магазина: снимает только человек.
    halt_reason: Mapped[str | None] = mapped_column(Text)
    halted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # `halted_at` той остановки, по которой исход уведомления окончательный (ADR 0025).
    halt_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    login_error_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Больше не пишется (ADR 0053): серия ошибок записи ведётся по товару.
    write_error_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Версия состояния, созданная автовходом и ещё не подтверждённая запросом кабинета.
    unproven_login_version: Mapped[int | None] = mapped_column(Integer)
    # Загрузка каталога: последняя успешная (кнопка или обработчик) и пауза после сбоя.
    catalog_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    catalog_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Отметка «обработчик жив» (Б3, ADR 0049): её ставит главный цикл обработчика.
    worker_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Ключи эпизодов уведомлений Б2, Б3, Б4: значение, по которому исход окончательный.
    reauth_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idle_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    catalog_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"Shop(id={self.id}, tenant_id={self.tenant_id}, "
            f"merchant_uid={self.merchant_uid!r}, connection_state={self.connection_state!r})"
        )


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shop_id"],
            ["shop.tenant_id", "shop.id"],
            ondelete="CASCADE",
            name="fk_product_tenant_id_shop_id_shop",
        ),
        UniqueConstraint("shop_id", "sku", name="uq_product_shop_id_sku"),
        UniqueConstraint("tenant_id", "id", name="uq_product_tenant_id_id"),
        CheckConstraint("min_price IS NULL OR min_price >= 1", name="min_price_positive"),
        CheckConstraint(
            "min_price_anchor IS NULL OR min_price_anchor >= 1", name="min_price_anchor_positive"
        ),
        CheckConstraint("max_price IS NULL OR max_price >= 1", name="max_price_positive"),
        CheckConstraint(
            "min_price IS NULL OR max_price IS NULL OR min_price <= max_price",
            name="min_not_above_max",
        ),
        CheckConstraint("step >= 1", name="step_positive"),
        CheckConstraint(
            "current_price IS NULL OR current_price >= 1", name="current_price_positive"
        ),
        CheckConstraint("position IS NULL OR position >= 1", name="position_positive"),
        CheckConstraint(
            "position_over IS NULL OR position_over >= 1", name="position_over_positive"
        ),
        CheckConstraint("position IS NULL OR position_over IS NULL", name="position_or_over"),
        CheckConstraint(
            "competitors_count IS NULL OR competitors_count >= 0",
            name="competitors_count_not_negative",
        ),
        CheckConstraint(
            "first_place_price IS NULL OR first_place_price >= 1", name="first_place_price_positive"
        ),
        CheckConstraint(
            "(skip_reason IS NULL) = (skipped_at IS NULL)", name="skip_reason_with_time"
        ),
        CheckConstraint(
            "(skip_reason IS NULL) = (skip_since IS NULL)", name="skip_since_with_reason"
        ),
        CheckConstraint("skip_reason IS NULL OR decision_reason IS NULL", name="skip_or_decision"),
        CheckConstraint(
            "decision_target_price IS NULL OR decision_reason IS NOT NULL",
            name="decision_target_with_reason",
        ),
        CheckConstraint(
            "decision_write IS NULL OR decision_reason IS NOT NULL",
            name="decision_write_with_reason",
        ),
        CheckConstraint(
            "decision_target_price IS NULL OR decision_target_price >= 1",
            name="decision_target_price_positive",
        ),
        CheckConstraint(
            "decision_place IS NULL OR decision_reason IS NOT NULL",
            name="decision_place_with_reason",
        ),
        CheckConstraint(
            "decision_place IS NULL OR decision_place >= 1", name="decision_place_positive"
        ),
        CheckConstraint(
            "(stock_reset_at IS NULL) = (stock_reset_points IS NULL)",
            name="stock_reset_with_points",
        ),
        # Скрытый снятый товар не отслеживается (ADR 0050).
        CheckConstraint("off_sale_at IS NULL OR NOT tracked", name="off_sale_not_tracked"),
        CheckConstraint("write_error_streak >= 0", name="write_error_streak_not_negative"),
        Index(
            "ix_product_shop_id_last_checked_at",
            "shop_id",
            "last_checked_at",
            postgresql_where=text("tracked"),
        ),
        Index(
            "ix_product_stock_reset_at",
            "tenant_id",
            "stock_reset_at",
            "id",
            postgresql_where=text("stock_reset_at IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    shop_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sku: Mapped[str] = mapped_column(Text)
    master_sku: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    min_price: Mapped[int | None] = mapped_column(Integer)
    max_price: Mapped[int | None] = mapped_column(Integer)
    # Якорь минимума (ADR 0024): от него меряется «опасное» снижение; без пароля только растёт.
    min_price_anchor: Mapped[int | None] = mapped_column(Integer)
    step: Mapped[int] = mapped_column(Integer)
    current_price: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int | None] = mapped_column(Integer)
    # Своего магазина нет среди N прочитанных продавцов карточки, а их больше: «N+» (ADR 0016).
    position_over: Mapped[int | None] = mapped_column(Integer)
    competitors_count: Mapped[int | None] = mapped_column(Integer)
    first_place_price: Mapped[int | None] = mapped_column(Integer)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Причина пропуска последней проверки (код `SkipReason`) и время этой проверки.
    skip_reason: Mapped[str | None] = mapped_column(Text)
    skipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Начало серии пропусков одного класса (В5, ADR 0049): есть ровно тогда, когда есть причина.
    skip_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Решение последней проверки (ADR 0020): код причины, цель и итог записи для «менять».
    # Взаимоисключающе с `skip_reason`.
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decision_target_price: Mapped[int | None] = mapped_column(Integer)
    decision_write: Mapped[str | None] = mapped_column(Text)
    # Место, за которое борется бот (ADR 0043); только вместе с причиной решения.
    decision_place: Mapped[int | None] = mapped_column(Integer)
    # Метки недостижимых продавцов (ADR 0048, случай 4): массив {merchant_id, price, min_price}.
    # В API не отдаётся; разбор с ошибкой формата даёт пустой список (`parse_unreachable`).
    bonus_unreachable: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Отслеживается ли товар ботом (по умолчанию нет).
    tracked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Бот выключил товар из-за сброса остатка (ADR 0038): время и точки через запятую.
    # Пусто, когда сообщать не о чем; окончательный исход уведомления очищает оба.
    stock_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stock_reset_points: Mapped[str | None] = mapped_column(Text)
    # Снят с продажи и скрыт из списка (ADR 0050): время, когда это замечено.
    off_sale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Последнее подтверждающее чтение `edit-price` в проверке товара (`last_checked_at` не то).
    availability_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Серия итоговых ошибок записи цены подряд (ADR 0053); включение товара владельцем
    # обнуляет её (ADR 0054, п. 4а).
    write_error_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Текущий отказ записи и серия временных отказов.
    refusal_reason: Mapped[str | None] = mapped_column(Text)
    refusal_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refusal_fingerprint: Mapped[str | None] = mapped_column(Text)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"Product(id={self.id}, tenant_id={self.tenant_id}, shop_id={self.shop_id})"


class PriceChange(Base):
    __tablename__ = "price_change"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shop_id"],
            ["shop.tenant_id", "shop.id"],
            ondelete="CASCADE",
            name="fk_price_change_tenant_id_shop_id_shop",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["product.tenant_id", "product.id"],
            ondelete="CASCADE",
            name="fk_price_change_tenant_id_product_id_product",
        ),
        CheckConstraint("old_price >= 1", name="old_price_positive"),
        CheckConstraint("new_price >= 1", name="new_price_positive"),
        CheckConstraint("(result = 'no_change') = (new_price = old_price)", name="price_changed"),
        CheckConstraint("skipped_competitors >= 0", name="skipped_competitors_not_negative"),
        CheckConstraint(_in_list("result", PriceChangeResult), name="result"),
        CheckConstraint("place IS NULL OR place >= 1", name="place_positive"),
        CheckConstraint("min_price IS NULL OR min_price >= 1", name="min_price_positive"),
        UniqueConstraint("tenant_id", "id", name="uq_price_change_tenant_id_id"),
        # Ждущие уведомления строки (ADR 0049): выборка шага сводки.
        Index(
            "ix_price_change_notify_pending",
            "tenant_id",
            "id",
            postgresql_where=text("notify_pending"),
        ),
        Index("ix_price_change_tenant_id_shop_id_id", "tenant_id", "shop_id", text("id DESC")),
        Index(
            "ix_price_change_tenant_id_product_id_id", "tenant_id", "product_id", text("id DESC")
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    shop_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    product_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # когда бот выяснил окончательный итог отправленной записи (ADR 0055)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    old_price: Mapped[int] = mapped_column(Integer)
    new_price: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(64))
    target_price: Mapped[int | None] = mapped_column(Integer)
    competitor_merchant_id: Mapped[str | None] = mapped_column(Text)
    competitor_name: Mapped[str | None] = mapped_column(Text)
    competitor_price: Mapped[int | None] = mapped_column(Integer)
    capped_at_max: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    skipped_competitors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # запись выровняла разные цены городов товара (ADR 0011, Н12)
    cities_aligned: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    result: Mapped[str] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    # Место, за которое боролся бот (`Decision.place`), и минимальная цена товара на момент строки:
    # данные для уведомлений Г7 и Г6 (ADR 0049).
    place: Mapped[int | None] = mapped_column(Integer)
    min_price: Mapped[int | None] = mapped_column(Integer)
    # Итог записи ещё не разобран шагом сводки уведомлений; ставит `PriceChangeRepository.add`.
    notify_pending: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )

    def __repr__(self) -> str:
        return (
            f"PriceChange(id={self.id}, tenant_id={self.tenant_id}, product_id={self.product_id})"
        )


class PriceWrite(Base):
    """Запрет повторной записи и данные для подтверждения: одна строка на товар."""

    __tablename__ = "price_write"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["product.tenant_id", "product.id"],
            ondelete="CASCADE",
            name="fk_price_write_tenant_id_product_id_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "shop_id"],
            ["shop.tenant_id", "shop.id"],
            ondelete="CASCADE",
            name="fk_price_write_tenant_id_shop_id_shop",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "price_change_id"],
            ["price_change.tenant_id", "price_change.id"],
            name="fk_price_write_tenant_id_price_change_id_price_change",
        ),
        CheckConstraint(_in_list("status", PriceWriteStatus), name="status"),
        Index(
            "ix_price_write_tenant_id_shop_id_next_verify_at",
            "tenant_id",
            "shop_id",
            "next_verify_at",
        ),
    )

    product_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    shop_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sku: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expected_prices: Mapped[dict[str, int]] = mapped_column(JSONB)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    job_id: Mapped[str | None] = mapped_column(Text)
    next_verify_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_reported: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # ошибка записи уже учтена в серии магазина (при отправке или на сроке 300 с)
    error_counted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    price_change_id: Mapped[int] = mapped_column(BigInteger)

    def __repr__(self) -> str:
        return f"PriceWrite(product_id={self.product_id}, tenant_id={self.tenant_id})"


class OwnerEvent(Base):
    """Журнал действий владельца: входы, неверные пароли, смена режима и границ (ADR 0024).

    Секретов нет по построению: ни пароля, ни токена, ни cookie. `shop_id` без внешнего ключа:
    событие переживает удаление магазина.
    """

    __tablename__ = "owner_event"
    __table_args__ = (
        CheckConstraint(_in_list("kind", OwnerEventKind), name="kind"),
        CheckConstraint(
            "changes IS NULL OR jsonb_typeof(changes) = 'array'", name="changes_is_array"
        ),
        Index("ix_owner_event_tenant_id_created_at", "tenant_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tenant.id", ondelete="CASCADE", name="fk_owner_event_tenant_id_tenant")
    )
    # После удаления пользователя `user_id` обнуляется, автор остаётся по снимку адреса.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("app_user.id", ondelete="SET NULL", name="fk_owner_event_user_id_app_user")
    )
    user_email: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    ip: Mapped[str] = mapped_column(Text)
    shop_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    sku: Mapped[str | None] = mapped_column(Text)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    # Массив {"field", "old", "new"} со строками-кодами; у прежних видов NULL (ADR 0044).
    changes: Mapped[list[dict[str, str | None]] | None] = mapped_column(
        JSONB(none_as_null=True)  # None - SQL NULL, а не JSON null
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"OwnerEvent(id={self.id}, tenant_id={self.tenant_id}, kind={self.kind!r})"


class TelegramSettings(Base):
    """Настройки уведомлений Telegram: одна строка на арендатора (ADR 0025).

    Токен хранится только зашифрованным; в `repr` нет ничего, кроме арендатора.
    """

    __tablename__ = "telegram_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("tenant.id", ondelete="CASCADE", name="fk_telegram_settings_tenant_id_tenant"),
        primary_key=True,
    )
    token_enc: Mapped[bytes] = mapped_column(LargeBinary)
    chat_id: Mapped[str] = mapped_column(Text)
    # Версия, о которой сообщение доставлено или признано недоставляемым.
    notified_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"TelegramSettings(tenant_id={self.tenant_id})"


class NotificationSetting(Base):
    """Выбор арендатора по виду уведомления (ADR 0044): нет строки - вид включён.

    `changed_at` - момент последнего перехода значения, его пишет API; по нему отправка отсекает
    события, случившиеся не позже включения.
    """

    __tablename__ = "notification_setting"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "tenant.id", ondelete="CASCADE", name="fk_notification_setting_tenant_id_tenant"
        ),
        primary_key=True,
    )
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"NotificationSetting(tenant_id={self.tenant_id}, kind={self.kind!r})"


type NoticeKind = NotificationKind | SaleKind


class ProductNotice(Base):
    """Состояние товара для уведомления одного вида (ADR 0049): одна строка на товар и вид.

    `active` - товар сейчас в состоянии; `seen_at` - когда шаг наблюдения впервые увидел это
    пребывание; `handled` - о пребывании сообщено или оно погашено без сообщения; `sent_at` -
    когда вид последний раз попал в отправленное сообщение (защита от дрожания).
    """

    __tablename__ = "product_notice"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["product.tenant_id", "product.id"],
            ondelete="CASCADE",
            name="fk_product_notice_tenant_id_product_id_product",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    product_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled: Mapped[bool] = mapped_column(Boolean)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return (
            f"ProductNotice(tenant_id={self.tenant_id}, product_id={self.product_id}, "
            f"kind={self.kind!r})"
        )


class NotificationState(Base):
    """Время проходов цикла уведомлений арендатора (ADR 0049); нет строки - арендатор не «посеян».

    Отдельно от `telegram_settings`: `DELETE /telegram` удаляет ту строку (ADR 0045).
    """

    __tablename__ = "notification_state"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("tenant.id", ondelete="CASCADE", name="fk_notification_state_tenant_id_tenant"),
        primary_key=True,
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    digest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # День по времени Астаны, за который сводка Г12 разобрана.
    daily_on: Mapped[date | None] = mapped_column(Date)

    def __repr__(self) -> str:
        return f"NotificationState(tenant_id={self.tenant_id})"
