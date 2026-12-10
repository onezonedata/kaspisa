"""Уведомления в Telegram: настройки арендатора и проверка (ADR 0025).

Токен бота принимается только на `PUT` и нигде не возвращается и не пишется в журнал.
Смена и удаление уже сохранённых настроек требуют повторного пароля и шлют сообщение
в прежний чат.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from kaspisa.api.deps import AdminPrincipal, ApiDeps, CurrentPrincipal, Deps, client_ip
from kaspisa.api.errors import ApiError
from kaspisa.api.guard import ensure_password_confirmed
from kaspisa.api.notice_steps import notice_pass
from kaspisa.api.notices import Warmup
from kaspisa.api.schemas import NotificationSettingsIn, NotificationSettingsOut, _In
from kaspisa.api.telegram import (
    Notifier,
    TelegramError,
    kind_allowed,
    text_disabled_list,
    text_halted,
    text_new_version,
    text_notifications_disabled,
    text_settings_changed,
    text_settings_deleted,
    text_stock_reset,
    text_test,
)
from kaspisa.db import (
    NotificationKind,
    NotificationSetting,
    OwnerEventKind,
    TelegramTarget,
    TenantId,
    TenantScope,
)
from kaspisa.security import DecryptionError, Secret

logger = logging.getLogger("kaspisa.api")

router = APIRouter(prefix="/api/notifications/telegram")

HALT_POLL_SECONDS = 30
VERSION_POLL_SECONDS = 3600
HALT_RETRY_HOURS = 24  # остановка старше не присылается
HALT_BATCH = 100


def notify_owner(deps: ApiDeps, tenant_id: TenantId, kind: NotificationKind, text: str) -> None:
    """Фоновая попытка из запроса; без `Notifier` ничего не делает.

    Вид обязателен: выбор уведомлений проверяет `Notifier.deliver` (ADR 0044).
    """
    if deps.notifier is not None:
        deps.notifier.notify(tenant_id, kind, text)


async def notify_halts(deps: ApiDeps) -> None:
    """Сообщает о новых остановках бота; отметка ставится только после окончательного исхода."""
    notifier = deps.notifier
    if notifier is None:
        return
    async with deps.database.system() as system:
        notices = await system.pending_halt_notices(HALT_BATCH)
    skipped: set[TenantId] = set()  # арендаторы со сбоем в этом проходе
    expires = deps.clock() - timedelta(hours=HALT_RETRY_HOURS)
    for notice in notices:
        tenant_id = TenantId(notice.tenant_id)
        if tenant_id in skipped:
            continue
        if notice.halted_at < expires:
            logger.warning("telegram_halt_expired tenant=%s", tenant_id)
        else:
            outcome = await notifier.deliver(
                tenant_id,
                NotificationKind.BOT_HALTED,
                text_halted(notice.merchant_uid, notice.reason),
                occurred_at=notice.halted_at,
            )
            if outcome == "retry":
                skipped.add(tenant_id)
                continue
        async with deps.database.system() as system:
            await system.mark_halt_notified(notice.shop_id, notice.halted_at)
            await system.commit()


async def notify_stock_resets(deps: ApiDeps) -> None:
    """Сообщает о товарах, выключенных из-за сброса остатка (ADR 0038).

    За проход - один товар на арендатора. Сброс снимается после окончательного исхода.
    """
    notifier = deps.notifier
    if notifier is None:
        return
    async with deps.database.system() as system:
        notices = await system.pending_stock_reset_notices()
    expires = deps.clock() - timedelta(hours=HALT_RETRY_HOURS)
    for notice in notices:
        tenant_id = TenantId(notice.tenant_id)
        if notice.tracked:  # владелец снова включил товар: сообщать не о чем
            pass
        elif notice.reset_at < expires:
            logger.warning("telegram_stock_reset_expired tenant=%s", tenant_id)
        else:
            outcome = await notifier.deliver(
                tenant_id,
                NotificationKind.STOCK_RESET,
                text_stock_reset(notice.title, notice.points),
                occurred_at=notice.reset_at,
            )
            if outcome == "retry":
                continue
        async with deps.database.system() as system:
            await system.mark_stock_reset_notified(tenant_id, notice.product_id, notice.reset_at)
            await system.commit()


async def notify_new_version(deps: ApiDeps) -> None:
    """Сообщает о новой версии каждому арендатору с настройками; повтор при сбое."""
    notifier = deps.notifier
    if notifier is None:
        return
    release = await deps.release_check.get()
    if not release.update_available or release.latest is None:
        return
    latest = release.latest
    text = text_new_version(release.current, latest, release.release_url or "")
    published_at = deps.release_check.published_at
    async with deps.database.system() as system:
        tenants = await system.pending_version_tenants(latest)
    for tenant_id in tenants:
        outcome = await notifier.deliver(
            tenant_id, NotificationKind.NEW_VERSION, text, occurred_at=published_at
        )
        if outcome == "retry":
            continue
        async with deps.database.system() as system:
            await system.mark_version_notified(tenant_id, latest)
            await system.commit()


async def _guarded(step: Callable[[ApiDeps], Awaitable[None]], deps: ApiDeps) -> None:
    """Шаг цикла; сбой пишется именем класса (текст исключения может содержать секреты)."""
    try:
        await step(deps)
    except Exception as exc:
        logger.error("notification_loop_failed: %s", type(exc).__name__)


async def notification_loop(
    deps: ApiDeps,
    stop: asyncio.Event,
    halt_every: float = HALT_POLL_SECONDS,
    version_every: float = VERSION_POLL_SECONDS,
) -> None:
    """Опрос остановок раз в `halt_every` секунд и версии раз в `version_every`."""
    next_version = 0.0
    warmup = Warmup()
    while not stop.is_set():
        await _guarded(notify_halts, deps)
        await _guarded(notify_stock_resets, deps)
        # посев, наблюдение, Г9, состояния магазина, сводка, Г12 (ADR 0049)
        await notice_pass(deps, warmup)
        if time.monotonic() >= next_version:
            await _guarded(notify_new_version, deps)
            next_version = time.monotonic() + version_every
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=halt_every)


@asynccontextmanager
async def background_notifications(deps: ApiDeps) -> AsyncIterator[None]:
    """Запускает цикл; на выходе останавливает его, затем закрывает `Notifier`."""
    stop = asyncio.Event()
    task = asyncio.create_task(notification_loop(deps, stop))
    try:
        yield
    finally:
        # Цикл отменяется сразу: прерванная отправка не ставит отметку и повторится после запуска.
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if deps.notifier is not None:
            await deps.notifier.aclose()


class TelegramSettingsIn(_In):
    # Шаблон висит на внутреннем str: иначе pydantic v2 может не проверить путь запроса.
    token: Annotated[
        Annotated[str, StringConstraints(pattern=r"^[0-9]{5,16}:[A-Za-z0-9_-]{30,64}$")] | None,
        Field(default=None, repr=False),
    ]
    chat_id: Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,20}$")]


class TelegramSettingsOut(BaseModel):
    token_set: bool  # токен сохранён; самого токена в ответах нет
    chat_id: str | None


async def _target_or_none(scope: TenantScope) -> TelegramTarget | None:
    """Настройки в текущей транзакции для сообщения в чат; нечитаемый токен - None."""
    try:
        return await scope.telegram.get_target()
    except DecryptionError:
        return None


@router.get("")
async def get_settings(principal: CurrentPrincipal, deps: Deps) -> TelegramSettingsOut:
    async with deps.database.tenant(principal.tenant_id) as scope:
        row = await scope.telegram.get()
    if row is None:
        return TelegramSettingsOut(token_set=False, chat_id=None)
    return TelegramSettingsOut(token_set=True, chat_id=row.chat_id)


@router.put("")
async def save_settings(
    body: TelegramSettingsIn, request: Request, principal: AdminPrincipal, deps: Deps
) -> TelegramSettingsOut:
    token = Secret(body.token) if body.token is not None else None
    old: TelegramTarget | None = None
    async with deps.database.tenant(principal.tenant_id) as scope:
        # Блокировка арендатора первой: запись выбора и сохранение идут по очереди (ADR 0047).
        await scope.shops.lock_owner()
        if await scope.telegram.get() is None:
            if token is None:
                raise ApiError(422, "telegram_token_required", fields=["body.token"])
        else:
            await ensure_password_confirmed(request, deps)
            old = await _target_or_none(scope)
        row = await scope.telegram.save(chat_id=body.chat_id, token=token)
        # Выключенные виды: только строки арендатора с `enabled = false` (ADR 0046).
        saved = await scope.notification_settings.all()
        disabled = [kind for kind in NotificationKind if kind in saved and not saved[kind].enabled]
        new = await _target_or_none(scope) if disabled else None
        await scope.commit()
    notifier = deps.notifier
    if notifier is not None:
        if old is not None:
            notifier.notify_target(old, text_settings_changed(), tenant_id=principal.tenant_id)
        if new is not None:
            notifier.notify_target(new, text_disabled_list(disabled), tenant_id=principal.tenant_id)
    return TelegramSettingsOut(token_set=True, chat_id=row.chat_id)


@router.delete("", status_code=204)
async def delete_settings(request: Request, principal: AdminPrincipal, deps: Deps) -> Response:
    async with deps.database.tenant(principal.tenant_id) as scope:
        if await scope.telegram.get() is None:
            return Response(status_code=204)
        await ensure_password_confirmed(request, deps)
        old = await _target_or_none(scope)
        # Выбор уведомлений не трогается: он живёт независимо от настроек Telegram (ADR 0045).
        await scope.telegram.delete()
        await scope.commit()
    if old is not None and deps.notifier is not None:
        deps.notifier.notify_target(old, text_settings_deleted(), tenant_id=principal.tenant_id)
    return Response(status_code=204)


@router.post("/test", status_code=204)
async def check_settings(principal: CurrentPrincipal, deps: Deps) -> Response:
    """Синхронная проверка сохранённых настроек: одно проверочное сообщение."""
    notifier = deps.notifier
    if notifier is None:
        raise RuntimeError("notifier is not configured")
    unreadable = False
    async with deps.database.tenant(principal.tenant_id) as scope:
        try:
            target = await scope.telegram.get_target()
        except DecryptionError:
            unreadable = True
            target = None
    if unreadable:
        raise ApiError(409, "telegram_token_unreadable")
    if target is None:
        raise ApiError(409, "telegram_not_configured")
    await _send_or_raise(notifier, target, text_test())
    return Response(status_code=204)


async def _send_or_raise(notifier: Notifier, target: TelegramTarget, text: str) -> None:
    """Синхронная отправка; сбой Telegram - ошибка API без токена."""
    failure: TelegramError | None = None
    try:
        await notifier.send(target, text)
    except TelegramError as exc:
        failure = exc
    if failure is not None:
        if failure.reason == "unauthorized":
            # Не 401: интерфейс на 401 уводит на вход.
            raise ApiError(409, "telegram_token_invalid")
        if failure.reason == "rejected":
            raise ApiError(409, "telegram_chat_invalid")
        raise ApiError(502, "telegram_unavailable")


# --- выбор уведомлений (ADR 0044) ---

settings_router = APIRouter(prefix="/api/notifications/settings")

# Выключение этих видов требует повторного пароля (А1-А5, А7).
PASSWORD_TO_DISABLE = frozenset(
    {
        NotificationKind.NEW_DEVICE,
        NotificationKind.MIN_PRICE_LOWERED,
        NotificationKind.BOT_LIVE,
        NotificationKind.USER_ADDED,
        NotificationKind.USER_REMOVED,
        NotificationKind.SHOP_ADDED_REMOVED,
    }
)


def _values(rows: Mapping[NotificationKind, NotificationSetting]) -> dict[NotificationKind, bool]:
    """Значения по всем видам; нет строки - умолчание вида (ADR 0049), без границы по времени."""
    return {kind: kind_allowed(kind, rows.get(kind), None) for kind in NotificationKind}


def _diff(
    wanted: Mapping[NotificationKind, bool], current: Mapping[NotificationKind, bool]
) -> dict[NotificationKind, bool]:
    return {kind: value for kind, value in wanted.items() if value != current[kind]}


def _changes(
    new: Mapping[NotificationKind, bool], old: Mapping[NotificationKind, bool]
) -> list[dict[str, str | None]]:
    """Изменения для журнала в порядке `NotificationKind`: `on`/`off`."""

    def word(value: bool) -> str:
        return "on" if value else "off"

    return [
        {"field": kind.value, "old": word(old[kind]), "new": word(new[kind])}
        for kind in NotificationKind
        if kind in new
    ]


@settings_router.get("")
async def get_notify_settings(principal: CurrentPrincipal, deps: Deps) -> NotificationSettingsOut:
    async with deps.database.tenant(principal.tenant_id) as scope:
        rows = await scope.notification_settings.all()
    return NotificationSettingsOut(settings=_values(rows))


@settings_router.put("")
async def put_notify_settings(
    body: NotificationSettingsIn, request: Request, principal: AdminPrincipal, deps: Deps
) -> NotificationSettingsOut:
    # Область 1: проверки и цель отправки; транзакция на время отправки не держится.
    unreadable = False
    target: TelegramTarget | None = None
    async with deps.database.tenant(principal.tenant_id) as scope:
        if await scope.telegram.get() is None:
            raise ApiError(409, "telegram_not_configured")
        current = _values(await scope.notification_settings.all())
        diff = _diff(body.settings, current)
        if not diff:
            return NotificationSettingsOut(settings=current)
        announced = [kind for kind in NotificationKind if diff.get(kind) is False]
        if PASSWORD_TO_DISABLE.intersection(announced):
            await ensure_password_confirmed(request, deps)
        if announced:
            try:
                target = await scope.telegram.get_target()
            except DecryptionError:
                unreadable = True
    if unreadable:
        raise ApiError(409, "telegram_token_unreadable")
    if announced:
        notifier = deps.notifier
        if notifier is None:
            raise RuntimeError("notifier is not configured")
        if target is None:  # настройки удалили между двумя чтениями
            raise ApiError(409, "telegram_not_configured")
        # Сообщение уходит до записи: выключить вид, не сообщив в чат, нельзя (Н1, Н13).
        await _send_or_raise(notifier, target, text_notifications_disabled(announced))
    # Область 2: под блокировкой арендатора изменения пересчитываются от фактических значений.
    async with deps.database.tenant(principal.tenant_id) as scope:
        await scope.shops.lock_owner()
        if await scope.telegram.get() is None:
            raise ApiError(409, "telegram_not_configured")
        # Сообщение ушло в `target`: цель сменилась - запись отклоняется (ADR 0047).
        if announced and await _target_or_none(scope) != target:
            raise ApiError(409, "notify_settings_conflict")
        current = _values(await scope.notification_settings.all())
        diff = _diff(body.settings, current)
        if any(value is False and kind not in announced for kind, value in diff.items()):
            raise ApiError(409, "notify_settings_conflict")
        if not diff:
            return NotificationSettingsOut(settings=current)
        now = deps.clock()
        for kind, value in diff.items():
            await scope.notification_settings.set(kind, value, now)
        await scope.owner_events.add(
            kind=OwnerEventKind.NOTIFICATIONS_CHANGED,
            user_id=principal.user_id,
            ip=client_ip(request),
            changes=_changes(diff, current),
        )
        await scope.commit()
    return NotificationSettingsOut(settings={**current, **diff})
