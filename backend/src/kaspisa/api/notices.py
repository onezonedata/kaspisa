"""Чистые правила новых уведомлений (ADR 0049): состояния товара, эпизоды магазина, прогрев.

Модуль без сети и базы: шаги цикла (`notice_steps.py`) читают данные и вызывают эти функции.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from kaspisa.api.telegram import goods, product_name
from kaspisa.db import (
    BotMode,
    NoticeKind,
    NoticeProduct,
    NotificationKind,
    PriceChange,
    SaleKind,
    Shop,
    ShopConnectionState,
    SkipReason,
)
from kaspisa.pricing import Reason
from kaspisa.worker.constants import PRODUCT_WRITE_ERROR_LIMIT

K = NotificationKind

# Пороги задаются в коде, настроек нет (решения пользователя, О5).
REAUTH_AFTER = timedelta(minutes=10)  # Б2: сессия Kaspi не работает или ждёт код из письма
IDLE_AFTER = timedelta(minutes=15)  # Б3: обработчик не отмечался
CATALOG_AFTER = timedelta(days=2)  # Б4: каталог не обновлялся
CHECK_FAILING_AFTER = timedelta(minutes=30)  # В5: серия пропусков
JITTER = timedelta(hours=1)  # вид о том же товаре не чаще раза в час (П6)
UNSENT_EXPIRES = timedelta(hours=24)  # неотправленное старше гасится без сообщения (П4)
WARMUP_SECONDS = 120  # после запуска цикла Б2-Б4 не оцениваются (П15)
SLEEP_GAP_SECONDS = 90  # разрыв между проходами больше - компьютер спал, прогрев заново

# Выдержка перед отправкой: строка ждёт, пока с её первого наблюдения не пройдёт это время (П21).
SEND_DELAY: dict[NotificationKind, timedelta] = {K.BOUNDS_MISSING: timedelta(minutes=10)}

PERMANENT_PREFIX = "permanent:"  # как в `worker.writer`: постоянный отказ записи

# Виды, состояние которых ведёт шаг наблюдения (П17).
STATE_KINDS: tuple[NotificationKind, ...] = (
    K.WRITE_REFUSED,
    K.PRODUCT_MISSING,
    K.CHECK_FAILING,
    K.OWN_OFFER_MISSING,
    K.PRICE_OUT_OF_BOUNDS,
    K.BOUNDS_MISSING,
    K.COMPETITORS_UNSEEN,
)
# Из них идут сводкой (Г9 - отдельным сообщением, в сводку не попадает, П26).
DIGEST_STATE_KINDS: tuple[NotificationKind, ...] = tuple(
    kind for kind in STATE_KINDS if kind is not K.PRICE_OUT_OF_BOUNDS
)
# Решение должно быть известно, чтобы можно было сказать «нет» о видах решения (П17).
_DECISION_KINDS = {
    K.OWN_OFFER_MISSING: "own_offer_missing",
    K.BOUNDS_MISSING: "bounds_missing",
    K.COMPETITORS_UNSEEN: "competitors_unseen",
}
# Только режим «Работает» (П19): остальные виды решения при проверке без записи не сообщаются.
LIVE_ONLY_KINDS = frozenset({K.OWN_OFFER_MISSING, K.BOUNDS_MISSING, K.COMPETITORS_UNSEEN})

# Б2: в этих состояниях бот стоит, пока продавец не войдёт. `awaiting_code` бывает и после
# автовхода обработчика, и когда продавец сам вводит код: второй случай отсекает `REAUTH_AFTER`.
# Повторная отправка кода состояние не меняет, поэтому эпизод остаётся тем же.
_LOGIN_STATES = frozenset(
    {ShopConnectionState.REAUTH_REQUIRED.value, ShopConnectionState.AWAITING_CODE.value}
)

_ARCHIVED = "archived"
_STOCK_COUNTED = "stock_counted"
_OUT_OF_BOUNDS = "out_of_bounds"
_CHECK_SKIPS = frozenset(
    {
        SkipReason.OWN_PRICE_UNKNOWN.value,
        SkipReason.ENGINE_REJECTED.value,
        SkipReason.RESPONSE_FORMAT.value,
        SkipReason.KASPI_ERROR.value,
    }
)


def product_states(product: NoticeProduct, now: datetime) -> dict[NotificationKind, bool | None]:
    """Состояния товара по семи видам: «да», «нет» или «неизвестно» (П17).

    «Нет» - только свидетельство обратного. Пропуск проверки обнуляет решение, поэтому о видах,
    источник которых - решение, он ничего не говорит; так же ведут себя правка товара и
    промежуток между наблюдением и записью решения «менять». Неотслеживаемый товар - «нет» везде.
    """
    if not product.tracked:
        return {kind: False for kind in STATE_KINDS}
    decided = product.decision_reason is not None
    base = product.refusal_reason
    if base is not None and base.startswith(PERMANENT_PREFIX):
        base = base.removeprefix(PERMANENT_PREFIX)

    def decision(yes: bool) -> bool | None:
        """Г8-Г11: «да» по решению, «нет» - решение есть и другое, иначе неизвестно."""
        if yes:
            return True
        return False if decided else None

    states: dict[NotificationKind, bool | None] = {}
    states[K.WRITE_REFUSED] = base is not None and base not in (_ARCHIVED, _STOCK_COUNTED)
    missing = product.skip_reason == SkipReason.LISTING_MISSING.value or base == _ARCHIVED
    states[K.PRODUCT_MISSING] = True if missing else (False if decided else None)
    failing = (
        product.skip_reason in _CHECK_SKIPS
        and product.skip_since is not None
        and product.skip_since <= now - CHECK_FAILING_AFTER
    )
    if failing:
        states[K.CHECK_FAILING] = True
    elif decided or product.skip_reason == SkipReason.LISTING_MISSING.value:
        states[K.CHECK_FAILING] = False
    else:
        states[K.CHECK_FAILING] = None
    for kind, reason in _DECISION_KINDS.items():
        states[kind] = decision(product.decision_reason == reason)
    outside = (
        product.decision_reason == _OUT_OF_BOUNDS
        and product.min_price is not None
        and product.max_price is not None
        and product.current_price is not None
        and (product.current_price < product.min_price or product.current_price > product.max_price)
    )
    states[K.PRICE_OUT_OF_BOUNDS] = decision(outside)
    return {kind: states[kind] for kind in STATE_KINDS}


class Warmup:
    """Прогрев цикла (П15): шаг состояний магазина не работает первые 120 с.

    Прогрев начинается заново, если между двумя проходами прошло больше 90 с по часам API:
    так выглядит пробуждение компьютера после сна, когда обработчик ещё не успел отметиться.
    """

    def __init__(self) -> None:
        self._started: datetime | None = None
        self._last: datetime | None = None

    def ready(self, now: datetime) -> bool:
        """Отмечает проход в момент `now`; True, если прогрев закончился."""
        if (
            self._started is None
            or self._last is None
            or now - self._last > timedelta(seconds=SLEEP_GAP_SECONDS)
        ):
            self._started = now
        self._last = now
        return now - self._started >= timedelta(seconds=WARMUP_SECONDS)


@dataclass(frozen=True)
class ShopEpisode:
    """Эпизод состояния магазина, о котором ещё не сообщено (Б2-Б4)."""

    kind: NotificationKind
    occurred_at: datetime  # момент, с которого эпизод считается случившимся


def shop_episodes(shop: Shop, now: datetime, *, has_tracked: bool) -> list[ShopEpisode]:
    """Эпизоды Б2-Б4 магазина, условие которых верно и ключ которых ещё не записан (П12)."""
    found: list[ShopEpisode] = []
    changed = shop.connection_changed_at
    if (
        shop.connection_state in _LOGIN_STATES
        and changed <= now - REAUTH_AFTER
        and shop.reauth_notified_at != changed
    ):
        found.append(ShopEpisode(K.REAUTH_NEEDED, changed + REAUTH_AFTER))
    seen = shop.worker_seen_at
    if (
        shop.bot_mode != BotMode.OFF.value
        and shop.halt_reason is None
        and shop.connection_state == ShopConnectionState.CONNECTED.value
        and shop.city_id is not None
        and has_tracked
        and seen <= now - IDLE_AFTER
        and shop.idle_notified_at != seen
    ):
        found.append(ShopEpisode(K.WORKER_IDLE, seen + IDLE_AFTER))
    synced = shop.catalog_synced_at
    since = synced if synced is not None else shop.created_at
    notified = shop.catalog_notified_at
    catalog_reported = notified is not None and (synced is None or notified > synced)
    if shop.catalog_retry_at is not None and since <= now - CATALOG_AFTER and not catalog_reported:
        found.append(ShopEpisode(K.CATALOG_STALE, since + CATALOG_AFTER))
    return found


# --- сводка по товарам и события записи (часть 3) ---

# Казахстан с 2024-03-01 живёт на UTC+5 без перевода часов: системная база поясов не нужна (П37).
ASTANA_TZ = timezone(timedelta(hours=5))
DAILY_HOUR = 21  # Г12: час по времени Астаны
DIGEST_EVERY = timedelta(minutes=5)  # сводка не чаще раза в 5 минут
DIGEST_MAX_PRODUCTS = 10  # товаров со своей строкой, остальные - «и ещё N»
DIGEST_LINE_MAX = 280  # длина строки товара: 10 строк, хвост и подпись короче 4096 знаков
JOURNAL_BATCH = 500  # строк журнала за проход (П27)

# Виды сводки: В2-В5, Г1-Г8, Г10, Г11. Г9 идёт отдельным сообщением, Г12 - раз в день.
DIGEST_KINDS: tuple[NotificationKind, ...] = (
    K.WRITE_REFUSED,
    K.WRITE_UNCONFIRMED,
    K.PRODUCT_MISSING,
    K.CHECK_FAILING,
    K.RECOMMENDED_NO_COMPETITORS,
    K.RECOMMENDED_ALL_AT_MIN,
    K.RECOMMENDED_BY_OPTION,
    K.CAPPED_AT_RECOMMENDED,
    K.MIN_BY_OPTION,
    K.MIN_FLOOR,
    K.NOT_FIRST_PLACE,
    K.OWN_OFFER_MISSING,
    K.BOUNDS_MISSING,
    K.COMPETITORS_UNSEEN,
)
# Виды-события загрузки каталога и обработчика (ADR 0050, 0053): переключатель - `SALE_TOGGLE`.
SALE_KINDS: tuple[SaleKind, ...] = (
    SaleKind.OFF_SALE,
    SaleKind.BACK,
    SaleKind.NEW,
    SaleKind.WRITE_ERRORS,
    SaleKind.STORE_ANOMALIES,
)
# Переключатель события: В4 для снятия, возврата и нового товара, Б1 для выключения товара
# после ошибок записи цены или изменения складов (ADR 0053, 0054, Н4).
SALE_TOGGLE: dict[SaleKind, NotificationKind] = {
    SaleKind.OFF_SALE: NotificationKind.PRODUCT_MISSING,
    SaleKind.BACK: NotificationKind.PRODUCT_MISSING,
    SaleKind.NEW: NotificationKind.PRODUCT_MISSING,
    SaleKind.WRITE_ERRORS: NotificationKind.BOT_HALTED,
    SaleKind.STORE_ANOMALIES: NotificationKind.BOT_HALTED,
}
# Порядок пометок в строке товара и в хвосте: события сразу после В4 «пропал из кабинета».
MARK_ORDER: tuple[NoticeKind, ...] = (
    *DIGEST_KINDS[:3],
    *SALE_KINDS,
    *DIGEST_KINDS[3:],
)
_ORDER = {kind: index for index, kind in enumerate(MARK_ORDER)}
# События записи, которые даёт строка журнала (П28): Г1-Г7.
JOURNAL_KINDS: tuple[NotificationKind, ...] = DIGEST_KINDS[4:11]
# Состояния, которые считает дневная сводка (Г8-Г11).
DAILY_STATE_KINDS: tuple[NotificationKind, ...] = (
    K.OWN_OFFER_MISSING,
    K.PRICE_OUT_OF_BOUNDS,
    K.BOUNDS_MISSING,
    K.COMPETITORS_UNSEEN,
)

_MARKS: dict[NoticeKind, str] = {
    K.WRITE_REFUSED: "запись цены отклонена",
    K.WRITE_UNCONFIRMED: "итог записи цены неизвестен",
    K.PRODUCT_MISSING: "товар пропал из кабинета Kaspi",
    SaleKind.OFF_SALE: "снят с продажи, отслеживание выключено",
    SaleKind.BACK: "снова в продаже — включите отслеживание",
    SaleKind.NEW: "новый товар",
    SaleKind.WRITE_ERRORS: (
        f"отслеживание выключено: Kaspi {PRODUCT_WRITE_ERROR_LIMIT} раза подряд не применил цену"
    ),
    SaleKind.STORE_ANOMALIES: (
        "отслеживание выключено: после изменения цены Kaspi изменил склады или остатки — "
        "проверьте их в кабинете"
    ),
    K.CHECK_FAILING: "проверка не проходит больше 30 минут",
    K.RECOMMENDED_NO_COMPETITORS: "рекомендованная цена — конкурентов нет",
    K.RECOMMENDED_ALL_AT_MIN: "рекомендованная цена — все конкуренты достигли минимальной",
    K.RECOMMENDED_BY_OPTION: "рекомендованная цена — по настройке «Поставить рекомендованную»",
    K.CAPPED_AT_RECOMMENDED: "цена ограничена рекомендованной",
    K.MIN_BY_OPTION: "минимальная цена — по настройке «Опустить до минимальной»",
    K.MIN_FLOOR: "минимальная цена — дальше снижать некуда",
    K.NOT_FIRST_PLACE: "бот борется не за первое место",
    K.OWN_OFFER_MISSING: "своего магазина нет в карточке",
    K.PRICE_OUT_OF_BOUNDS: "цена вне границ",
    K.BOUNDS_MISSING: "не заданы границы цены",
    K.COMPETITORS_UNSEEN: "конкуренты не прочитаны",
}

# Причины, при которых бот идёт за конкурентом: только они меняют состояние Г7 (П29).
UNDERCUT_REASONS = frozenset({Reason.UNDERCUT_FIRST.value, Reason.MATCHED_FIRST.value})


def journal_marks(row: PriceChange) -> list[NotificationKind]:
    """Пометки Г1-Г7 по строке журнала в порядке `NotificationKind` (П28).

    Причины бонусов продавца пометок не дают. `place` - место, за которое борется бот
    (`Decision.place`), а не позиция магазина в карточке. Минимальная цена - из строки журнала.
    """
    reason = row.reason
    follows = reason in UNDERCUT_REASONS
    marks: list[NotificationKind] = []
    if reason == Reason.NO_COMPETITORS_RAISED_TO_MAX.value:
        marks.append(K.RECOMMENDED_NO_COMPETITORS)
    if reason == Reason.ALL_BELOW_MIN_RECOMMENDED.value:
        marks.append(K.RECOMMENDED_ALL_AT_MIN)
    if reason == Reason.MIN_REACHED_RECOMMENDED.value:
        marks.append(K.RECOMMENDED_BY_OPTION)
    if follows and row.capped_at_max:
        marks.append(K.CAPPED_AT_RECOMMENDED)
    if reason == Reason.DROPPED_TO_MIN.value:
        marks.append(K.MIN_BY_OPTION)
    if (
        follows
        and row.target_price is not None
        and row.min_price is not None
        and row.target_price == row.min_price
    ):
        marks.append(K.MIN_FLOOR)
    if follows and row.place is not None and row.place >= 2:
        marks.append(K.NOT_FIRST_PLACE)
    return marks


def mark_text(kind: NoticeKind, detail: str | None = None) -> str:
    """Пометка в строке сводки; `detail` - причина словами (В2, В5) или цена (В3)."""
    base = _MARKS[kind]
    if detail is None:
        return base
    if kind is K.WRITE_UNCONFIRMED:
        return f"{base}: Kaspi не подтвердил цену {detail} тенге"
    return f"{base} ({detail})"


def tail_name(kind: NoticeKind) -> str:
    """Пометка без подробностей: для строки «и ещё N товаров» и дневной сводки."""
    return _MARKS[kind]


@dataclass(frozen=True)
class DigestParts:
    lines: list[str]  # строки первых десяти товаров
    tail: str | None  # строка «и ещё N товаров: …» или None


def build_digest[Kind: NoticeKind](
    marks: Mapping[int, Mapping[Kind, str]],
    titles: Mapping[int, str],
    prices: Mapping[int, tuple[int, int]],
) -> DigestParts:
    """Строки сводки (П34): первые 10 товаров по `id`, остальные - числом товаров по видам.

    Товар с двумя пометками в хвосте считается в обеих; виды с нулём в строке нет.
    """
    ordered = sorted(marks)
    lines: list[str] = []
    for pid in ordered[:DIGEST_MAX_PRODUCTS]:
        head = f"«{product_name(titles[pid])}»"
        if pid in prices:
            old, new = prices[pid]
            head += f", {old} → {new} тенге"
        body = "; ".join(text for _, text in sorted(marks[pid].items(), key=_by_kind))
        line = f"{head}: {body}"
        if len(line) > DIGEST_LINE_MAX:
            line = line[: DIGEST_LINE_MAX - 1] + "…"
        lines.append(line)
    rest = ordered[DIGEST_MAX_PRODUCTS:]
    if not rest:
        return DigestParts(lines, None)
    counts: dict[NoticeKind, int] = {}
    for pid in rest:
        for kind in marks[pid]:
            counts[kind] = counts.get(kind, 0) + 1
    entries = [f"{tail_name(kind)} — {counts[kind]}" for kind in MARK_ORDER if kind in counts]
    return DigestParts(lines, f"и ещё {goods(len(rest))}: {'; '.join(entries)}")


def _by_kind(item: tuple[NoticeKind, str]) -> int:
    return _ORDER[item[0]]


@dataclass(frozen=True)
class DailyCounts:
    """Состав дневной сводки Г12 (П39)."""

    changed: int  # применённых записей
    products: int  # разных товаров с применённой записью
    events: dict[NotificationKind, int]  # Г1-Г7: товаров за день
    states: dict[NotificationKind, int]  # Г8-Г11: товаров в состоянии сейчас


def daily_counts(
    applied: Sequence[PriceChange], products: Sequence[NoticeProduct], now: datetime
) -> DailyCounts:
    """Числа Г12: записи со всеми причинами (бонусы входят), состояния - по `product_states`."""
    per_kind: dict[NotificationKind, set[int]] = {}
    for row in applied:
        for kind in journal_marks(row):  # Г7 здесь без правила входа: по условию строки (П39)
            per_kind.setdefault(kind, set()).add(row.product_id)
    states: dict[NotificationKind, int] = {}
    for product in products:
        for kind, value in product_states(product, now).items():
            if value is True and kind in DAILY_STATE_KINDS:
                states[kind] = states.get(kind, 0) + 1
    return DailyCounts(
        changed=len(applied),
        products=len({row.product_id for row in applied}),
        events={kind: len(ids) for kind, ids in per_kind.items()},
        states=states,
    )


def daily_lines(counts: DailyCounts) -> list[str]:
    """Строки состава Г12: «Изменено цен» есть всегда, строки с нулём опущены."""
    lines = [f"Изменено цен: {counts.changed} (товаров: {counts.products})."]
    for kind in JOURNAL_KINDS:
        if counts.events.get(kind):
            text = tail_name(kind)
            lines.append(f"{text[0].upper()}{text[1:]}: {goods(counts.events[kind])}")
    current = [
        f"{tail_name(kind)} — {counts.states[kind]}"
        for kind in DAILY_STATE_KINDS
        if counts.states.get(kind)
    ]
    if current:
        lines.append(f"Сейчас: {'; '.join(current)}")
    return lines
