import Link from "next/link";

import type { PriceChange } from "@/api/types";
import { codeText, fill, formatDuration, journalErrorText, t } from "@/i18n";
import { formatDateTime, formatPrice } from "@/lib/format";
import { resultStatus } from "@/lib/status-badge";
import { StatusBadge } from "./StatusBadge";

/** Подробности решения: только то, что есть в строке. */
function details(c: PriceChange): string[] {
  const out: string[] = [];
  if (c.competitor_name !== null && c.competitor_price !== null) {
    out.push(
      fill(t.ui.competitorDetail, {
        name: c.competitor_name,
        id: c.competitor_merchant_id ?? "—",
        price: formatPrice(c.competitor_price),
      }),
    );
  }
  if (c.target_price !== null) out.push(fill(t.ui.targetDetail, { price: formatPrice(c.target_price) }));
  if (c.capped_at_max) out.push(t.ui.cappedAtMax);
  if (c.skipped_competitors > 0) out.push(fill(t.ui.skippedCompetitors, { n: c.skipped_competitors }));
  if (c.cities_aligned) out.push(t.ui.citiesAligned);
  return out;
}

/** Сколько прошло от отправки цены до итога; «—», если итог не выяснен или не применим. */
function resolvedIn(c: PriceChange): string {
  if (c.resolved_at === null) return "—";
  const ms = Date.parse(c.resolved_at) - Date.parse(c.created_at);
  return formatDuration(Math.max(0, Math.round(ms / 1000)));
}

/** Таблица записей журнала цен. Столбец «Товар» со ссылкой — только в журнале магазина. */
export function PriceChangeTable({
  shopId,
  items,
  withProduct,
}: {
  shopId: string;
  items: PriceChange[];
  withProduct: boolean;
}) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>{t.ui.colWhen}</th>
            {withProduct ? <th>{t.ui.colProduct}</th> : null}
            <th className="num">{t.ui.colChange}</th>
            <th>{t.ui.colReason}</th>
            <th>{t.ui.colResult}</th>
            <th title={t.ui.colResolvedInHint}>{t.ui.colResolvedIn}</th>
            <th>{t.ui.colError}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((c) => (
            <tr key={c.id}>
              <td>{formatDateTime(c.created_at)}</td>
              {withProduct ? (
                <td className="wrap">
                  {c.sku} <Link href={`/shops/${shopId}/products/${c.product_id}`}>{c.title}</Link>
                </td>
              ) : null}
              <td className="num">
                {c.result === "no_change"
                  ? fill(t.ui.priceUnchanged, { price: formatPrice(c.new_price) })
                  : `${formatPrice(c.old_price)} → ${formatPrice(c.new_price)}`}
              </td>
              <td className="wrap">
                <span>{codeText(t.reason, c.reason)}</span>
                {details(c).map((d) => (
                  <div key={d}>{d}</div>
                ))}
              </td>
              <td>
                <StatusBadge status={`write-${resultStatus(c.result)}`}>
                  {codeText(t.result, c.result)}
                </StatusBadge>
              </td>
              <td>{resolvedIn(c)}</td>
              <td className="wrap">{c.error === null ? "" : journalErrorText(c.error)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
