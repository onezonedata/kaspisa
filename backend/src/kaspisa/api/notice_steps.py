"""Шаги цикла уведомлений этапа 30 (ADR 0049).

Посев, наблюдение, состояния магазина, Г9, сводка по товарам, дневная сводка Г12.

Обработчик в Telegram не обращается: он пишет состояние в базу, а эти шаги, раз в проход цикла
API, читают его и отправляют. Арендаторов перечисляет системная область; всё остальное
читается и пишется в области одного арендатора. Транзакция на время отправки не держится:
прочитал, закрыл область, отправил, записал отметку в новой области.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from kaspisa.api.deps import ApiDeps
from kaspisa.api.notices import (
    ASTANA_TZ,
    DAILY_HOUR,
    DIGEST_EVERY,
    DIGEST_STATE_KINDS,
    JITTER,
    JOURNAL_BATCH,
    LIVE_ONLY_KINDS,
    SALE_KINDS,
    SALE_TOGGLE,
    SEND_DELAY,
    STATE_KINDS,
    UNDERCUT_REASONS,
    UNSENT_EXPIRES,
    Warmup,
    build_digest,
    daily_counts,
    daily_lines,
    journal_marks,
    mark_text,
    product_states,
    shop_episodes,
)
from kaspisa.api.telegram import (
    Delivery,
    Notifier,
    kind_allowed,
    refusal_words,
    skip_words,
    text_awaiting_code,
    text_catalog_stale,
    text_daily,
    text_digest,
    text_out_of_bounds,
    text_reauth,
    text_worker_idle,
)
from kaspisa.db import (
    LOGIN_HALT_REASON,
    BotMode,
    NoticeKind,
    NoticeProduct,
    NotificationKind,
    PriceChangeResult,
    SaleKind,
    ShopConnectionState,
    TenantId,
    TenantScope,
)

logger = logging.getLogger("kaspisa.api")

K = NotificationKind


async def _each_tenant(deps: ApiDeps, work: Callable[[TenantId], Awaitable[None]]) -> None:
    """Обход арендаторов; сбой одного пишется именем класса и не мешает остальным."""
    async with deps.database.system() as system:
        tenants = await system.all_tenants()
    for tenant_id in tenants:
        try:
            await work(tenant_id)
        except Exception as exc:
            logger.error("notice_step_failed: %s tenant=%s", type(exc).__name__, tenant_id)


# --- посев и наблюдение ---


async def _mark_seen_episodes(scope: TenantScope, now: datetime) -> None:
    """Тихий проход по состояниям магазина (П3): ключи эпизодов ставятся без сообщений."""
    for shop in await scope.shops.list():
        _, tracked = await scope.products.count_for_shop(shop.id)
        for episode in shop_episodes(shop, now, has_tracked=tracked > 0):
            if episode.kind is K.REAUTH_NEEDED:
                await scope.shops.mark_reauth_notified(shop.id, shop.connection_changed_at)
            elif episode.kind is K.WORKER_IDLE:
                await scope.shops.mark_idle_notified(shop.id, shop.worker_seen_at)
            else:
                await scope.shops.mark_catalog_notified(shop.id, now, shop.catalog_synced_at)


async def _seed_tenant(deps: ApiDeps, tenant_id: TenantId) -> None:
    now = deps.clock()
    async with deps.database.tenant(tenant_id) as scope:
        if await scope.notification_state.get() is not None:
            return
        for product in await scope.products.notice_rows():
            for kind, state in product_states(product, now).items():
                if state is True:
                    await scope.product_notices.upsert(
                        product.id, kind, active=True, seen_at=now, handled=True
                    )
            if product.decision_place is not None and product.decision_place >= 2:
                await scope.product_notices.upsert(
                    product.id, K.NOT_FIRST_PLACE, active=True, seen_at=now, handled=True
                )
        await _mark_seen_episodes(scope, now)
        # Строка состояния создаётся последней: без неё посев повторится целиком.
        if await scope.notification_state.create(now):
            await scope.commit()


async def seed_notices(deps: ApiDeps) -> None:
    """Посев (П3): у арендатора без `notification_state` всё найденное считается сообщённым."""
    await _each_tenant(deps, lambda tenant_id: _seed_tenant(deps, tenant_id))


async def _observe_tenant(deps: ApiDeps, tenant_id: TenantId) -> None:
    now = deps.clock()
    async with deps.database.tenant(tenant_id) as scope:
        state = await scope.notification_state.get()
        if state is None:
            return
        previous = state.observed_at
        products = await scope.products.notice_rows()
        active = {
            (row.product_id, row.kind): row
            for row in await scope.product_notices.list_active(STATE_KINDS)
        }
        choices = await scope.notification_settings.all()
        live_shops = {
            shop.id for shop in await scope.shops.list() if shop.bot_mode == BotMode.LIVE.value
        }
        tracked_ids: set[int] = set()
        for product in products:
            tracked_ids.add(product.id)
            live = product.shop_id in live_shops
            for kind, value in product_states(product, now).items():
                row = active.get((product.id, kind.value))
                if value is True and row is None:
                    # вход: сообщается, только если вид включён раньше прошлого прохода (П19)
                    eligible = kind_allowed(kind, choices.get(kind), previous) and (
                        live or kind not in LIVE_ONLY_KINDS
                    )
                    await scope.product_notices.upsert(
                        product.id, kind, active=True, seen_at=now, handled=not eligible
                    )
                elif value is False and row is not None:
                    await scope.product_notices.deactivate(product.id, kind)
        for product_id, kind_value in active:
            if product_id not in tracked_ids:  # товар больше не отслеживается: выход
                await scope.product_notices.deactivate(product_id, K(kind_value))
        await scope.product_notices.delete_stale(now - JITTER)
        await scope.notification_state.set_observed_at(now)
        await scope.commit()


async def observe_products(deps: ApiDeps) -> None:
    """Наблюдение за товарами (П18): пишет только переходы вход/выход."""
    await _each_tenant(deps, lambda tenant_id: _observe_tenant(deps, tenant_id))


# --- Г9: отдельное сообщение на товар ---


@dataclass(frozen=True)
class _Waiting:
    product_id: int
    seen_at: datetime
    sent_at: datetime | None


async def _bounds_tenant(deps: ApiDeps, notifier: Notifier, tenant_id: TenantId) -> None:
    """Не больше одной отправки за проход (образец В1); ждущая строка очередь не держит."""
    now = deps.clock()
    kind = K.PRICE_OUT_OF_BOUNDS
    async with deps.database.tenant(tenant_id) as scope:
        if await scope.notification_state.get() is None:
            return
        queue = [
            _Waiting(row.product_id, row.seen_at or now, row.sent_at)
            for row in await scope.product_notices.list_unhandled(kind)
        ]
    for item in queue:
        text: str | None = None
        drop = False
        async with deps.database.tenant(tenant_id) as scope:
            if now - item.seen_at > UNSENT_EXPIRES:
                drop = True
            else:
                product = await scope.products.notice_row(item.product_id)
                if product is None or product_states(product, now)[kind] is not True:
                    continue  # ждёт итога проверки; «нет» снимет наблюдение
                choice = await scope.notification_settings.get(kind)
                if not kind_allowed(kind, choice, item.seen_at) or (
                    item.sent_at is not None and item.sent_at > now - JITTER
                ):
                    drop = True
                else:
                    shop = await scope.shops.get(product.shop_id)
                    price, low, high = product.current_price, product.min_price, product.max_price
                    if price is None or low is None or high is None:
                        continue  # `product_states` «да» исключает; страховка для типов
                    text = text_out_of_bounds(
                        shop.merchant_uid if shop is not None else None,
                        product.title,
                        product.sku,
                        price,
                        low,
                        high,
                    )
        outcome: Delivery = "disabled"
        if not drop and text is not None:
            outcome = await notifier.deliver(tenant_id, kind, text, occurred_at=item.seen_at)
            if outcome == "retry":
                return  # Telegram недоступен: ничего не пишем, следующий проход повторит
        async with deps.database.tenant(tenant_id) as scope:
            await scope.product_notices.mark_handled(
                item.product_id, kind, sent_at=now if outcome == "sent" else None
            )
            await scope.commit()
        if outcome in ("sent", "final"):
            return  # одна отправка за проход


async def notify_out_of_bounds(deps: ApiDeps) -> None:
    """Г9 «Текущая цена вне границ»: отдельное сообщение на товар в любом режиме бота (П23-П25)."""
    notifier = deps.notifier
    if notifier is None:
        return
    await _each_tenant(deps, lambda tenant_id: _bounds_tenant(deps, notifier, tenant_id))


# --- Б2-Б4: состояния магазина ---


@dataclass(frozen=True)
class _Due:
    shop_id: uuid.UUID
    merchant_uid: str | None
    kind: NotificationKind
    occurred_at: datetime
    connection_state: str  # выбирает текст Б2
    connection_changed_at: datetime
    worker_seen_at: datetime
    catalog_synced_at: datetime | None
    silent: bool  # погашается без сообщения (П4, П13)


async def _due_episodes(scope: TenantScope, now: datetime) -> list[_Due]:
    """Эпизоды Б2-Б4 всех магазинов арендатора, о которых ещё не сообщено."""
    login_halt_reported = kind_allowed(
        K.BOT_HALTED, await scope.notification_settings.get(K.BOT_HALTED), None
    )
    found: list[_Due] = []
    for shop in await scope.shops.list():
        episodes = shop_episodes(shop, now, has_tracked=True)
        if any(episode.kind is K.WORKER_IDLE for episode in episodes):
            _, tracked = await scope.products.count_for_shop(shop.id)
            if tracked == 0:
                episodes = [e for e in episodes if e.kind is not K.WORKER_IDLE]
        for episode in episodes:
            reported_by_halt = (
                episode.kind is K.REAUTH_NEEDED
                and shop.halt_reason == LOGIN_HALT_REASON
                and login_halt_reported
            )
            found.append(
                _Due(
                    shop_id=shop.id,
                    merchant_uid=shop.merchant_uid,
                    kind=episode.kind,
                    occurred_at=episode.occurred_at,
                    connection_state=shop.connection_state,
                    connection_changed_at=shop.connection_changed_at,
                    worker_seen_at=shop.worker_seen_at,
                    catalog_synced_at=shop.catalog_synced_at,
                    silent=reported_by_halt,  # по возрасту эпизод не гасится (П4)
                )
            )
    return found


def _episode_text(due: _Due) -> str:
    if due.kind is K.REAUTH_NEEDED:
        if due.connection_state == ShopConnectionState.AWAITING_CODE.value:
            return text_awaiting_code(due.merchant_uid)
        return text_reauth(due.merchant_uid)
    if due.kind is K.WORKER_IDLE:
        return text_worker_idle(due.merchant_uid)
    return text_catalog_stale(due.merchant_uid)


async def _shop_tenant(deps: ApiDeps, notifier: Notifier, tenant_id: TenantId) -> None:
    now = deps.clock()
    async with deps.database.tenant(tenant_id) as scope:
        if await scope.notification_state.get() is None:
            return
        dues = await _due_episodes(scope, now)
    for due in dues:
        if not due.silent:
            outcome = await notifier.deliver(
                tenant_id, due.kind, _episode_text(due), occurred_at=due.occurred_at
            )
            if outcome == "retry":
                continue  # ключ не пишем: следующий проход повторит
        async with deps.database.tenant(tenant_id) as scope:
            if due.kind is K.REAUTH_NEEDED:
                await scope.shops.mark_reauth_notified(due.shop_id, due.connection_changed_at)
            elif due.kind is K.WORKER_IDLE:
                await scope.shops.mark_idle_notified(due.shop_id, due.worker_seen_at)
            else:
                await scope.shops.mark_catalog_notified(due.shop_id, now, due.catalog_synced_at)
            await scope.commit()


async def notify_shop_states(deps: ApiDeps) -> None:
    """Б2-Б4: один эпизод - одно сообщение; ключ эпизода пишется после окончательного исхода."""
    notifier = deps.notifier
    if notifier is None:
        return
    await _each_tenant(deps, lambda tenant_id: _shop_tenant(deps, notifier, tenant_id))


# --- сводка по товарам ---


@dataclass
class _V3:
    """Кандидат в В3: строка `unconfirmed` без открытого запрета."""

    product_id: int
    new_price: int
    allowed: bool  # выбор вида и дрожание пропускают пометку


@dataclass
class _ShopPlan:
    """Что сводка делает с одним магазином: пометки, снятие признаков, отметки строк."""

    shop_id: uuid.UUID
    merchant_uid: str | None
    marks: dict[int, dict[NoticeKind, str]] = field(default_factory=dict)
    titles: dict[int, str] = field(default_factory=dict)
    prices: dict[int, tuple[int, int]] = field(default_factory=dict)
    clear: list[tuple[int, str]] = field(default_factory=list)  # (строка журнала, итог)
    v3: dict[int, _V3] = field(default_factory=dict)  # строка журнала -> кандидат В3
    restored: list[int] = field(default_factory=list)  # В3 с уже снятым признаком
    g7: dict[int, bool] = field(default_factory=dict)  # товар -> новое состояние Г7
    silent: list[tuple[int, NoticeKind]] = field(default_factory=list)  # гасятся без текста

    def add(self, product: int, kind: NoticeKind, text: str) -> None:
        self.marks.setdefault(product, {})[kind] = text


def _state_detail(kind: NotificationKind, product: NoticeProduct) -> str | None:
    """Причина словами для В2 и В5; у остальных видов подробностей нет."""
    if kind is NotificationKind.WRITE_REFUSED:
        return refusal_words(product.refusal_reason or "")
    if kind is NotificationKind.CHECK_FAILING:
        return skip_words(product.skip_reason or "")
    return None


async def _plan_digest(scope: TenantScope, now: datetime) -> list[_ShopPlan] | None:
    """Читает всё нужное сводке одним проходом по базе; сеть и запись здесь не трогаются.

    None - сводку этому арендатору пока не шлём (нет посева или не прошло 5 минут).
    """
    state = await scope.notification_state.get()
    if state is None:
        return None
    if state.digest_at is not None and now - state.digest_at < DIGEST_EVERY:
        return None
    pending = await scope.price_changes.pending_notices(JOURNAL_BATCH)
    waiting = [
        row
        for row in await scope.product_notices.list_active(DIGEST_STATE_KINDS)
        if not row.handled
    ]
    place_active = {
        row.product_id
        for row in await scope.product_notices.list_active([NotificationKind.NOT_FIRST_PLACE])
    }
    recent = await scope.product_notices.recent_sent(now - JITTER)
    choices = await scope.notification_settings.all()
    shops = {shop.id: shop for shop in await scope.shops.list()}
    products = {product.id: product for product in await scope.products.notice_rows()}
    plans: dict[uuid.UUID, _ShopPlan] = {}

    def plan_for(shop_id: uuid.UUID) -> _ShopPlan:
        if shop_id not in plans:
            shop = shops.get(shop_id)
            plans[shop_id] = _ShopPlan(shop_id, shop.merchant_uid if shop is not None else None)
        return plans[shop_id]

    def passes(kind: NotificationKind, product: int, occurred_at: datetime) -> bool:
        """Выбор вида (граница по времени включения) и дрожание: раз в час (П6, П30)."""
        return kind_allowed(kind, choices.get(kind), occurred_at) and (
            (product, kind.value) not in recent
        )

    async def title_of(product_id: int) -> str:
        """Название товара; снятый с отслеживания в выборке `notice_rows` отсутствует."""
        if product_id not in products:
            found = await scope.products.notice_row(product_id)
            if found is None:
                return ""
            products[product_id] = found
        return products[product_id].title

    for item in pending:
        change = item.change
        plan = plan_for(change.shop_id)
        product_id = change.product_id
        if change.created_at < now - UNSENT_EXPIRES:
            plan.clear.append((change.id, change.result))
            continue
        if change.result == PriceChangeResult.APPLIED.value:
            plan.clear.append((change.id, change.result))
            plan.titles[product_id] = await title_of(product_id)
            entering = False
            if change.reason in UNDERCUT_REASONS and change.place is not None:
                # Состояние Г7 меняют только такие записи; записи без места его не трогают (П29)
                was = plan.g7.get(product_id, product_id in place_active)
                entering = change.place >= 2 and not was
                plan.g7[product_id] = change.place >= 2
            for kind in journal_marks(change):
                if kind is NotificationKind.NOT_FIRST_PLACE and not entering:
                    continue  # место 2 после места 2 или 3 - то же состояние, не вход
                if passes(kind, product_id, change.created_at):
                    plan.add(product_id, kind, mark_text(kind))
            first_old = plan.prices.get(product_id, (change.old_price, 0))[0]
            plan.prices[product_id] = (first_old, change.new_price)
        elif change.result == PriceChangeResult.UNCONFIRMED.value:
            if item.hold_open:
                continue  # запрет записи открыт: итог не окончательный
            plan.titles[product_id] = await title_of(product_id)
            allowed = passes(NotificationKind.WRITE_UNCONFIRMED, product_id, change.created_at)
            plan.v3[change.id] = _V3(product_id, change.new_price, allowed)
        else:
            plan.clear.append((change.id, change.result))
    for plan in plans.values():  # пишутся только переходы Г7
        plan.g7 = {pid: on for pid, on in plan.g7.items() if on != (pid in place_active)}
    for row in waiting:
        product = products.get(row.product_id)
        if product is None:
            continue  # товар больше не отслеживается: выход запишет наблюдение
        kind = NotificationKind(row.kind)
        seen = row.seen_at or now
        delay = SEND_DELAY.get(kind)
        if delay is not None and now - seen < delay:
            continue  # выдержка (Г10): строка ждёт
        plan = plan_for(product.shop_id)
        shop = shops.get(product.shop_id)
        live = shop is not None and shop.bot_mode == BotMode.LIVE.value
        if (
            now - seen > UNSENT_EXPIRES
            or not passes(kind, product.id, seen)
            or (kind in LIVE_ONLY_KINDS and not live)
        ):
            plan.silent.append((product.id, kind))
            continue
        plan.add(product.id, kind, mark_text(kind, _state_detail(kind, product)))
        plan.titles[product.id] = product.title
    # События снятия, возврата, нового товара (ADR 0050) и выключения после ошибок записи
    # (ADR 0053): переключатель задаёт `SALE_TOGGLE`, срок - сутки.
    for sale in await scope.product_notices.list_active(SALE_KINDS):
        if sale.handled:
            continue
        found = await scope.products.notice_row(sale.product_id)
        if found is None:
            continue  # товара нет: строку удалит каскад
        sale_kind = SaleKind(sale.kind)
        toggle = SALE_TOGGLE[sale_kind]
        sale_seen = sale.seen_at or now
        plan = plan_for(found.shop_id)
        if (
            now - sale_seen > UNSENT_EXPIRES
            or not kind_allowed(toggle, choices.get(toggle), sale_seen)
            or (found.id, sale.kind) in recent
        ):
            plan.silent.append((found.id, sale_kind))
            continue
        plan.add(found.id, sale_kind, mark_text(sale_kind))
        plan.titles[found.id] = found.title
    return list(plans.values())


async def _preclear_unconfirmed(deps: ApiDeps, tenant_id: TenantId, plans: list[_ShopPlan]) -> None:
    """Снимает признак у кандидатов В3 до отправки и только тогда ставит пометку.

    Итог строки мог смениться между чтением и этим моментом (подтверждение успело): условный
    UPDATE тогда ничего не меняет, В3 не отправляется, а строка ждёт следующей сводки (Т76).
    Отправка В3, которую уже не отозвать, требует этой проверки до отправки.
    """
    if not any(plan.v3 for plan in plans):
        return
    async with deps.database.tenant(tenant_id) as scope:
        for plan in plans:
            for change_id, candidate in plan.v3.items():
                if not await scope.price_changes.clear_notice(
                    change_id, PriceChangeResult.UNCONFIRMED.value
                ):
                    continue
                if candidate.allowed:
                    plan.add(
                        candidate.product_id,
                        NotificationKind.WRITE_UNCONFIRMED,
                        mark_text(NotificationKind.WRITE_UNCONFIRMED, str(candidate.new_price)),
                    )
                    plan.restored.append(change_id)
        await scope.commit()


async def _restore_unconfirmed(deps: ApiDeps, tenant_id: TenantId, plan: _ShopPlan) -> None:
    """Сбой Telegram: признак В3 возвращается, следующий проход повторит сводку."""
    if not plan.restored:
        return
    async with deps.database.tenant(tenant_id) as scope:
        for change_id in plan.restored:
            await scope.price_changes.restore_notice(change_id, PriceChangeResult.UNCONFIRMED.value)
        await scope.commit()


async def _record_digest(
    deps: ApiDeps, tenant_id: TenantId, plan: _ShopPlan, sent_at: datetime | None
) -> None:
    """Окончательный исход по магазину: переходы Г7, признаки журнала, отметки строк (П35)."""
    now = deps.clock()
    async with deps.database.tenant(tenant_id) as scope:
        for product_id, entered in plan.g7.items():
            if entered:
                await scope.product_notices.upsert(
                    product_id,
                    NotificationKind.NOT_FIRST_PLACE,
                    active=True,
                    seen_at=now,
                    handled=True,
                )
            else:
                await scope.product_notices.deactivate(product_id, NotificationKind.NOT_FIRST_PLACE)
        for change_id, result in plan.clear:
            await scope.price_changes.clear_notice(change_id, result)
        for product_id, kind in plan.silent:
            await scope.product_notices.mark_handled(product_id, kind)
            if isinstance(kind, SaleKind):  # событие разовое: исход окончательный
                await scope.product_notices.deactivate(product_id, kind)
        for product_id, kinds in plan.marks.items():
            for kind in kinds:
                if isinstance(kind, SaleKind):
                    await scope.product_notices.mark_handled(product_id, kind, sent_at=sent_at)
                    await scope.product_notices.deactivate(product_id, kind)
                elif kind in DIGEST_STATE_KINDS:
                    await scope.product_notices.mark_handled(product_id, kind, sent_at=sent_at)
                elif sent_at is not None:
                    await scope.product_notices.record_sent(product_id, kind, sent_at)
        await scope.commit()


async def _digest_tenant(deps: ApiDeps, notifier: Notifier, tenant_id: TenantId) -> None:
    """Сводка арендатора: сообщение на магазин, при сбое Telegram по магазину ничего не пишется."""
    now = deps.clock()
    async with deps.database.tenant(tenant_id) as scope:
        plans = await _plan_digest(scope, now)
    if plans is None:
        return
    await _preclear_unconfirmed(deps, tenant_id, plans)
    failed = False
    for plan in plans:
        sent_at: datetime | None = None
        if plan.marks:
            parts = build_digest(plan.marks, plan.titles, plan.prices)
            text = text_digest(plan.merchant_uid, parts.lines, parts.tail)
            outcome = await notifier.deliver_text(tenant_id, text)
            if outcome == "retry":
                failed = True
                await _restore_unconfirmed(deps, tenant_id, plan)
                continue
            if outcome == "sent":  # `sent_at` держит дрожание: только при настоящей отправке (П35)
                sent_at = now
        await _record_digest(deps, tenant_id, plan, sent_at)
    if not failed:
        async with deps.database.tenant(tenant_id) as scope:
            await scope.notification_state.set_digest_at(now)
            await scope.commit()


async def notify_digest(deps: ApiDeps) -> None:
    """Сводка по товарам раз в 5 минут (П32-П36): строка на товар со всеми пометками."""
    notifier = deps.notifier
    if notifier is None:
        return
    await _each_tenant(deps, lambda tenant_id: _digest_tenant(deps, notifier, tenant_id))


# --- Г12: дневная сводка ---


async def _daily_tenant(deps: ApiDeps, notifier: Notifier, tenant_id: TenantId) -> None:
    now = deps.clock()
    local = now.astimezone(ASTANA_TZ)
    if local.hour < DAILY_HOUR:
        return
    day = local.date()
    midnight = datetime(day.year, day.month, day.day, tzinfo=ASTANA_TZ)
    due = midnight + timedelta(hours=DAILY_HOUR)
    texts: list[str] = []
    async with deps.database.tenant(tenant_id) as scope:
        state = await scope.notification_state.get()
        if state is None or state.daily_on == day:
            return
        choice = await scope.notification_settings.get(NotificationKind.DAILY_SUMMARY)
        if kind_allowed(NotificationKind.DAILY_SUMMARY, choice, due):
            live = [s for s in await scope.shops.list() if s.bot_mode == BotMode.LIVE.value]
            products = await scope.products.notice_rows() if live else []
            for shop in live:
                # `applied_since` строг: полночь включается сдвигом на микросекунду
                applied = await scope.price_changes.applied_since(
                    shop.id, midnight - timedelta(microseconds=1)
                )
                counts = daily_counts(applied, [p for p in products if p.shop_id == shop.id], now)
                texts.append(text_daily(shop.merchant_uid, day, daily_lines(counts)))
    for text in texts:
        outcome = await notifier.deliver(
            tenant_id, NotificationKind.DAILY_SUMMARY, text, occurred_at=due
        )
        if outcome == "retry":
            return  # день не разобран: следующий проход повторит
    async with deps.database.tenant(tenant_id) as scope:
        await scope.notification_state.set_daily_on(day)
        await scope.commit()


async def notify_daily(deps: ApiDeps) -> None:
    """Г12: раз в сутки в 21:00 по времени Астаны, магазину в режиме «Работает» (П37-П39)."""
    notifier = deps.notifier
    if notifier is None:
        return
    await _each_tenant(deps, lambda tenant_id: _daily_tenant(deps, notifier, tenant_id))


# --- проход цикла ---

Step = Callable[[ApiDeps], Awaitable[None]]


async def _guarded(step: Step, deps: ApiDeps) -> None:
    """Шаг цикла; сбой пишется именем класса (текст исключения может содержать секреты)."""
    try:
        await step(deps)
    except Exception as exc:
        logger.error("notification_loop_failed: %s", type(exc).__name__)


async def notice_pass(deps: ApiDeps, warmup: Warmup) -> None:
    """Один проход шагов этапа 30.

    Порядок: посев, наблюдение, Г9, состояния магазина (после прогрева), сводка, Г12.
    """
    await _guarded(seed_notices, deps)
    await _guarded(observe_products, deps)
    await _guarded(notify_out_of_bounds, deps)
    if warmup.ready(deps.clock()):
        await _guarded(notify_shop_states, deps)
    await _guarded(notify_digest, deps)
    await _guarded(notify_daily, deps)
