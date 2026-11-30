#!/bin/bash
# Точка входа сервиса db установки одним compose-файлом (ADR 0041).
# Читает пароли владельца и приложения из файлов секретов и отдаёт их неизменному 10-roles.sql
# через переменные KASPISA_DB_OWNER_PASSWORD и KASPISA_DB_APP_PASSWORD. Пароль суперпользователя
# образ postgres читает сам (POSTGRES_PASSWORD_FILE). Затем запускает родную точку входа образа.
# Пути файлов: KASPISA_DB_OWNER_PASSWORD_FILE, KASPISA_DB_APP_PASSWORD_FILE (умолчание —
# /run/secrets/<имя>/<имя>). Значения в вывод не попадают.
set -euo pipefail

fail() {
    echo "db-entrypoint: $*" >&2
    exit 1
}

# load_hex ПЕРЕМЕННАЯ ПУТЬ ИМЯ: значение без концевых \r, \n, пробелов; только строчные hex-цифры.
load_hex() {
    local v
    [ -f "$2" ] || fail "нет файла секрета $3: $2"
    v=$(cat "$2") || fail "файл секрета $3 не читается: $2"
    while [[ $v == *[$'\r\n \t'] ]]; do v=${v%?}; done
    [[ $v =~ ^[0-9a-f]+$ ]] || fail "файл секрета $3 повреждён: ожидаются hex-цифры"
    printf -v "$1" '%s' "$v"
}

if [ -n "${POSTGRES_PASSWORD_FILE:-}" ] && [ ! -f "$POSTGRES_PASSWORD_FILE" ]; then
    fail "нет файла секрета postgres_password: $POSTGRES_PASSWORD_FILE"
fi

load_hex KASPISA_DB_OWNER_PASSWORD \
    "${KASPISA_DB_OWNER_PASSWORD_FILE:-/run/secrets/db_owner_password/db_owner_password}" db_owner_password
load_hex KASPISA_DB_APP_PASSWORD \
    "${KASPISA_DB_APP_PASSWORD_FILE:-/run/secrets/db_app_password/db_app_password}" db_app_password
export KASPISA_DB_OWNER_PASSWORD KASPISA_DB_APP_PASSWORD

exec docker-entrypoint.sh "$@"
