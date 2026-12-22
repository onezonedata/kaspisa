"""Отправка уведомлений в Telegram (ADR 0025): клиент, `Notifier`, тексты, защита токена.

Токен бота стоит в пути запроса, поэтому он нигде не пишется: исключения несут только код,
ответ Telegram не читается, адрес в журнале `httpx` заменяется фильтром.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime
from typing import Literal

import httpx

from kaspisa.db import (
    NOTIFICATIONS_OFF_BY_DEFAULT,
    Database,
    NotificationKind,
    NotificationSetting,
    TelegramTarget,
    TenantId,
)
from kaspisa.security import DecryptionError

logger = logging.getLogger("kaspisa.api")

# Адрес запроса попадает в журналы http-библиотек: уровни не ниже WARNING (как у клиента Kaspi).
for _name in ("httpx", "httpcore", "hpack"):
    logging.getLogger(_name).setLevel(logging.WARNING)

TELEGRAM_API = "https://api.telegram.org"
HTTP_TIMEOUT = httpx.Timeout(10, connect=5)
MAX_PENDING = 100  # предел фоновых задач из запросов на процесс
DRAIN_SECONDS = 5  # ожидание задач при остановке

Reason = Literal["unauthorized", "rejected", "unavailable", "timeout"]
Delivery = Literal["sent", "no_settings", "disabled", "final", "retry"]

_TOKEN_IN_URL = re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+")


class TokenRedactingFilter(logging.Filter):
    """Заменяет `/bot<токен>` на `/bot***` в записях журнала `httpx`."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _TOKEN_IN_URL.sub("/bot***", message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


def _install_filter() -> None:
    httpx_logger = logging.getLogger("httpx")
    if not any(isinstance(f, TokenRedactingFilter) for f in httpx_logger.filters):
        httpx_logger.addFilter(TokenRedactingFilter())


_install_filter()


class TelegramError(Exception):
    """Сбой отправки; текст - только код. Цепочки исключений нет (в них URL с токеном)."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


async def send_message(client: httpx.AsyncClient, target: TelegramTarget, text: str) -> None:
    """Одна отправка. Исключение поднимается вне блока `except`: без `__cause__`."""
    reason: Reason
    url = f"{TELEGRAM_API}/bot{target.token.reveal()}/sendMessage"
    payload = {
        "chat_id": target.chat_id,
        "text": text,
        "link_preview_options": {"is_disabled": True},
    }
    try:
        response = await client.post(url, json=payload)
    except httpx.TimeoutException:
        reason = "timeout"
    except (httpx.HTTPError, OSError):
        reason = "unavailable"
    else:
        status = response.status_code
        if status == 200:
            return
        if status == 401:
            reason = "unauthorized"
        elif status in (400, 403, 404):
            reason = "rejected"
        else:
            reason = "unavailable"
    raise TelegramError(reason)


def kind_allowed(
    kind: NotificationKind, row: NotificationSetting | None, occurred_at: datetime | None
) -> bool:
    """Выбор вида: идёт ли уведомление (ADR 0044, уточнение ADR 0049).

    Строки нет - вид включён, если он не выключен по умолчанию. `enabled = false` - нет.
    Событие не позже `changed_at` (случилось до включения) - нет. Без времени границы нет.
    """
    if row is None:
        return kind not in NOTIFICATIONS_OFF_BY_DEFAULT
    if not row.enabled:
        return False
    return occurred_at is None or occurred_at > row.changed_at


class Notifier:
    """Отправка уведомлений арендатору; владеет одним клиентом `httpx` и фоновыми задачами."""

    def __init__(
        self,
        database: Database,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout = HTTP_TIMEOUT,
    ) -> None:
        self._database = database
        self._client = httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, transport=transport
        )
        self._tasks: set[asyncio.Task[None]] = set()

    async def send(self, target: TelegramTarget, text: str) -> None:
        """Одна отправка; поднимает `TelegramError`."""
        await send_message(self._client, target, text)

    async def deliver(
        self,
        tenant_id: TenantId,
        kind: NotificationKind,
        text: str,
        *,
        occurred_at: datetime | None = None,
    ) -> Delivery:
        """Читает настройки арендатора и выбор вида и отправляет; исключений не поднимает.

        Единственное место отправки, где читается выбор уведомлений (ADR 0044); проверку делает
        `kind_allowed` (ADR 0049). `"disabled"`: вид выключен (или выключен по умолчанию и строки
        нет) либо событие случилось не позже включения (`occurred_at` не позже `changed_at`
        строки); запроса в Telegram нет. Событие без времени (`None`) происходит в момент вызова
        и границей не отсекается.
        """
        try:
            async with self._database.tenant(tenant_id) as scope:
                target = await scope.telegram.get_target()
                choice = await scope.notification_settings.get(kind)
        except DecryptionError:
            logger.warning("telegram_token_unreadable tenant=%s", tenant_id)
            return "final"
        except Exception as exc:
            logger.warning("telegram_send_failed: %s tenant=%s", type(exc).__name__, tenant_id)
            return "retry"
        if target is None:
            return "no_settings"
        if not kind_allowed(kind, choice, occurred_at):
            return "disabled"
        return await self._send_to(tenant_id, target, text)

    async def deliver_text(self, tenant_id: TenantId, text: str) -> Delivery:
        """Отправка текста без вида: выбор уже учтён по пометкам (сводка, ADR 0049).

        Исходы те же, что у `deliver`, кроме `"disabled"`; исключений не поднимает.
        """
        try:
            async with self._database.tenant(tenant_id) as scope:
                target = await scope.telegram.get_target()
        except DecryptionError:
            logger.warning("telegram_token_unreadable tenant=%s", tenant_id)
            return "final"
        except Exception as exc:
            logger.warning("telegram_send_failed: %s tenant=%s", type(exc).__name__, tenant_id)
            return "retry"
        if target is None:
            return "no_settings"
        return await self._send_to(tenant_id, target, text)

    async def _send_to(self, tenant_id: TenantId, target: TelegramTarget, text: str) -> Delivery:
        error: TelegramError | None = None
        try:
            await self.send(target, text)
        except TelegramError as exc:
            error = exc
        except Exception as exc:
            logger.warning("telegram_send_failed: %s tenant=%s", type(exc).__name__, tenant_id)
            return "retry"
        if error is None:
            return "sent"
        logger.warning("telegram_send_failed: %s tenant=%s", error.reason, tenant_id)
        return "final" if error.reason in ("unauthorized", "rejected") else "retry"

    def _spawn(self, work: Callable[[], Awaitable[object]], *, tenant: str) -> None:
        """`tenant` - готовый суффикс журнала (` tenant=<id>` или пусто)."""
        if len(self._tasks) >= MAX_PENDING:
            logger.warning("telegram_queue_full%s", tenant)
            return

        async def run() -> None:
            try:
                await work()
            except Exception as exc:
                logger.warning("telegram_send_failed: %s%s", type(exc).__name__, tenant)

        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def notify(self, tenant_id: TenantId, kind: NotificationKind, text: str) -> None:
        """Фоновая попытка: возвращается сразу, исход пишется только в журнал."""
        self._spawn(lambda: self.deliver(tenant_id, kind, text), tenant=f" tenant={tenant_id}")

    def notify_target(
        self, target: TelegramTarget, text: str, *, tenant_id: TenantId | None = None
    ) -> None:
        """Фоновая отправка на заданные настройки (прежний чат при смене настроек).

        `tenant_id` нужен только для журнала.
        """
        suffix = f" tenant={tenant_id}" if tenant_id is not None else ""

        async def work() -> None:
            error: TelegramError | None = None
            try:
                await self.send(target, text)
            except TelegramError as exc:
                error = exc
            if error is not None:
                logger.warning("telegram_send_failed: %s%s", error.reason, suffix)

        self._spawn(work, tenant=suffix)

    async def drain(self, timeout: float | None = None) -> None:  # noqa: ASYNC109
        """Ждёт фоновые задачи (по умолчанию `DRAIN_SECONDS`); оставшиеся отменяет."""
        tasks = list(self._tasks)
        if not tasks:
            return
        limit = DRAIN_SECONDS if timeout is None else timeout
        _, pending = await asyncio.wait(tasks, timeout=limit)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def aclose(self) -> None:
        await self.drain()
        await self._client.aclose()


# --- тексты: простой текст, секретов нет по построению ---

_NOT_YOU_SESSIONS = "Если это были не вы, нажмите «Выйти на всех устройствах»"
_HALT_REASONS = {
    "login_errors": "ошибки входа в Kaspi",
    "write_errors": "ошибки записи цены",
    "store_anomalies": "расхождения в данных магазина",
}


def _shop(merchant_uid: str | None) -> str:
    return merchant_uid or "без номера"


def text_test() -> str:
    return "kaspisa: проверка уведомлений. Настройка работает."


def text_new_device(ip: str, browser: str) -> str:
    return (
        f"kaspisa: вход в учётную запись с нового устройства, адрес {ip}, браузер {browser}. "
        f"{_NOT_YOU_SESSIONS} и смените пароль."
    )


def text_min_lowered(merchant_uid: str | None, sku: str, old: int | None, new: int) -> str:
    head = f"kaspisa: магазин {_shop(merchant_uid)}, товар {sku}: "
    if old is None:
        change = f"минимальная цена задана: {new} тенге."
    else:
        change = f"минимальная цена снижена с {old} до {new} тенге."
    return f"{head}{change} {_NOT_YOU_SESSIONS} и проверьте границы цены."


def text_live(merchant_uid: str | None) -> str:
    return (
        f"kaspisa: магазин {_shop(merchant_uid)} переведён в режим «работает»: "
        "бот будет отправлять цены в Kaspi. "
        "Если это были не вы, смените режим и нажмите «Выйти на всех устройствах»."
    )


def text_halted(merchant_uid: str | None, reason: str) -> str:
    cause = _HALT_REASONS.get(reason, f"причина {reason}")
    return (
        f"kaspisa: бот магазина {_shop(merchant_uid)} остановлен: {cause}. "
        "Цены не меняются, пока вы не снимете остановку на странице магазина."
    )


def _clean(value: str) -> str:
    """Заменяет каждую последовательность пробельных и непечатаемых символов одним пробелом."""
    parts: list[str] = []
    gap = False
    for ch in value:
        if ch.isspace() or not ch.isprintable():
            gap = True
            continue
        if gap and parts:
            parts.append(" ")
        gap = False
        parts.append(ch)
    return "".join(parts)


def _cut(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def text_stock_reset(title: str, points: tuple[str, ...]) -> str:
    """Сообщение о товаре, выключенном из-за сброса остатка (ADR 0038); только название и точки."""
    name = _cut(_clean(title), 100)
    stores = _cut(_clean(", ".join(points)), 60)
    return (
        f"kaspisa: бот выключил отслеживание товара «{name}» (склады: {stores}): "
        "после изменения цены Kaspi сделал остаток товара «не указан». "
        "Укажите остаток в кабинете Kaspi и снова включите отслеживание товара в kaspisa."
    )


def text_reauth(merchant_uid: str | None) -> str:
    """Б2: сессия Kaspi не работает дольше 10 минут."""
    return (
        f"kaspisa: магазин {_shop(merchant_uid)}: нужен повторный вход в Kaspi. "
        "Бот не проверяет товары, пока вы не войдёте заново на странице «Настройки магазина»."
    )


def text_awaiting_code(merchant_uid: str | None) -> str:
    """Б2: магазин дольше 10 минут ждёт код из письма Kaspi."""
    return (
        f"kaspisa: магазин {_shop(merchant_uid)}: Kaspi прислал код на почту кабинета и ждёт его. "
        "Бот не проверяет товары, пока вы не введёте код на странице «Настройки магазина». "
        "Если код устарел, нажмите там «Отправить код ещё раз»."
    )


def text_worker_idle(merchant_uid: str | None) -> str:
    """Б3: обработчик не отмечался дольше 15 минут."""
    return (
        f"kaspisa: магазин {_shop(merchant_uid)}: обработчик не работает больше 15 минут, "
        "товары не проверяются. Проверьте, что сервис запущен (docker compose ps)."
    )


def text_catalog_stale(merchant_uid: str | None) -> str:
    """Б4: каталог не обновлялся больше 2 суток, последняя загрузка не удалась."""
    return (
        f"kaspisa: магазин {_shop(merchant_uid)}: каталог не обновлялся больше 2 суток, "
        "последняя загрузка не удалась. Обновите каталог на странице «Товары»."
    )


def text_out_of_bounds(
    merchant_uid: str | None,
    title: str,
    sku: str,
    current_price: int,
    min_price: int,
    max_price: int,
) -> str:
    """Г9: текущая цена вне границ; верхняя граница называется рекомендованной ценой."""
    name = _cut(_clean(title), 60)
    article = _cut(_clean(sku), 40)
    if current_price < min_price:
        violation = f"текущая цена {current_price} тенге ниже минимальной {min_price} тенге"
    else:
        violation = f"текущая цена {current_price} тенге выше рекомендованной {max_price} тенге"
    return (
        f"kaspisa: магазин {_shop(merchant_uid)}, товар «{name}» (артикул {article}): "
        f"{violation}. Бот такую цену не меняет. Исправьте цену в кабинете Kaspi "
        "или измените границы цены товара в kaspisa."
    )


# Причины словами: те же формулировки, что у этих кодов в `frontend/src/i18n/ru.ts`.
_REFUSAL_WORDS = {
    "stock_counted": "товар с остатками, цену менять нельзя",
    "unverified_store_state": "состояние складов не удалось проверить",
    "price_mismatch": "цена в Kaspi не совпала с ожидаемой",
    "preorder": "товар на предзаказе",
    "archived": "товар в архиве",
    "no_stores": "нет складов",
    "stores_changed": "склады изменились",
    "stale_listing": "карточка в Kaspi устарела",
    "model_missing": "модель товара не найдена",
    "snapshot_mismatch": "состояние товара изменилось",
    "invalid_prices": "некорректные цены",
}
_SKIP_WORDS = {
    "listing_missing": "товара нет в списке товаров кабинета Kaspi",
    "own_price_unknown": (
        "цены товара в городах кабинета разные, а города сверки среди них нет — "
        "своя цена неизвестна"
    ),
    "engine_rejected": "бот не смог рассчитать цену по данным товара",
    "response_format": "Kaspi ответил в неожиданном формате",
    "kaspi_error": "ошибка запроса к Kaspi",
}
_PERMANENT = "permanent:"


def refusal_words(code: str) -> str:
    """Причина отказа записи словами; приставка «постоянного» отказа отбрасывается."""
    base = code.removeprefix(_PERMANENT)
    return _REFUSAL_WORDS.get(base, _cut(_clean(base), 60))


def skip_words(code: str) -> str:
    """Причина пропуска проверки словами; неизвестный код выводится как есть."""
    return _SKIP_WORDS.get(code, _cut(_clean(code), 60))


def goods(count: int) -> str:
    """Число с формой слова «товар»: 1 товар, 2-4 товара, 5+ и 11-14 товаров."""
    last, tens = count % 10, count % 100
    if 11 <= tens <= 14:
        word = "товаров"
    elif last == 1:
        word = "товар"
    elif 2 <= last <= 4:
        word = "товара"
    else:
        word = "товаров"
    return f"{count} {word}"


def product_name(title: str) -> str:
    """Название товара для сообщений: без управляющих символов, не длиннее 60 знаков."""
    return _cut(_clean(title), 60)


def text_digest(merchant_uid: str | None, lines: Sequence[str], tail: str | None) -> str:
    """Сводка по товарам одного магазина: строка на товар и, если есть, строка «и ещё N»."""
    parts = [f"kaspisa: магазин {_shop(merchant_uid)}, события по товарам:", *lines]
    if tail is not None:
        parts.append(tail)
    parts.append("Выключить отдельные сообщения можно на странице «Уведомления».")
    return "\n".join(parts)


def text_daily(merchant_uid: str | None, day: date, lines: Sequence[str]) -> str:
    """Дневная сводка Г12: заголовок с датой по времени Астаны и строки состава."""
    head = f"kaspisa: магазин {_shop(merchant_uid)}, сводка за {day:%d.%m}."
    return "\n".join([head, *lines])


def text_new_version(current: str, latest: str, url: str) -> str:
    return f"kaspisa: доступна новая версия {latest}, у вас {current}. {url}"


def text_settings_changed() -> str:
    return (
        "kaspisa: настройки уведомлений изменены, сообщения теперь могут идти в другой чат. "
        f"{_NOT_YOU_SESSIONS} и смените пароль."
    )


def text_user_added(email: str) -> str:
    return (
        f"kaspisa: в учётную запись добавлен пользователь {_cut(_clean(email), 100)}. "
        f"{_NOT_YOU_SESSIONS} и смените пароль."
    )


def text_user_removed(email: str) -> str:
    return (
        f"kaspisa: из учётной записи удалён пользователь {_cut(_clean(email), 100)}. "
        f"{_NOT_YOU_SESSIONS} и смените пароль."
    )


_KIND_TITLES: dict[NotificationKind, str] = {
    NotificationKind.NEW_DEVICE: "Вход с нового устройства",
    NotificationKind.MIN_PRICE_LOWERED: "Минимальная цена снижена больше чем на 20%",
    NotificationKind.BOT_LIVE: "Бот переведён в режим «Работает»",
    NotificationKind.USER_ADDED: "Добавлен пользователь",
    NotificationKind.USER_REMOVED: "Удалён пользователь",
    NotificationKind.SHOP_ADDED_REMOVED: "Добавлен или удалён магазин",
    NotificationKind.BOT_HALTED: "Бот остановлен",
    NotificationKind.NEW_VERSION: "Вышла новая версия",
    NotificationKind.STOCK_RESET: "Товар выключен: Kaspi сбросил остаток",
    NotificationKind.REAUTH_NEEDED: "Нужен повторный вход в Kaspi",
    NotificationKind.WORKER_IDLE: "Обработчик не работает",
    NotificationKind.CATALOG_STALE: "Каталог не обновился",
    NotificationKind.WRITE_REFUSED: "Запись цены отклонена",
    NotificationKind.WRITE_UNCONFIRMED: "Итог записи цены неизвестен",
    NotificationKind.PRODUCT_MISSING: "Товар пропал из кабинета",
    NotificationKind.CHECK_FAILING: "Проверка товара не проходит",
    NotificationKind.RECOMMENDED_NO_COMPETITORS: "Рекомендованная цена: конкурентов нет",
    NotificationKind.RECOMMENDED_ALL_AT_MIN: (
        "Рекомендованная цена: все конкуренты достигли минимальной"
    ),
    NotificationKind.RECOMMENDED_BY_OPTION: (
        "Рекомендованная цена: по настройке «Поставить рекомендованную»"
    ),
    NotificationKind.CAPPED_AT_RECOMMENDED: "Цена ограничена рекомендованной",
    NotificationKind.MIN_BY_OPTION: "Минимальная цена: по настройке «Опустить до минимальной»",
    NotificationKind.MIN_FLOOR: "Минимальная цена: дальше снижать некуда",
    NotificationKind.NOT_FIRST_PLACE: "Бот борется не за первое место",
    NotificationKind.OWN_OFFER_MISSING: "Своего магазина нет в карточке",
    NotificationKind.PRICE_OUT_OF_BOUNDS: "Текущая цена вне границ",
    NotificationKind.BOUNDS_MISSING: "У отслеживаемого товара не заданы границы",
    NotificationKind.COMPETITORS_UNSEEN: "Конкуренты не прочитаны",
    NotificationKind.DAILY_SUMMARY: "Сводка за день",
}


def text_notifications_disabled(kinds: Sequence[NotificationKind]) -> str:
    """Сообщение о выключенных уведомлениях: названия видов, секретов нет по построению."""
    names = ", ".join(f"«{_KIND_TITLES[kind]}»" for kind in kinds)
    return f"kaspisa: выключены уведомления: {names}. {_NOT_YOU_SESSIONS} и смените пароль."


def text_disabled_list(kinds: Sequence[NotificationKind]) -> str:
    """Список выключенных уведомлений для нового чата (ADR 0046): названия видов, секретов нет."""
    names = ", ".join(f"«{_KIND_TITLES[kind]}»" for kind in kinds)
    return (
        f"kaspisa: настройки Telegram сохранены. Сейчас выключены уведомления: {names}. "
        f"Включить их можно на странице «Уведомления». {_NOT_YOU_SESSIONS} и смените пароль."
    )


def text_shop_added() -> str:
    return f"kaspisa: в учётную запись добавлен магазин. {_NOT_YOU_SESSIONS} и смените пароль."


def text_shop_removed(merchant_uid: str | None) -> str:
    return (
        f"kaspisa: магазин {_shop(merchant_uid)} удалён из учётной записи. "
        f"{_NOT_YOU_SESSIONS} и смените пароль."
    )


def text_settings_deleted() -> str:
    return f"kaspisa: уведомления в Telegram отключены. {_NOT_YOU_SESSIONS} и смените пароль."
