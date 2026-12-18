"use client";

import { useId, useState } from "react";

import { getNotifySettings, saveNotifySettings, type ApiError } from "@/api/client";
import type { NotificationKind } from "@/api/types";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { BusyButton } from "./BusyButton";
import { ErrorMessage } from "./ErrorMessage";
import { PasswordConfirm } from "./PasswordConfirm";
import { useIsAdmin } from "./shell-shop";

type GroupId = keyof typeof t.notifyGroup;

/** Группы и порядок показа (ADR 0044). Вид из ответа сервера, которого здесь нет, не показывается. */
const GROUPS: { id: GroupId; kinds: NotificationKind[]; telegramRow?: boolean }[] = [
  {
    id: "account",
    kinds: ["new_device", "min_price_lowered", "bot_live", "user_added", "user_removed", "shop_added_removed"],
    telegramRow: true,
  },
  { id: "service", kinds: ["bot_halted", "reauth_needed", "worker_idle", "catalog_stale", "new_version"] },
  {
    id: "kaspi",
    kinds: ["stock_reset", "write_refused", "write_unconfirmed", "product_missing", "check_failing"],
  },
  {
    id: "price",
    kinds: [
      "recommended_no_competitors",
      "recommended_all_at_min",
      "recommended_by_option",
      "capped_at_recommended",
      "min_by_option",
      "min_floor",
      "not_first_place",
      "own_offer_missing",
      "price_out_of_bounds",
      "bounds_missing",
      "competitors_unseen",
      "daily_summary",
    ],
  },
];

type Values = Partial<Record<NotificationKind, boolean>>;

/** Карточка «О чём сообщать»: выбор уведомлений Telegram (ADR 0044). */
export function NotifyChoiceCard({ configured }: { configured: boolean }) {
  const { data, error: loadError, loading, reload, setData } = useLoad(getNotifySettings);
  const isAdmin = useIsAdmin();
  // Правки поверх загруженного выбора: совпавшее с загруженным не считается изменением.
  const [edits, setEdits] = useState<Values>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [ask, setAsk] = useState<Values | null>(null);
  const titleId = useId();

  const loaded = (kind: NotificationKind) => data?.settings[kind] ?? true;
  const value = (kind: NotificationKind) => edits[kind] ?? loaded(kind);
  const diff: Values = {};
  for (const { kinds } of GROUPS) {
    for (const kind of kinds) if (value(kind) !== loaded(kind)) diff[kind] = value(kind);
  }
  const dirty = Object.keys(diff).length > 0;
  const editable = configured && isAdmin && !busy && ask === null;

  function setGroup(kinds: NotificationKind[], enabled: boolean) {
    setEdits((prev) => ({ ...prev, ...Object.fromEntries(kinds.map((k) => [k, enabled])) }));
  }

  /** Сохраняет изменённые виды; `password_required` — просьба ввести пароль, не ошибка. */
  async function run(body: Values) {
    setBusy(true);
    setError(null);
    setAsk(null);
    try {
      setData(await saveNotifySettings({ settings: body as Record<string, boolean> }));
      setEdits({});
    } catch (e) {
      const apiError = e as ApiError;
      if (apiError.code === "password_required") {
        setAsk(body);
      } else {
        setError(apiError);
        if (apiError.code === "notify_settings_conflict") {
          setEdits({});
          reload();
        }
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t.ui.notifyTitle}</h2>
      <p>{t.ui.notifyHint}</p>
      {!configured ? <p>{t.ui.notifyConfigureFirst}</p> : null}
      {configured && !isAdmin ? <p>{t.ui.tgAdminOnly}</p> : null}
      <ErrorMessage error={loadError} />
      {data === null && loading ? <p>{t.ui.loading}</p> : null}
      {data !== null
        ? GROUPS.map((group) => (
            <GroupBlock
              key={group.id}
              group={group}
              value={value}
              disabled={!editable}
              showButtons={isAdmin}
              onToggle={(kind, enabled) => setEdits((prev) => ({ ...prev, [kind]: enabled }))}
              onAll={(enabled) => setGroup(group.kinds, enabled)}
            />
          ))
        : null}
      {data !== null && isAdmin ? (
        <div className="actions">
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={busy}
            busyText={t.ui.saving}
            disabled={!configured || !dirty || busy || ask !== null}
            onClick={() => void run(diff)}
          >
            {t.ui.save}
          </BusyButton>
        </div>
      ) : null}
      <ErrorMessage error={error} />
      {ask !== null ? (
        <PasswordConfirm onConfirmed={() => void run(ask)} onCancel={() => setAsk(null)} />
      ) : null}
    </section>
  );
}

function GroupBlock({
  group,
  value,
  disabled,
  showButtons,
  onToggle,
  onAll,
}: {
  group: (typeof GROUPS)[number];
  value: (kind: NotificationKind) => boolean;
  disabled: boolean;
  showButtons: boolean;
  onToggle: (kind: NotificationKind, enabled: boolean) => void;
  onAll: (enabled: boolean) => void;
}) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id}>
      <h3 id={id}>{t.notifyGroup[group.id]}</h3>
      {group.telegramRow ? <small>{t.ui.notifyPasswordHint}</small> : null}
      {showButtons ? (
        <div className="actions">
          <button type="button" className="btn" disabled={disabled} onClick={() => onAll(true)}>
            {t.ui.notifyAllOn}
          </button>
          <button type="button" className="btn" disabled={disabled} onClick={() => onAll(false)}>
            {t.ui.notifyAllOff}
          </button>
        </div>
      ) : null}
      <ul className="notify-list">
        {group.kinds.map((kind) => (
          <li key={kind}>
            <label className="check">
              <input
                type="checkbox"
                role="switch"
                checked={value(kind)}
                disabled={disabled}
                aria-describedby={`${id}-${kind}`}
                onChange={(e) => onToggle(kind, e.target.checked)}
              />
              <span>{t.notifyKind[kind]}</span>
            </label>
            <small id={`${id}-${kind}`}>{t.notifyHint[kind]}</small>
          </li>
        ))}
        {group.telegramRow ? (
          <li>
            <p className="notify-title">
              <span>{t.ui.notifyTelegramTitle}</span> <em>{t.ui.notifyAlways}</em>
            </p>
            <small>{t.ui.notifyTelegramHint}</small>
          </li>
        ) : null}
      </ul>
    </div>
  );
}
