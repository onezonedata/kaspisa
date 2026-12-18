"use client";

import { useParams } from "next/navigation";
import { useCallback } from "react";

import { getShop } from "@/api/client";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { shopCrumb } from "./Breadcrumbs";
import { PageHeader } from "./PageHeader";
import { PriceChangeList } from "./PriceChangeList";

export function JournalPage() {
  const { shopId } = useParams<{ shopId: string }>();
  // Магазин нужен только для подписи первой крошки: ошибка не показывается, крошка остаётся «Магазин».
  const loadShop = useCallback(() => getShop(shopId), [shopId]);
  const { data: shop } = useLoad(loadShop);
  return (
    <main className="page page-fill">
      <PageHeader
        crumbs={[shopCrumb(shop, shopId), { label: t.ui.navPriceJournal }]}
        title={t.ui.journalTitle}
      />
      <PriceChangeList shopId={shopId} />
    </main>
  );
}
