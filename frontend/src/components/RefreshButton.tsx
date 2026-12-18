"use client";

import { t } from "@/i18n";
import { UpdatedAgo } from "./UpdatedAgo";

/**
 * «Обновить» и рядом «обновлено N с назад». Во время загрузки кнопка не получает `disabled`
 * (фокус не слетает), а лишь `aria-disabled` и игнорирует щелчок. Обе подписи лежат в одной ячейке
 * сетки, неактивная скрыта: ширина кнопки не меняется.
 */
export function RefreshButton({
  onRefresh,
  busy,
  loadedAt,
}: {
  onRefresh: () => void;
  busy: boolean;
  loadedAt: number | null;
}) {
  return (
    <span className="refresh">
      <button
        type="button"
        className="btn refresh-btn"
        aria-disabled={busy ? "true" : undefined}
        onClick={() => {
          if (!busy) onRefresh();
        }}
      >
        <span className={busy ? "refresh-off" : undefined} aria-hidden={busy ? "true" : undefined}>
          {t.ui.refresh}
        </span>
        <span className={busy ? undefined : "refresh-off"} aria-hidden={busy ? undefined : "true"}>
          {t.ui.refreshing}
        </span>
      </button>
      <UpdatedAgo at={loadedAt} />
    </span>
  );
}
