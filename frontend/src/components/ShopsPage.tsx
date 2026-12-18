"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { listShops, type ApiError } from "@/api/client";
import type { Shop } from "@/api/types";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { AddShopForm } from "./AddShopForm";
import { ErrorMessage } from "./ErrorMessage";
import { ShopList } from "./ShopList";

export function ShopsPage() {
  const router = useRouter();
  const [limitError, setLimitError] = useState<ApiError | null>(null);
  // Перенаправление ушло: до смены страницы вместо списка остаётся «Загрузка…».
  const [redirecting, setRedirecting] = useState(false);
  // Первый ответ этого показа страницы ещё не разобран. Очистка срабатывает и при скрытии
  // страницы (Activity), поэтому возврат на «Магазины» снова проверяет число магазинов.
  const fresh = useRef(false);
  // Ответ этого показа страницы получен и разобран: до него прежние данные (при возврате через
  // Activity) не рисуются, иначе при одном магазине список мелькнёт перед переходом.
  const [checked, setChecked] = useState(false);
  // Номер показа страницы: растёт и при показе, и при скрытии. Ответ, начатый при другом номере,
  // принадлежит прошлому показу и ничего не делает: ни `checked`, ни перенаправления. Простой флаг
  // «страница показана» не годится: после возврата он снова `true`, и ответ прошлого показа
  // поставил бы `checked` с прежними данными.
  const shown = useRef(0);
  useEffect(() => {
    fresh.current = true;
    shown.current += 1;
    return () => {
      fresh.current = false;
      shown.current += 1;
      setRedirecting(false);
      setChecked(false);
    };
  }, []);

  // Эффект загрузки (useLoad) идёт после эффекта выше: к первому запросу `fresh` поставлен, а номер
  // показа уже увеличен. Если перенести этот эффект ниже useLoad, запрос запомнит номер прошлого показа.
  const load = useCallback(async () => {
    const gen = shown.current;
    const shops = await listShops();
    if (gen !== shown.current) return shops;
    if (fresh.current) {
      fresh.current = false;
      if (shops.length === 1) {
        setRedirecting(true);
        router.replace(`/shops/${shops[0].id}/products`);
      }
    }
    setChecked(true);
    return shops;
  }, [router]);
  const { data, error, reload } = useLoad(load);
  const hasShops = data !== null && data.length > 0;

  function onAdded(_shop: Shop | null, limit?: ApiError) {
    // Форма сама ведёт к новому магазину: ответ перечитанного списка не перенаправляет.
    fresh.current = false;
    setLimitError(limit ?? null);
    reload();
  }

  return (
    <main className="page-narrow">
      <h1>{t.ui.shopsTitle}</h1>
      <ErrorMessage error={error} />
      {redirecting ? <p>{t.ui.loading}</p> : null}
      {!redirecting && hasShops ? <ErrorMessage error={limitError} /> : null}
      {!checked && !redirecting && error === null ? <p>{t.ui.loading}</p> : null}
      {!redirecting && checked && data !== null ? <ShopList shops={data} /> : null}
      {!redirecting && checked && data !== null && data.length === 0 ? <AddShopForm onAdded={onAdded} /> : null}
    </main>
  );
}
