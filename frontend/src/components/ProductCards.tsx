import Link from "next/link";

import type { Product } from "@/api/types";
import { fill, t } from "@/i18n";
import { checkSummary, lastCheckText, priceText, problemSummary, trackedPosition } from "@/lib/product-view";
import { formatPrice } from "@/lib/format";
import { EyeToggle } from "./EyeToggle";
import { StatusBadge } from "./StatusBadge";

/**
 * Карточки товаров для телефона (вместо таблицы): название и артикул, глаз, цена и позиция,
 * плашки «Проверки» и «Проблем» без подсказок, время проверки. Вся карточка ведёт на товар;
 * полный текст решения — на странице товара.
 */
export function ProductCards({
  shopId,
  items,
  selected,
  allSelected,
  onSelectAll,
  onSelect,
  busy,
  onToggleTracked,
}: {
  shopId: string;
  items: Product[];
  selected: ReadonlySet<number>;
  allSelected: boolean;
  onSelectAll: (on: boolean) => void;
  onSelect: (id: number, on: boolean) => void;
  busy: ReadonlySet<number>;
  onToggleTracked: (id: number, tracked: boolean) => void;
}) {
  return (
    <>
      {items.length === 0 ? null : (
        <label className="hit product-cards-all">
          <input
            type="checkbox"
            checked={allSelected}
            onChange={(e) => onSelectAll(e.target.checked)}
          />
          <span>{t.ui.selectAll}</span>
        </label>
      )}
      <ul className="product-cards">
        {items.map((p) => {
          const check = checkSummary(p);
          const problem = problemSummary(p);
          const last = lastCheckText(p);
          return (
            <li key={p.id} className="product-card" data-selected={selected.has(p.id) ? "true" : undefined}>
              <label className="hit">
                <input
                  type="checkbox"
                  aria-label={fill(t.ui.selectRow, { sku: p.sku })}
                  checked={selected.has(p.id)}
                  onChange={(e) => onSelect(p.id, e.target.checked)}
                />
              </label>
              <div className="product-card-title">
                <Link href={`/shops/${shopId}/products/${p.id}`} title={p.title}>
                  {p.title}
                </Link>
                <div className="sku">{p.sku}</div>
              </div>
              <EyeToggle product={p} busy={busy.has(p.id)} onToggle={onToggleTracked} />
              <dl className="product-card-facts">
                <div>
                  <dt>{t.ui.colPrice}</dt>
                  <dd className="num">{priceText(p.current_price)}</dd>
                </div>
                <div>
                  <dt>{t.ui.colPosition}</dt>
                  <dd className="num">{trackedPosition(p)}</dd>
                </div>
              </dl>
              {check !== null || problem !== null ? (
                <div className="product-card-badges">
                  {check === null ? null : (
                    <>
                      <StatusBadge status={`check-${check.tone}`}>{check.text}</StatusBadge>
                      {check.price !== null ? <span className="num">{formatPrice(check.price)}</span> : null}
                    </>
                  )}
                  {problem === null ? null : <StatusBadge status="check-problem">{problem.full}</StatusBadge>}
                </div>
              ) : null}
              {last === null ? null : <small className="product-card-last">{last}</small>}
            </li>
          );
        })}
      </ul>
    </>
  );
}
