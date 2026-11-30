#!/bin/bash
# Копия перед миграцией установки одним compose-файлом (ADR 0041, проект этапа 26, раздел 5.2).
# Работает под владельцем каталога копий (as-owner.sh); подключение — PGHOST, PGUSER, PGPASSWORD, PGDATABASE.
# Копия `update` снимается, только если сменилась версия (метка /backups/.version) и база не пуста.
# Если у kaspisa_app есть соединения, отказ: старые api и worker не должны работать во время миграции.
# Входы: KASPISA_VERSION (обязательна), KASPISA_DEPLOY_DIR (/opt/kaspisa/deploy), KASPISA_BACKUP_DIR (/backups).
set -euo pipefail
umask 077

VERSION=${KASPISA_VERSION:-}
DEPLOY=${KASPISA_DEPLOY_DIR:-/opt/kaspisa/deploy}
DIR=${KASPISA_BACKUP_DIR:-/backups}
LABEL=$DIR/.version

if [ -z "$VERSION" ]; then
    echo "pre-migrate: не задана KASPISA_VERSION" >&2
    exit 2
fi

write_label() {
    printf '%s\n' "$VERSION" >"$LABEL.tmp"
    mv -f -- "$LABEL.tmp" "$LABEL"
}

current=""
if [ -f "$LABEL" ]; then current=$(cat "$LABEL"); fi
if [ "$current" = "$VERSION" ]; then
    exit 0
fi

has_table=$(psql -XtAq -v ON_ERROR_STOP=1 -c "select to_regclass('public.alembic_version') is not null") || {
    echo "pre-migrate: не удалось проверить базу, копия и миграция не начаты" >&2
    exit 1
}
if [ "$has_table" != t ]; then
    # База пуста (новая установка или сброс): защищать нечего.
    write_label
    exit 0
fi

# Соединения проверяются в течение окна ожидания (KASPISA_PREMIGRATE_WAIT секунд, умолчание 15):
# при смене образа db compose пересоздаёт её, соединения старых api и worker рвутся, и они
# переподключаются не сразу (worker - не позже чем через несколько секунд простоя).
wait_left=${KASPISA_PREMIGRATE_WAIT:-15}
while true; do
    conns=$(psql -XtAq -v ON_ERROR_STOP=1 -c "select count(*) from pg_stat_activity where usename = 'kaspisa_app'") || {
        echo "pre-migrate: не удалось проверить соединения, копия и миграция не начаты" >&2
        exit 1
    }
    if [ "$conns" != 0 ]; then
        echo "pre-migrate: работают старые api и worker. Обновление: docker compose stop api worker, затем docker compose up -d" >&2
        exit 1
    fi
    [ "$wait_left" -gt 0 ] || break
    sleep 1
    wait_left=$((wait_left - 1))
done

if ! KASPISA_BACKUP_DIR=$DIR bash "$DEPLOY/backup.sh" update; then
    echo "pre-migrate: копия перед миграцией не снята, миграция не начата" >&2
    exit 1
fi
write_label
