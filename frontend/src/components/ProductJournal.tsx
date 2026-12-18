"use client";

import { useCallback, useState } from "react";

import { listPriceChanges } from "@/api/client";
import type { PriceChange } from "@/api/types";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { BusyButton } from "./BusyButton";
import { ErrorMessage } from "./ErrorMessage";
import { PriceChangeTable } from "./PriceChangeTable";

const PAGE = 10;
/** Предел `limit` сервера (`PAGE_MAX`): дальше 200 записей журнал карточки не листает. */
const CAP = 200;

/**
 * Журнал изменений цен одного товара: по 10 записей и «Показать ещё».
 * Всегда читается один срез с начала (`offset = 0`, `limit = показано + 1`): лишняя запись
 * говорит, что есть ещё, а перечитывание (`refreshKey`) заменяет список целиком, без дублей.
 */
export function ProductJournal({
  shopId,
  productId,
  refreshKey,
}: {
  shopId: string;
  productId: number;
  refreshKey: number;
}) {
  const [shown, setShown] = useState(PAGE);
  // Строки последнего ответа: `useLoad` при смене `shown` на время запроса обнуляет данные.
  // `shown` — сколько строк было запрошено к показу, когда пришёл этот ответ.
  const [last, setLast] = useState<{ items: PriceChange[]; shown: number } | null>(null);
  const load = useCallback(
    () => listPriceChanges(shopId, { productId, limit: Math.min(shown + 1, CAP), offset: 0 }),
    // `refreshKey` не читается в загрузчике: его смена — приказ перечитать срез.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shopId, productId, shown, refreshKey],
  );
  const { data, error, loading } = useLoad(load);
  if (data !== null && (last === null || data.items !== last.items)) {
    setLast({ items: data.items, shown });
  }

  const items = last?.items ?? [];
  const rows = items.slice(0, Math.min(shown, last?.shown ?? shown));
  const hasMore = last !== null && last.shown < CAP && items.length > last.shown;
  const loadingMore = loading && last !== null && shown > last.shown && hasMore;
  const capped = last !== null && last.shown >= CAP && items.length >= CAP;

  return (
    <div className="stack">
      <ErrorMessage error={error} />
      {last === null && loading ? <p>{t.ui.loading}</p> : null}
      {last !== null && items.length === 0 ? <p>{t.ui.journalEmpty}</p> : null}
      {rows.length > 0 ? <PriceChangeTable shopId={shopId} items={rows} withProduct={false} /> : null}
      {hasMore || loadingMore ? (
        <BusyButton
          type="button"
          className="btn"
          busy={loadingMore}
          busyText={t.ui.loadingMore}
          onClick={() => setShown(shown + PAGE)}
        >
          {t.ui.showMore}
        </BusyButton>
      ) : null}
      {capped ? <p>{t.ui.journalCap}</p> : null}
    </div>
  );
}
