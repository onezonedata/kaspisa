import type { ReactNode } from "react";

import { t } from "@/i18n";
import { SourceLink } from "./SourceLink";

/** Рамка входа, регистрации и сброса пароля: карточка по центру экрана, ссылка на исходный код внизу карточки. */
export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="auth-page">
      <main className="auth">
        <p className="auth-brand">{t.ui.appName}</p>
        {children}
        <SourceLink />
      </main>
    </div>
  );
}
