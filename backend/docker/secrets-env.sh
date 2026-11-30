#!/bin/sh
# Обёртка секретов для migrate, api и worker установки одним compose-файлом (ADR 0041).
# Читает файлы секретов и отдаёт их приложению переменными окружения, затем запускает команду.
#   KASPISA_ENCRYPTION_KEY_FILE -> KASPISA_ENCRYPTION_KEY
#   KASPISA_DB_PASSWORD_FILE + KASPISA_DB_USER (kaspisa | kaspisa_app) -> KASPISA_DATABASE_URL
# Без этих переменных обёртка ничего не делает (docker-compose.prod.yml её не подключает).
# Концевые \r, \n и пробелы отрезаются: файл мог побывать в Блокноте. Значения в вывод не попадают.
set -eu

fail() {
    echo "secrets-env: $*" >&2
    exit 1
}

# read_trimmed ПУТЬ: печатает содержимое без концевых пробельных знаков.
read_trimmed() {
    value=$(cat "$1") || return 1
    printf '%s' "$value" | sed -e 's/[[:space:]]*$//'
}

if [ -n "${KASPISA_ENCRYPTION_KEY_FILE:-}" ]; then
    [ -s "$KASPISA_ENCRYPTION_KEY_FILE" ] || fail "нет файла ключа: $KASPISA_ENCRYPTION_KEY_FILE"
    key=$(read_trimmed "$KASPISA_ENCRYPTION_KEY_FILE") || fail "файл ключа не читается: $KASPISA_ENCRYPTION_KEY_FILE"
    [ -n "$key" ] || fail "файл ключа пуст: $KASPISA_ENCRYPTION_KEY_FILE"
    KASPISA_ENCRYPTION_KEY=$key
    export KASPISA_ENCRYPTION_KEY
    unset KASPISA_ENCRYPTION_KEY_FILE key
fi

if [ -n "${KASPISA_DB_PASSWORD_FILE:-}" ]; then
    [ -f "$KASPISA_DB_PASSWORD_FILE" ] || fail "нет файла пароля базы: $KASPISA_DB_PASSWORD_FILE"
    password=$(read_trimmed "$KASPISA_DB_PASSWORD_FILE") || fail "файл пароля базы не читается: $KASPISA_DB_PASSWORD_FILE"
    # Пароль вставляется в адрес: допустимы только строчные hex-цифры.
    case $password in
    '' | *[!0-9a-f]*) fail "файл пароля базы повреждён (ожидаются hex-цифры): $KASPISA_DB_PASSWORD_FILE" ;;
    esac
    case ${KASPISA_DB_USER:-} in
    kaspisa | kaspisa_app) ;;
    *) fail "KASPISA_DB_USER должен быть kaspisa или kaspisa_app" ;;
    esac
    KASPISA_DATABASE_URL="postgresql+asyncpg://$KASPISA_DB_USER:$password@db:5432/kaspisa"
    export KASPISA_DATABASE_URL
    unset KASPISA_DB_PASSWORD_FILE password
fi

exec "$@"
