"use client";

import { useCallback, useState } from "react";

import { listPriceChanges } from "@/api/client";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { ErrorMessage } from "./ErrorMessage";
import { PriceChangeTable } from "./PriceChangeTable";
import { RefreshButton } from "./RefreshButton";

const LIMIT = 50;

/** Журнал изменений цен магазина: страницы по 50 записей. Журнал одного товара — `ProductJournal`. */
export function PriceChangeList({ shopId }: { shopId: string }) {
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => listPriceChanges(shopId, { limit: LIMIT, offset }), [shopId, offset]);
  const { data, error, loading, loadedAt, reload } = useLoad(load);
  const items = data?.items ?? [];

  return (
    <section className="stack fill">
      <RefreshButton onRefresh={reload} busy={loading} loadedAt={loadedAt} />
      <ErrorMessage error={error} />
      {data === null && loading ? <p>{t.ui.loading}</p> : null}
      {data !== null && items.length === 0 && offset === 0 ? <p>{t.ui.journalEmpty}</p> : null}
      {items.length > 0 ? <PriceChangeTable shopId={shopId} items={items} withProduct /> : null}
      {data !== null ? (
        <div className="pager">
          <button type="button" className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - LIMIT))}>
            {t.ui.pagePrev}
          </button>
          <button type="button" className="btn" disabled={items.length < LIMIT} onClick={() => setOffset(offset + LIMIT)}>
            {t.ui.pageNext}
          </button>
        </div>
      ) : null}
    </section>
  );
}
