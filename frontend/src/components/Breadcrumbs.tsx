import Link from "next/link";

import type { Shop } from "@/api/types";
import { fill, t } from "@/i18n";

/** Элемент пути: без `href` — текущая страница. */
export interface Crumb {
  label: string;
  href?: string;
}

/** Первая крошка: «Магазин 123»; пока магазин не загружен или не подключён — «Магазин». */
export function shopCrumb(shop: Pick<Shop, "merchant_uid"> | null, shopId: string): Crumb {
  const uid = shop?.merchant_uid ?? null;
  return {
    label: uid === null ? t.ui.shopTitle : fill(t.ui.crumbShop, { uid }),
    href: `/shops/${shopId}`,
  };
}

/**
 * Путь к странице в одну строку постоянной высоты. Последний элемент — текущая страница, не ссылка;
 * полный текст каждого элемента — в `title` (длинное обрезается многоточием).
 */
export function Breadcrumbs({ items }: { items: Crumb[] }) {
  const last = items.length - 1;
  return (
    <nav className="crumbs" aria-label={t.ui.crumbsLabel}>
      <ol>
        {items.map((item, i) =>
          i === last || item.href === undefined ? (
            <li key={i} aria-current={i === last ? "page" : undefined}>
              <span title={item.label}>{item.label}</span>
            </li>
          ) : (
            <li key={i}>
              <Link href={item.href} title={item.label}>
                {item.label}
              </Link>
            </li>
          ),
        )}
      </ol>
    </nav>
  );
}
