"use client";

import { useParams } from "next/navigation";
import { useCallback, useState } from "react";

import { getProduct, getShop } from "@/api/client";
import { fill, refusalText, t } from "@/i18n";
import { formatDateTime } from "@/lib/format";
import { useAutoRefresh } from "@/lib/auto-refresh";
import { checkNotice, checkTone, countText, hasOpenWrite, kaspiProductUrl, lastCheckText, priceText, trackedPosition } from "@/lib/product-view";
import { useLoad } from "@/lib/use-load";
import { shopCrumb } from "./Breadcrumbs";
import { ErrorMessage } from "./ErrorMessage";
import { PageHeader } from "./PageHeader";
import { Icon } from "./icons";
import { PendingWriteNotice } from "./PendingWriteNotice";
import { PriceRead } from "./PriceRead";
import { ProductJournal } from "./ProductJournal";
import { ProductSettingsForm } from "./ProductSettingsForm";
import { RefreshButton } from "./RefreshButton";

export function ProductPage() {
  const { shopId, productId } = useParams<{ shopId: string; productId: string }>();
  const load = useCallback(() => getProduct(shopId, Number(productId)), [shopId, productId]);
  const { data: product, error, loading, loadedAt, reload, setData } = useLoad(load);

  // Город магазина — для ссылки на сайт Kaspi (ADR 0052); не загрузился — ссылки нет, ошибка не показывается.
  const loadShop = useCallback(() => getShop(shopId), [shopId]);
  const { data: shop } = useLoad(loadShop);

  // Ключ перечитывания журнала: «Обновить» страницы перечитывает и товар, и журнал.
  const [journalKey, setJournalKey] = useState(0);
  const refresh = useCallback(() => {
    reload();
    setJournalKey((k) => k + 1);
  }, [reload]);

  // Пока отправленная цена не подтверждена, страница перечитывается сама (ADR 0061, Н9).
  // Сохранение формы отдельно не учитывается: ответ чтения, начатый до правки, отбрасывает `useLoad`.
  const { restart } = useAutoRefresh({
    active: product !== null && hasOpenWrite(product),
    busy: loading,
    loadedAt,
    refresh,
  });
  const manualRefresh = useCallback(() => {
    restart();
    refresh();
  }, [restart, refresh]);

  const notice = product === null ? null : checkNotice(product);
  const checkTime = product === null ? null : lastCheckText(product);

  return (
    <main className="page-medium page-product page-grow">
      <PageHeader
        crumbs={[
          shopCrumb(shop, shopId),
          { label: t.ui.productsTitle, href: `/shops/${shopId}/products` },
          { label: product?.title ?? t.ui.productTitle },
        ]}
        title={product?.title ?? t.ui.productTitle}
        actions={<RefreshButton onRefresh={manualRefresh} busy={loading} loadedAt={loadedAt} />}
      />
      <ErrorMessage error={error} />
      {product !== null ? (
        <>
          <p className="sku">{product.sku}</p>
          {/* Строка занята и до ответа магазина: ссылка встаёт на место, а карточки не сдвигаются. */}
          <p className="ext-link-row">
            {shop === null ? null : (
              <a
                className="ext-link-text"
                href={kaspiProductUrl(product.master_sku, shop.city_id ?? null)}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Icon name="externalLink" /> {t.ui.kaspiLink}
              </a>
            )}
          </p>
          {product.off_sale_at !== null ? (
            <p role="status">
              {fill(t.ui.productOffSale, { time: formatDateTime(product.off_sale_at) })}
            </p>
          ) : null}
          <div className="product-layout">
            <div className="product-main">
          <section className="card">
            <h2>{t.ui.productState}</h2>
            <dl className="key-figures">
              <div>
                <dt>{t.ui.colPrice}</dt>
                <dd className="num figure" data-field="current_price">
                  {priceText(product.current_price)}
                </dd>
              </div>
              <div>
                <dt>{t.ui.colPosition}</dt>
                <dd className="num figure" data-field="position">
                  {trackedPosition(product)}
                </dd>
              </div>
              <div>
                <dt>{t.ui.colFirstPrice}</dt>
                <dd className="num figure" data-field="first_place_price">
                  {priceText(product.first_place_price)}
                </dd>
              </div>
            </dl>
            <dl className="product-fields">
              <dt>{t.ui.colCompetitors}</dt>
              <dd className="num" data-field="competitors_count">
                {countText(product.competitors_count)}
              </dd>
              {notice !== null ? (
                <>
                  <dt>{t.ui.colCheck}</dt>
                  <dd data-tone={checkTone(product) ?? undefined}>
                    {notice}
                    {checkTime === null ? null : ` (${checkTime})`}
                  </dd>
                </>
              ) : null}
              {product.refusal_reason !== null ? (
                <>
                  <dt>{t.ui.colRefusal}</dt>
                  <dd data-tone="problem">{refusalText(product.refusal_reason)}</dd>
                </>
              ) : null}
            </dl>
          </section>
          <section className="card">
            <h2>{t.ui.priceReadTitle}</h2>
            <PriceRead
              shopId={shopId}
              product={product}
              onRead={setData}
            />
          </section>
          <PendingWriteNotice pending={product.pending_write} />
          <ProductSettingsForm product={product} onProduct={setData} />
            </div>
            <section className="card product-journal">
              <h2>{t.ui.journalTitle}</h2>
              <ProductJournal shopId={shopId} productId={product.id} refreshKey={journalKey} />
            </section>
          </div>
        </>
      ) : null}
    </main>
  );
}
