"use client";

import Link from "next/link";
import { useCallback, useLayoutEffect, useState, type FormEvent, type ReactNode } from "react";

import { listProducts, updateProduct, type ApiError } from "@/api/client";
import type { Product } from "@/api/types";
import { fill, t } from "@/i18n";
import {
  COLUMNS_KEY,
  DEFAULT_PREFS,
  parseColumnPrefs,
  visibleColumns,
  type ColumnKey,
  type ColumnPrefs,
} from "@/lib/columns";
import { formatPrice } from "@/lib/format";
import { readPref, removePref, writePref, writeSession } from "@/lib/prefs";
import { boundPrice, checkNotice, checkSummary, countText, kaspiProductUrl, lastCheckText, mayHaveOpenWrite, priceText, problemSummary, trackedPosition } from "@/lib/product-view";
import { useAutoRefresh } from "@/lib/auto-refresh";
import { useLoad } from "@/lib/use-load";
import { useIsPhone } from "@/lib/use-phone";
import { BulkBar } from "./BulkBar";
import { ColumnsMenu } from "./ColumnsMenu";
import { ErrorMessage } from "./ErrorMessage";
import { EyeToggle } from "./EyeToggle";
import { Icon } from "./icons";
import { PriceRead } from "./PriceRead";
import { ProductCards } from "./ProductCards";
import { RefreshButton } from "./RefreshButton";
import { StatusBadge } from "./StatusBadge";
import { Tooltip } from "./Tooltip";

const LIMIT = 50;

interface ColumnDef {
  header: ReactNode;
  className?: string;
  /** Закреплённый столбец: класс ставится и на заголовок, и на ячейки (смещения — в стилях). */
  pin?: "pin-select" | "pin-product";
  cell: (p: Product) => ReactNode;
}

type Tri = "" | "true" | "false";
/** Начальный фильтр «Отслеживается»: `"auto"` — «Да», а если отслеживаемых нет — один раз «Все». */
export type InitialTracked = Tri | "auto";
/** Ключ памяти вкладки: выбор пользователя в поле «Отслеживается» для магазина. */
export const trackedKey = (shopId: string) => `kaspisa.productsTracked.${shopId}`;
interface Filters {
  q: string;
  tracked: Tri;
  hasBounds: Tri;
  hasRefusal: Tri;
}
const NO_FILTERS: Filters = { q: "", tracked: "", hasBounds: "", hasRefusal: "" };

const toBool = (value: Tri): boolean | undefined => (value === "" ? undefined : value === "true");

function TriSelect({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Tri;
  onChange: (value: Tri) => void;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value as Tri)}>
        <option value="">{t.ui.filterAll}</option>
        <option value="true">{t.ui.filterYes}</option>
        <option value="false">{t.ui.filterNo}</option>
      </select>
    </label>
  );
}

export function ProductsTable({
  shopId,
  initialTracked = "",
  reloadKey = 0,
  cityId,
}: {
  shopId: string;
  initialTracked?: InitialTracked;
  /**
   * Город сверки магазина для ссылки на сайт Kaspi: `null` — города нет (ссылка в Астану),
   * `undefined` — магазин ещё не загружен, ссылки нет (ADR 0052).
   */
  cityId?: string | null;
  /** Новый номер перечитывает список с текущим фильтром и страницей (после загрузки каталога). */
  reloadKey?: number;
}) {
  const [filters, setFilters] = useState<Filters>({
    ...NO_FILTERS,
    tracked: initialTracked === "auto" ? "true" : initialTracked,
  });
  // Пока true, фильтр «Отслеживается» не выбирал пользователь: пустой первый ответ откатывает его на «Все».
  const [auto, setAuto] = useState(initialTracked === "auto");
  const [orderHint, setOrderHint] = useState(false);
  const [qInput, setQInput] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [rowBusy, setRowBusy] = useState<Set<number>>(new Set());
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [bulkMessage, setBulkMessage] = useState<string | null>(null);
  // Порядок и видимость столбцов — в браузере, одна настройка на все магазины (ADR 0052). Таблица и меню
  // выводятся только после загрузки данных в браузере, поэтому чтение хранилища не расходится с сервером.
  const phone = useIsPhone();
  const [colPrefs, setColPrefs] = useState<ColumnPrefs>(() => parseColumnPrefs(readPref(COLUMNS_KEY)));

  const load = useCallback(
    () =>
      listProducts(shopId, {
        q: filters.q,
        tracked: toBool(filters.tracked),
        hasBounds: toBool(filters.hasBounds),
        hasRefusal: toBool(filters.hasRefusal),
        limit: LIMIT,
        offset,
      }),
    // reloadKey не читается в теле: новый номер даёт новый load и перечитывает список.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shopId, filters, offset, reloadKey],
  );
  const { data, error, loading, loadedAt, reload, setData } = useLoad(load);

  useLayoutEffect(
    () => () => {
      setActionError(null);
      setBulkMessage(null);
    },
    [],
  );

  // Откат: ответ на «Да» без других фильтров пуст, пока выбор не сделал пользователь. Пока откат
  // не выполнен, пустые данные не показываются: ни «Нет товаров», ни таблицы.
  const fallback =
    auto &&
    data !== null &&
    data.total === 0 &&
    filters.tracked === "true" &&
    filters.q === "" &&
    filters.hasBounds === "" &&
    filters.hasRefusal === "" &&
    offset === 0;
  useLayoutEffect(() => {
    if (fallback) resetView({ ...filters, tracked: "" });
    // Первый успешный ответ закрывает откат: дальше фильтр меняет только пользователь.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    else if (auto && data !== null) setAuto(false);
    // resetView и filters читаются только при откате, он зависит от fallback.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fallback, auto, data]);

  // Выбор живёт в пределах страницы: смена поиска, фильтра и страницы его снимает.
  function resetView(next: Filters) {
    setAuto(false);
    setFilters(next);
    setOffset(0);
    setSelected(new Set());
    setBulkMessage(null);
    setOrderHint(false);
  }
  function goTo(next: number) {
    setOrderHint(false);
    setOffset(next);
    setSelected(new Set());
    setBulkMessage(null);
  }
  function onSearch(event: FormEvent) {
    event.preventDefault();
    resetView({ ...filters, q: qInput.trim() });
  }

  async function toggleTracked(id: number, tracked: boolean) {
    setRowBusy((prev) => new Set(prev).add(id));
    setActionError(null);
    try {
      const updated = await updateProduct(shopId, id, { tracked: !tracked });
      // Функциональная форма: ответы приходят в любом порядке, страница могла смениться.
      setData(
        (prev) => prev && { ...prev, items: prev.items.map((p) => (p.id === id ? updated : p)) },
      );
      setOrderHint(true);
    } catch (e) {
      setActionError(e as ApiError);
    } finally {
      setRowBusy((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  }

  // Во время отката данные считаются не пришедшими.
  const shown = fallback ? null : data;
  const items = shown?.items ?? [];
  const total = shown?.total ?? 0;
  const filtered =
    filters.q !== "" || filters.tracked !== "" || filters.hasBounds !== "" || filters.hasRefusal !== "";
  const allSelected = items.length > 0 && items.every((p) => selected.has(p.id));
  // Выбор показывается и уходит в действие только для товаров текущей страницы: после перечитывания
  // отмеченный товар мог пропасть из списка, и действие не должно уйти на невидимую строку.
  const selectedIds = items.filter((p) => selected.has(p.id)).map((p) => p.id);

  // Список не отдаёт `pending_write`: признак — «цена отправлена, следующей проверки ещё не было» (Н16).
  const refreshList = useCallback(() => {
    setOrderHint(false);
    reload();
  }, [reload]);
  const { restart } = useAutoRefresh({
    active: items.some(mayHaveOpenWrite),
    busy: loading || rowBusy.size > 0,
    loadedAt,
    refresh: refreshList,
  });

  const toggleRow = (id: number, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  // «Выбрать все на странице»: одно правило для шапки таблицы и карточек телефона.
  const selectAll = (on: boolean) => setSelected(on ? new Set(items.map((p) => p.id)) : new Set());

  // Описание столбцов собирается здесь: ячейкам нужны выбор, переключатель отслеживания и город.
  const defs: Record<ColumnKey, ColumnDef> = {
    select: {
      pin: "pin-select",
      header: (
        <>
          <span className="sr-only">{t.ui.colSelect}</span>
          <label className="hit">
            <input
              type="checkbox"
              aria-label={t.ui.selectAll}
              checked={allSelected}
              onChange={(e) => selectAll(e.target.checked)}
            />
          </label>
        </>
      ),
      cell: (p) => (
        <label className="hit">
          <input
            type="checkbox"
            aria-label={fill(t.ui.selectRow, { sku: p.sku })}
            checked={selected.has(p.id)}
            onChange={(e) => toggleRow(p.id, e.target.checked)}
          />
        </label>
      ),
    },
    product: {
      header: t.ui.colProduct,
      pin: "pin-product",
      className: "product-cell",
      cell: (p) => (
        <>
          <div className="product-title">
            <Link href={`/shops/${shopId}/products/${p.id}`} title={p.title}>
              {p.title}
            </Link>
            {cityId === undefined ? (
              <span className="ext-link" aria-hidden="true">
                <Icon name="externalLink" />
              </span>
            ) : (
              <a
                className="ext-link"
                href={kaspiProductUrl(p.master_sku, cityId)}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={fill(t.ui.kaspiLinkRow, { sku: p.sku })}
                title={t.ui.kaspiLink}
              >
                <Icon name="externalLink" />
              </a>
            )}
          </div>
          <div className="sku">{p.sku}</div>
        </>
      ),
    },
    track: {
      header: <span className="sr-only">{t.ui.colTrack}</span>,
      cell: (p) => (
        <EyeToggle product={p} busy={rowBusy.has(p.id)} onToggle={(id, tracked) => void toggleTracked(id, tracked)} />
      ),
    },
    min: { header: t.ui.colMin, className: "num", cell: (p) => boundPrice(p.min_price) },
    max: { header: t.ui.colMax, className: "num", cell: (p) => boundPrice(p.max_price) },
    step: { header: t.ui.colStep, className: "num", cell: (p) => p.step },
    price: { header: t.ui.colPrice, className: "num price", cell: (p) => priceText(p.current_price) },
    position: { header: t.ui.colPosition, className: "num", cell: (p) => trackedPosition(p) },
    competitors: { header: t.ui.colCompetitors, className: "num", cell: (p) => countText(p.competitors_count) },
    firstPrice: { header: t.ui.colFirstPrice, className: "num", cell: (p) => priceText(p.first_place_price) },
    check: {
      header: t.ui.colCheck,
      className: "text-cell check-cell",
      cell: (p) => {
        const summary = checkSummary(p);
        const notice = checkNotice(p);
        const last = lastCheckText(p);
        return (
          <>
            {summary === null || notice === null ? null : (
              <Tooltip text={notice}>
                <StatusBadge status={`check-${summary.tone}`}>{summary.text}</StatusBadge>
                {summary.price !== null ? (
                  <>
                    {" "}
                    <span className="num">{formatPrice(summary.price)}</span>
                  </>
                ) : null}
              </Tooltip>
            )}
            {last === null ? null : <small> ({last})</small>}
          </>
        );
      },
    },
    priceRead: {
      header: t.ui.colPriceRead,
      cell: (p) => (
        <PriceRead
          shopId={shopId}
          product={p}
          onRead={(result) =>
            setData(
              (prev) =>
                prev && {
                  ...prev,
                  items: prev.items.map((x) => (x.id === p.id ? { ...result, pending_write: null } : x)),
                },
            )
          }
        />
      ),
    },
    problems: {
      header: t.ui.colRefusal,
      className: "text-cell problems-cell",
      cell: (p) => {
        const problem = problemSummary(p);
        if (problem === null) return null;
        const badge = <StatusBadge status="check-problem">{problem.short}</StatusBadge>;
        // Подсказка нужна, только когда полный текст длиннее видимого (отказ с повтором).
        return problem.full === problem.short ? badge : <Tooltip text={problem.full}>{badge}</Tooltip>;
      },
    },
  };
  const columns = visibleColumns(colPrefs);

  function changeColumns(next: ColumnPrefs) {
    setColPrefs(next);
    writePref(COLUMNS_KEY, JSON.stringify(next));
  }
  function resetColumns() {
    setColPrefs(DEFAULT_PREFS);
    removePref(COLUMNS_KEY);
  }

  return (
    <section className="fill">
      <div className="toolbar">
      <form className="toolbar-search" onSubmit={onSearch}>
        <label>
          <span className="sr-only">{t.ui.searchLabel}</span>
          <input
            type="search"
            placeholder={t.ui.searchLabel}
            maxLength={100}
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
          />
        </label>
        <button type="submit" className="btn">{t.ui.searchAction}</button>
      </form>
      <div className="toolbar-filters">
        <TriSelect
          label={t.ui.filterTracked}
          value={filters.tracked}
          onChange={(v) => {
            writeSession(trackedKey(shopId), v);
            resetView({ ...filters, tracked: v });
          }}
        />
        <TriSelect
          label={t.ui.filterHasBounds}
          value={filters.hasBounds}
          onChange={(v) => resetView({ ...filters, hasBounds: v })}
        />
        <TriSelect
          label={t.ui.filterHasRefusal}
          value={filters.hasRefusal}
          onChange={(v) => resetView({ ...filters, hasRefusal: v })}
        />
        <RefreshButton
          onRefresh={() => {
            restart();
            refreshList();
          }}
          busy={loading}
          loadedAt={loadedAt}
        />
      </div>
      </div>

      <ErrorMessage error={error} />
      <ErrorMessage error={actionError} />
      {orderHint ? <p role="status">{t.ui.orderHint}</p> : null}
      {bulkMessage !== null ? <p role="status">{bulkMessage}</p> : null}
      {(shown === null && loading) || fallback ? <p>{t.ui.loading}</p> : null}

      {selectedIds.length > 0 ? (
        <BulkBar
          shopId={shopId}
          selectedIds={selectedIds}
          onDone={(updated, skipped) => {
            setSelected(new Set());
            const done = fill(t.ui.bulkDone, { n: updated });
            setBulkMessage(skipped > 0 ? `${done}. ${fill(t.ui.bulkSkippedOffSale, { n: skipped })}` : done);
            setOrderHint(false);
            reload();
          }}
        />
      ) : null}

      {shown !== null && total === 0 && !filtered ? (
        <p>
          <span>{t.ui.catalogEmpty}</span> <Link href={`/shops/${shopId}`}>{t.ui.toShop}</Link>
        </p>
      ) : null}

      {shown !== null && !(total === 0 && !filtered) ? (
        <>
          {phone ? (
            <ProductCards
              shopId={shopId}
              items={items}
              selected={selected}
              allSelected={allSelected}
              onSelectAll={selectAll}
              onSelect={toggleRow}
              busy={rowBusy}
              onToggleTracked={(id, tracked) => void toggleTracked(id, tracked)}
            />
          ) : (
            <>
          <ColumnsMenu prefs={colPrefs} onChange={changeColumns} onReset={resetColumns} />
          <div className="table-scroll">
<table className="data-table">
            <thead>
              <tr>
                {columns.map((key) => (
                  <th
                    key={key}
                    className={[defs[key].className?.includes("num") ? "num" : "", defs[key].pin ?? ""].join(" ").trim() || undefined}
                  >
                    {defs[key].header}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((p) => (
                <tr key={p.id} data-selected={selected.has(p.id) ? "true" : undefined}>
                  {columns.map((key) => (
                    <td key={key} className={[defs[key].className ?? "", defs[key].pin ?? ""].join(" ").trim() || undefined}>
                      {defs[key].cell(p)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
            </>
          )}
          <div className="pager">
            <p>
              {total === 0 || items.length === 0
                ? t.ui.noProducts
                : fill(t.ui.pageRange, { a: offset + 1, b: offset + items.length, total })}
            </p>
            <button type="button" className="btn" disabled={offset === 0} onClick={() => goTo(Math.max(0, offset - LIMIT))}>
              {t.ui.pagePrev}
            </button>
            <button
              type="button"
              className="btn"
              disabled={offset + LIMIT >= total}
              onClick={() => goTo(offset + LIMIT)}
            >
              {t.ui.pageNext}
            </button>
          </div>
        </>
      ) : null}
    </section>
  );
}
