#!/bin/bash
# Запуск команды под владельцем каталога копий (ADR 0041): сервисы backup, pre-migrate, restore.
# Копии пишет процесс с UID владельца папки kaspisa, поэтому файлы читаются без sudo.
#   as-owner.sh КОМАНДА...
# Пароль: KASPISA_PGPASSWORD_FILE -> PGPASSWORD (только строчные hex-цифры, значение не печатается).
# Каталог копий: KASPISA_BACKUP_DIR (умолчание /backups).
set -euo pipefail

DIR=${KASPISA_BACKUP_DIR:-/backups}

fail() {
    echo "as-owner: $*" >&2
    exit 1
}

[ $# -gt 0 ] || fail "нужна команда"

if [ -n "${KASPISA_PGPASSWORD_FILE:-}" ]; then
    [ -f "$KASPISA_PGPASSWORD_FILE" ] || fail "нет файла пароля: $KASPISA_PGPASSWORD_FILE"
    pw=$(cat "$KASPISA_PGPASSWORD_FILE") || fail "файл пароля не читается: $KASPISA_PGPASSWORD_FILE"
    while [[ $pw == *[$'\r\n \t'] ]]; do pw=${pw%?}; done
    [[ $pw =~ ^[0-9a-f]+$ ]] || fail "файл пароля повреждён: $KASPISA_PGPASSWORD_FILE"
    export PGPASSWORD=$pw
    unset KASPISA_PGPASSWORD_FILE
fi

owner=$(stat -c '%u:%g' "$DIR" 2>/dev/null || stat -f '%u:%g' "$DIR") || fail "нет каталога копий: $DIR"
exec gosu "$owner" "$@"
