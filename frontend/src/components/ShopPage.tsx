"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { getShop, listCities } from "@/api/client";
import { t } from "@/i18n";
import { useLoad } from "@/lib/use-load";
import { BotModeSwitch } from "./BotModeSwitch";
import { shopCrumb } from "./Breadcrumbs";
import { CatalogSummary } from "./CatalogSummary";
import { CatalogSync } from "./CatalogSync";
import { ConnectionPanel } from "./ConnectionPanel";
import { CredentialsForm } from "./CredentialsForm";
import { DeleteShopButton } from "./DeleteShopButton";
import { ErrorMessage } from "./ErrorMessage";
import { HaltBanner } from "./HaltBanner";
import { PageHeader } from "./PageHeader";
import { RefreshButton } from "./RefreshButton";
import { ShopSettingsForm } from "./ShopSettingsForm";
import { useIsAdmin, useShellShop } from "./shell-shop";
import { WriteBanner } from "./WriteBanner";

export function ShopPage() {
  const { shopId } = useParams<{ shopId: string }>();
  const load = useCallback(() => getShop(shopId), [shopId]);
  const { data: shop, error, loading, loadedAt, reload, setData } = useLoad(load);
  // Ошибка справочника не показывается: форма работает как при пустом списке.
  const { data: cities } = useLoad(listCities);
  const { shop: menuShop, pending: menuPending, update } = useShellShop();
  const isAdmin = useIsAdmin();
  // Меню ведёт к товарам и журналу только своего (единственного) магазина.
  // Пока список магазинов не пришёл, ссылок нет: иначе они исчезли бы и сдвинули страницу вверх.
  const showLinks = !menuPending && menuShop?.id !== shopId;
  // Один из двух PATCH магазина (режим или форма) за раз: ответы не обгоняют друг друга.
  const [saving, setSaving] = useState(false);

  // Блок магазина в меню сразу показывает свежий режим бота и остановку.
  useEffect(() => {
    if (shop) update(shop);
  }, [shop, update]);

  return (
    <main className="page-narrow page-grow">
      <PageHeader
        crumbs={[{ label: shopCrumb(shop, shopId).label }]}
        title={t.ui.settingsTitle}
        actions={<RefreshButton onRefresh={reload} busy={loading} loadedAt={loadedAt} />}
      />
      {showLinks ? (
        <p>
          <Link href={`/shops/${shopId}/products`}>{t.ui.toProducts}</Link>{" "}
          <Link href={`/shops/${shopId}/journal`}>{t.ui.toJournal}</Link>
        </p>
      ) : null}
      <ErrorMessage error={error} />
      {shop === null && loading ? <p>{t.ui.loading}</p> : null}
      {shop !== null ? (
        <>
          <WriteBanner shop={shop} />
          <HaltBanner shop={shop} onShop={setData} />
          <BotModeSwitch shop={shop} onShop={setData} saving={saving} onSaving={setSaving} />
          <ConnectionPanel shop={shop} onShop={setData} />
          <div className={shop.connection_state === "connected" ? "card" : undefined}>
            {shop.connection_state === "connected" ? <CatalogSummary shop={shop} /> : null}
            <CatalogSync shop={shop} onShop={setData} />
          </div>
          <ShopSettingsForm
            shop={shop}
            onShop={setData}
            cities={cities ?? []}
            saving={saving}
            onSaving={setSaving}
          />
          <CredentialsForm shop={shop} onShop={setData} />
          {isAdmin ? <DeleteShopButton shopId={shop.id} /> : null}
        </>
      ) : null}
    </main>
  );
}
