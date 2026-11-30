"use client";

import type { VersionOut } from "@/api/types";
import { fill, t } from "@/i18n";

const RELEASE_PREFIX = "https://github.com/";

// Команда обновления установки через compose.yml (ADR 0041): сначала остановить api и worker.
const COMPOSE_URL = "https://github.com/onezonedata/kaspisa/releases/latest/download/compose.yml";
const updateCommand = (curl: string) =>
  `docker compose stop api worker; ${curl} -fLO ${COMPOSE_URL}; docker compose up -d`;

/**
 * Плашка «вышла новая версия». Версию запрашивает AppShell и передаёт сюда;
 * без данных (ошибка запроса, загрузка) и без обновления ничего не показывает.
 */
export function UpdateBanner({ data }: { data: VersionOut | null | undefined }) {
  if (!data || !data.update_available || data.latest === null) return null;

  const url = data.release_url;
  const safeUrl = url !== null && url.startsWith(RELEASE_PREFIX) ? url : null;
  return (
    <section className="banner tone-info">
      <p role="status">{fill(t.ui.updateAvailable, { latest: data.latest, current: data.current })}</p>
      {safeUrl !== null ? (
        <a href={safeUrl} target="_blank" rel="noopener noreferrer">
          {t.ui.updateHow}
        </a>
      ) : null}
      {data.install_method === "compose" ? (
        <>
          <p>{t.ui.updateCommandHint}</p>
          <p>{t.ui.updateCommandWindows}</p>
          <pre>
            <code>{updateCommand("curl.exe")}</code>
          </pre>
          <p>{t.ui.updateCommandUnix}</p>
          <pre>
            <code>{updateCommand("curl")}</code>
          </pre>
        </>
      ) : null}
    </section>
  );
}
