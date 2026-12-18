import type { ReactNode } from "react";

import { Breadcrumbs, type Crumb } from "./Breadcrumbs";

/**
 * Общая шапка страницы кабинета: крошки, заголовок с добавками (счётчики, кнопки рядом с ним)
 * и строка действий. Высота строки крошек и строки действий постоянная — страница не прыгает.
 */
export function PageHeader({
  crumbs,
  title,
  titleExtra,
  actions,
}: {
  crumbs?: Crumb[];
  title: ReactNode;
  titleExtra?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="page-head">
      {crumbs === undefined ? null : <Breadcrumbs items={crumbs} />}
      <div className="page-title">
        <h1>{title}</h1>
        {titleExtra}
      </div>
      {actions === undefined ? null : <div className="page-actions">{actions}</div>}
    </div>
  );
}
