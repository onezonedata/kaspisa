"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, listEvents } from "@/api/client";
import type { EventChange, OwnerEvent, OwnerEventKind } from "@/api/types";
import { codeText, fill, t } from "@/i18n";
import { formatDateTime } from "@/lib/format";
import { useLoad } from "@/lib/use-load";
import { ErrorMessage } from "./ErrorMessage";
import { RefreshButton } from "./RefreshButton";

const DASH = "—";

/** Текст кода по словарю; незнакомый код показывается как есть. */
function known(group: Record<string, string>, code: string): string {
  return Object.hasOwn(group, code) ? group[code] : code;
}

interface Words {
  field: (field: string) => string;
  value: (field: string, value: string | null) => string;
}

/** Изменения «поле: было → стало» через «; »; нет изменений — прочерк. */
function changesText(changes: EventChange[] | null, words: Words): string {
  if (changes === null || changes.length === 0) return DASH;
  return changes
    .map((c) =>
      fill(t.ui.eventChange, {
        field: words.field(c.field),
        old: words.value(c.field, c.old),
        new: words.value(c.field, c.new),
      }),
    )
    .join("; ");
}

/** Значение настройки магазина словами интерфейса; город и шаг — как есть. */
const shopChange: Words = {
  field: (field) => known(t.shopField, field),
  value: (field, value) => {
    if (value === null) return DASH;
    if (field === "strategy") return known(t.strategy, value);
    if (field === "min_reached") return known(t.minReached, value);
    if (field === "seller_bonus") return known(t.onOff, value);
    return value;
  },
};

/** Переключатель: название уведомления, значение — «включено» или «выключено». */
const notifyChange: Words = {
  field: (field) => known(t.notifyKind, field),
  value: (_field, value) => (value === null ? DASH : known(t.onOff, value)),
};

/** Подробности события: режимы названы по словарю, границы — как прислал сервер. */
function detail(event: OwnerEvent): string {
  if (event.kind === "bot_mode_changed") {
    return fill(t.ui.eventModeChange, {
      old: event.old_value === null ? DASH : codeText(t.botMode, event.old_value),
      new: event.new_value === null ? DASH : codeText(t.botMode, event.new_value),
    });
  }
  if (event.kind === "bounds_changed") {
    return fill(t.ui.eventBoundsChange, {
      sku: event.sku ?? DASH,
      old: event.old_value ?? DASH,
      new: event.new_value ?? DASH,
    });
  }
  if (event.kind === "shop_settings_changed") return changesText(event.changes, shopChange);
  if (event.kind === "notifications_changed") return changesText(event.changes, notifyChange);
  if (event.kind === "user_added") return event.new_value ?? DASH;
  if (event.kind === "user_removed") return event.old_value ?? DASH;
  if (event.kind === "shop_removed") return event.old_value ?? DASH;
  return DASH;
}

/** Размер страницы журнала; запрашивается на одно событие больше, чтобы узнать, есть ли ещё (ADR 0046). */
const PAGE = 50;

/** Виды событий в порядке словаря. */
const KINDS = Object.keys(t.ownerEvent) as OwnerEventKind[];

/** Журнал действий владельца: новые первыми, отбор по виду и подгрузка старых (ADR 0024, 0046). */
export function EventsPage() {
  const [kind, setKind] = useState<OwnerEventKind | "">("");
  const load = useCallback(
    () => listEvents({ kind: kind === "" ? undefined : kind, limit: PAGE + 1 }),
    [kind],
  );
  const { data: first, error, loading, loadedAt, reload } = useLoad(load);
  // Подгруженное привязано к данным первой страницы (`base`): любая замена первой страницы,
  // в том числе перечитывание при возврате на страницу, его сбрасывает (ADR 0046, П30).
  const [added, setAdded] = useState<{ base: OwnerEvent[]; rows: OwnerEvent[]; more: boolean } | null>(
    null,
  );
  const [moreBusy, setMoreBusy] = useState(false);
  const [moreError, setMoreError] = useState<ApiError | null>(null);
  // Номер сброса: ответ подгрузки от прежнего вида или до «Обновить» отбрасывается.
  const epoch = useRef(0);
  // Текущая первая страница: ответ подгрузки к другой первой странице отбрасывается.
  const firstRef = useRef(first);
  useEffect(() => {
    firstRef.current = first;
  }, [first]);

  function reset() {
    epoch.current += 1;
    setAdded(null);
    setMoreBusy(false);
    setMoreError(null);
  }

  const own = added !== null && added.base === first ? added : null;
  const events = first === null ? null : [...first.slice(0, PAGE), ...(own?.rows ?? [])];
  const hasMore = own?.more ?? (first !== null && first.length > PAGE);

  async function loadMore() {
    if (first === null || events === null || events.length === 0) return;
    const mine = epoch.current;
    const base = first;
    const prevRows = added !== null && added.base === base ? added.rows : [];
    setMoreBusy(true);
    setMoreError(null);
    try {
      const page = await listEvents({
        kind: kind === "" ? undefined : kind,
        before: events[events.length - 1].id,
        limit: PAGE + 1,
      });
      if (mine !== epoch.current || base !== firstRef.current) return;
      setAdded({ base, rows: [...prevRows, ...page.slice(0, PAGE)], more: page.length > PAGE });
    } catch (e) {
      if (mine !== epoch.current || base !== firstRef.current) return;
      setMoreError(e instanceof ApiError ? e : new ApiError(0, "unexpected_error"));
    } finally {
      if (mine === epoch.current) setMoreBusy(false);
    }
  }

  return (
    <main className="page page-fill">
      <h1>{t.ui.eventsTitle}</h1>
      <nav>
        <Link href="/shops">{t.ui.eventsToShops}</Link>
      </nav>
      <RefreshButton
        onRefresh={() => {
          reset();
          reload();
        }}
        busy={loading}
        loadedAt={loadedAt}
      />
      <label>
        {t.ui.eventsKindLabel}
        <select
          value={kind}
          onChange={(e) => {
            reset();
            setKind(e.target.value as OwnerEventKind | "");
          }}
        >
          <option value="">{t.ui.eventsKindAll}</option>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t.ownerEvent[k]}
            </option>
          ))}
        </select>
      </label>
      <ErrorMessage error={error} />
      {events === null && loading ? <p>{t.ui.loading}</p> : null}
      {events !== null && events.length === 0 ? (
        <p>{kind === "" ? t.ui.eventsEmpty : t.ui.eventsEmptyKind}</p>
      ) : null}
      {events !== null && events.length > 0 ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>{t.ui.colEventTime}</th>
                <th>{t.ui.colEventKind}</th>
                <th>{t.ui.colEventDetail}</th>
                <th>{t.ui.colEventUser}</th>
                <th>{t.ui.colEventIp}</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td>{formatDateTime(event.created_at)}</td>
                  <td>{codeText(t.ownerEvent, event.kind)}</td>
                  <td className="wrap">{detail(event)}</td>
                  <td className="wrap">{event.user_email}</td>
                  <td className="sku">{event.ip}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {events !== null && events.length > 0 ? <ErrorMessage error={moreError} /> : null}
      {events !== null && events.length > 0 && hasMore ? (
        <button type="button" className="btn" onClick={() => void loadMore()} disabled={moreBusy || loading}>
          {moreBusy ? t.ui.eventsMoreBusy : t.ui.eventsMore}
        </button>
      ) : null}
    </main>
  );
}
