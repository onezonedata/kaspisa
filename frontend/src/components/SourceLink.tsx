import { t } from "@/i18n";
import { APP_VERSION, SOURCE_HREF } from "@/lib/source";
import { Icon } from "./icons";

/**
 * Ссылка на исходный код и версия (AGPL §13). Подвала нет (Н24 ADR 0061): в кабинете строка
 * стоит внизу бокового меню, на входе и странице 404 — внизу карточки. В меню у ссылки значок:
 * свёрнутая полоса прячет подписи, и ссылка остаётся видна значком.
 */
export function SourceLink({ inSidebar = false }: { inSidebar?: boolean }) {
  return (
    <p className={inSidebar ? "source-link side-source" : "source-link"}>
      <a href={SOURCE_HREF} target="_blank" rel="noopener noreferrer">
        {inSidebar ? <Icon name="code" /> : null}
        <span className="nav-label">{t.ui.sourceCode}</span>
      </a>
      {/* В меню версия — строкой под ссылкой, без разделителя. */}
      <span className="source-version">
        {inSidebar ? null : " · "}
        {t.ui.versionLabel} {APP_VERSION}
      </span>
    </p>
  );
}
