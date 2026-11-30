#!/bin/bash
# Проверка здоровья сервиса db установки одним compose-файлом (ADR 0041).
# Вход ролью kaspisa по TCP с паролем из файла: временный сервер initdb слушает только сокет,
# поэтому db не станет здоровым до конца 10-roles.sql, а чужие секреты видны сразу.
# Пароль — из KASPISA_DB_OWNER_PASSWORD_FILE (та же переменная, что у db-entrypoint.sh), в аргументы не попадает.
set -euo pipefail

file=${KASPISA_DB_OWNER_PASSWORD_FILE:-/run/secrets/db_owner_password/db_owner_password}
reason="пароль из data/secrets не подходит к базе или инициализация базы оборвалась"

pw=""
if [ -f "$file" ]; then pw=$(cat "$file" || true); fi
while [[ $pw == *[$'\r\n \t'] ]]; do pw=${pw%?}; done
if ! [[ $pw =~ ^[0-9a-f]+$ ]]; then
    echo "вход ролью kaspisa не прошёл: файл пароля db_owner_password не читается или повреждён"
    exit 1
fi

if PGPASSWORD=$pw PGCONNECT_TIMEOUT=5 psql -X -w -h 127.0.0.1 -U kaspisa -d kaspisa -tAc 'select 1' >/dev/null 2>&1; then
    exit 0
fi
echo "вход ролью kaspisa не прошёл: $reason"
exit 1
