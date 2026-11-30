#!/bin/bash
# Восстановление базы одной командой (ADR 0041, проект этапа 26, раздел 5.4):
#   docker compose run --rm restore ИМЯ.dump [--yes]
# Запускается через as-owner.sh: процесс с UID владельца каталога копий, подключение суперпользователем
# (PGHOST, PGUSER=postgres, PGPASSWORD, PGDATABASE). Порядок:
#   1. имя и файл; 2. pg_restore --list; 3. ревизия копии и базы; 4. копия другой версии — только при
#   остановленных api и worker; 5. подтверждение; 6. общая блокировка с backup.sh; 7. страховочная копия
#   restore-*; 8. закрыть базу для kaspisa_app и оборвать её соединения; 9. заменить схему;
#   10. pg_restore; 11. grants.sql (он же выдаёт CONNECT: база открывается только при успехе).
# Повтор на базе, закрытой прошлой неудачной попыткой, страховочную копию не снимает (шаг 7 пропущен).
# Сбой шагов 9-11 оставляет базу закрытой для приложения. Входы: KASPISA_DEPLOY_DIR (/opt/kaspisa/deploy),
# KASPISA_BACKUP_DIR (/backups). Скрипт вызывается как `bash restore.sh`.
set -euo pipefail
umask 077

DEPLOY=${KASPISA_DEPLOY_DIR:-/opt/kaspisa/deploy}
DIR=${KASPISA_BACKUP_DIR:-/backups}
LOCK=$DIR/.lock
SELF=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")
NAME_RE='^(daily|manual|update|restore)-[0-9]{8}T[0-9]{6}Z\.dump$'

fail() {
    echo "restore: $*" >&2
    exit 1
}

# q ЗАПРОС: одно значение из базы без выравнивания.
q() {
    psql -XtAq -v ON_ERROR_STOP=1 -c "$1"
}

app_connections() {
    q "select count(*) from pg_stat_activity where usename = 'kaspisa_app'"
}

# Ревизия alembic: пусто, если таблицы нет.
current_revision() {
    local has
    has=$(q "select to_regclass('public.alembic_version') is not null") ||
        fail "не удалось проверить базу"
    if [ "$has" = t ]; then
        q "select version_num from alembic_version" | head -n 1
    fi
}

# Ревизия из копии: первая строка данных COPY таблицы alembic_version.
dump_revision() {
    pg_restore -a -t alembic_version -f - "$1" |
        awk '/^COPY /{on=1; next} /^\\\.$/{on=0} on && !done{print; done=1}'
}

# Сбой после закрытия базы: она остаётся закрытой, открыть её может только успешное восстановление.
closed_fail() {
    local hint="база до попытки была пустой, копия не снималась"
    if [ -n "$SAFETY" ]; then
        hint="текущее состояние до попытки сохранено в $SAFETY"
    elif [ "$PREV_CLOSED" = 1 ]; then
        hint="база уже была закрыта прошлой неудачной попыткой, новая копия не снималась: она сняла бы разрушенную базу. Состояние до первой попытки лежит в самой свежей копии restore-*"
        if [ -n "$LAST_SAFETY" ]; then hint="$hint ($LAST_SAFETY)"; fi
    fi
    echo "restore: восстановление не удалось. База закрыта для приложения, чтобы бот не работал на разрушенной базе. Повторите с этой или другой копией; $hint." >&2
    exit 1
}

# Имя самой свежей страховочной копии restore-*; пусто, если их нет.
latest_safety() {
    for f in "$DIR"/restore-*.dump; do
        [ -e "$f" ] && basename "$f"
    done | grep -E '^restore-[0-9]{8}T[0-9]{6}Z\.dump$' | sort | tail -n 1 || true
}

locked() {
    local file=$1 can_connect
    SAFETY=""
    PREV_CLOSED=0
    LAST_SAFETY=""
    # База, закрытая прошлой неудачной попыткой, уже разрушена: страховочная копия с неё затёрла бы
    # копию состояния до первой попытки (ротация restore - 3). Проверка под блокировкой.
    can_connect=$(q "select has_database_privilege('kaspisa_app', 'kaspisa', 'CONNECT')") ||
        fail "не удалось проверить доступ к базе, база не тронута"
    if [ "$can_connect" != t ]; then
        PREV_CLOSED=1
        LAST_SAFETY=$(latest_safety)
    elif [ -n "$BEFORE" ]; then
        # Страховочная копия текущей базы (класс restore, ротация 3); блокировка уже взята.
        KASPISA_BACKUP_DIR=$DIR bash "$DEPLOY/backup.sh" dump restore ||
            fail "страховочная копия не снята, база не тронута"
        SAFETY=$(latest_safety)
    fi

    psql -X -v ON_ERROR_STOP=1 -q -c "REVOKE CONNECT ON DATABASE kaspisa FROM kaspisa_app" ||
        fail "не удалось закрыть базу для приложения, база не тронута"
    psql -X -v ON_ERROR_STOP=1 -q -c "select pg_terminate_backend(pid) from pg_stat_activity where usename = 'kaspisa_app'" >/dev/null ||
        closed_fail

    if ! psql -X -v ON_ERROR_STOP=1 -q -1 -c "SET ROLE kaspisa" -c "DROP SCHEMA public CASCADE" -c "CREATE SCHEMA public"; then
        closed_fail
    fi
    if ! pg_restore --no-owner --role=kaspisa --exit-on-error -d "${PGDATABASE:-kaspisa}" "$file"; then
        closed_fail
    fi
    if ! psql -X -v ON_ERROR_STOP=1 -q -1 -c "SET ROLE kaspisa" -f "$DEPLOY/postgres/grants.sql"; then
        closed_fail
    fi
    # grants.sql первой строкой выдаёт CONNECT и идёт одной транзакцией: база открыта только при успехе.
    if [ "$DUMP_REV" != "$BEFORE" ]; then
        echo "Готово. Выполните docker compose up -d"
    else
        # api и worker сами заменят оборванные соединения (pool_pre_ping), перезапуск не нужен.
        echo "Готово."
    fi
}

if [ "${1:-}" = _locked ]; then
    locked "$2"
    exit 0
fi

YES=0
NAME=""
for arg in "$@"; do
    case $arg in
    --yes) YES=1 ;;
    *) NAME=$arg ;;
    esac
done
if [ -z "$NAME" ]; then
    echo "использование: restore.sh ИМЯ.dump [--yes]" >&2
    exit 2
fi
# Путь отрезается: data\backups\ИМЯ и data/backups/ИМЯ тоже работают.
NAME=${NAME##*/}
NAME=${NAME##*\\}
if ! [[ $NAME =~ $NAME_RE ]]; then
    echo "restore: имя копии должно быть вида daily-20261130T030000Z.dump (daily, manual, update или restore)" >&2
    exit 2
fi
FILE=$DIR/$NAME
[ -f "$FILE" ] || fail "нет файла копии: $NAME (ищу в $DIR)"

pg_restore --list "$FILE" >/dev/null 2>&1 || fail "файл копии повреждён или оборван, база не тронута"

DUMP_REV=$(dump_revision "$FILE") || fail "не удалось прочитать ревизию из копии, база не тронута"
BEFORE=$(current_revision) || fail "не удалось прочитать ревизию базы"
if [ "$DUMP_REV" != "$BEFORE" ]; then
    conns=$(app_connections) || fail "не удалось проверить соединения"
    if [ "$conns" != 0 ]; then
        fail "копия от другой версии kaspisa. Выполните: docker compose stop api worker, затем эту команду ещё раз, затем docker compose up -d"
    fi
fi

if [ "$YES" = 0 ]; then
    if [ ! -t 0 ]; then
        fail "нет терминала для подтверждения; для запуска без терминала добавьте --yes"
    fi
    echo "База kaspisa будет заменена копией $NAME. Введите yes:"
    read -r answer || answer=""
    [ "$answer" = yes ] || fail "отменено, база не тронута"
fi

export DUMP_REV BEFORE
exec flock -w 600 "$LOCK" bash "$SELF" _locked "$FILE"
