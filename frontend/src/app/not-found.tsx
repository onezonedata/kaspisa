import Link from "next/link";

import { SourceLink } from "@/components/SourceLink";
import { t } from "@/i18n";

/** Страница 404: бокового меню нет, ссылка на исходный код нужна и здесь — внизу карточки. */
export default function NotFound() {
  return (
    <div className="auth-page">
      <main className="auth">
        <h1>{t.ui.notFoundTitle}</h1>
        <p>
          <Link href="/shops">{t.ui.notFoundBack}</Link>
        </p>
        <SourceLink />
      </main>
    </div>
  );
}
