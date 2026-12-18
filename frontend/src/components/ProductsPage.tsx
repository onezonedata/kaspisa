"use client";

import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";

import { getCatalogSummary, getShop } from "@/api/client";
import type { Shop } from "@/api/types";
import { fill, t } from "@/i18n";
import { readSession } from "@/lib/prefs";
import { useLoad } from "@/lib/use-load";
import { shopCrumb } from "./Breadcrumbs";
import { CatalogSync, CatalogSyncReserve } from "./CatalogSync";
import { PageHeader } from "./PageHeader";
import { ProductsTable, trackedKey, type InitialTracked } from "./ProductsTable";
import { useShellShop } from "./shell-shop";

function initialTrackedFilter(param: string | null, shopId: string): InitialTracked {
  if (param === "true" || param === "false") return param;
  if (param === "all") return "";
  const saved = readSession(trackedKey(shopId));
  if (saved === "" || saved === "true" || saved === "false") return saved;
  return "auto";
}

export function ProductsPage() {
  const { shopId } = useParams<{ shopId: string }>();
  // Начальный фильтр: адрес (?tracked=true|false|all), затем выбор, который помнит вкладка, затем
  // «Отслеживаются» с откатом на «Все». Обратно в адрес фильтр не пишется.
  const tracked = useSearchParams().get("tracked");
  const initialTracked = initialTrackedFilter(tracked, shopId);
  const { shop, pending, update } = useShellShop();
  const ownShop = shop !== null && shop.id === shopId ? shop : null;
  // Номер загрузки каталога: новый номер перечитывает список и счётчик.
  const [syncVersion, setSyncVersion] = useState(0);
  const onSynced = (fresh: Shop) => {
    update(fresh);
    setSyncVersion((v) => v + 1);
  };

  // Счётчик вспомогательный: ошибка сводки не показывается, связь видна по таблице.
  // syncVersion — в зависимостях: после загрузки каталога сводка запрашивается заново.
  const loadSummary = useCallback(
    () => getCatalogSummary(shopId),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shopId, syncVersion],
  );
  const { data: summary } = useLoad(loadSummary);

  // Город магазина нужен ссылкам на сайт Kaspi (ADR 0052). Магазин каркаса не подходит: при двух
  // магазинах он null. Не загрузился — undefined, ссылок нет, ошибка не показывается.
  const loadShop = useCallback(() => getShop(shopId), [shopId]);
  const { data: cityShop } = useLoad(loadShop);
  const cityId = cityShop === null ? undefined : (cityShop.city_id ?? null);
  const counter =
    summary === null
      ? null
      : summary.total !== null
        ? fill(t.ui.productsCount, { total: summary.total, tracked: summary.tracked ?? 0 })
        : fill(t.ui.trackedCount, { n: summary.tracked ?? 0 });

  return (
    <main className="page-fill">
      <PageHeader
        crumbs={[shopCrumb(cityShop, shopId), { label: t.ui.productsTitle }]}
        title={t.ui.productsTitle}
        titleExtra={
          <>
            {counter === null ? null : <span className="count">{counter}</span>}
            {summary?.off_sale ? (
              <span className="count">{fill(t.ui.offSaleCount, { n: summary.off_sale })}</span>
            ) : null}
            {ownShop !== null ? (
              <CatalogSync shop={ownShop} onShop={onSynced} />
            ) : pending ? (
              <CatalogSyncReserve />
            ) : null}
          </>
        }
      />
      <ProductsTable
        shopId={shopId}
        initialTracked={initialTracked}
        reloadKey={syncVersion}
        cityId={cityId}
      />
    </main>
  );
}
