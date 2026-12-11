#!/usr/bin/env bash
# Справочник городов для установки через install.sh: data/cities/cities.txt (ADR 0052).
# Одноразовый сервис `cities` в docker-compose.prod.yml, запускается от root без сети и секретов.
# Файл создаётся, только если его нет; существующий не меняется (содержимое, права, mtime).
# Код выхода всегда 0: сбой справочника не должен останавливать api.
set -uo pipefail
umask 022

DATA=${KASPISA_DATA_DIR:-/data}
CITIES=$DATA/cities
OWNER="${KASPISA_UID:-0}:${KASPISA_GID:-0}"
TARGET=$CITIES/cities.txt

warn() {
    echo "cities: предупреждение: $1. Список городов будет пустым, сервис работает." >&2
}

if ! mkdir -p "$CITIES"; then
    warn "не удалось создать $CITIES"
    exit 0
fi
# На Docker Desktop права общих папок эмулируются: сбой не ошибка.
chown "$OWNER" "$DATA" "$CITIES" 2>/dev/null || warn "не удалось сменить владельца $CITIES"
chmod 755 "$CITIES" 2>/dev/null || warn "не удалось выставить права папки $CITIES"

rm -f "$CITIES"/.cities.txt.tmp.*

if [ -e "$TARGET" ] || [ -L "$TARGET" ]; then
    exit 0
fi

TMP=$CITIES/.cities.txt.tmp.$$
if ! cat >"$TMP" <<'EOF'
# Города сверки для списка в настройках магазина: одна строка — один город, «код — название».
# Код — цифры из адреса Kaspi (?c=...). После правки выполните в папке kaspisa: docker compose -f docker-compose.prod.yml restart api
710000000 — Астана
750000000 — Алматы
591010000 — Петропавловск
EOF
then
    rm -f "$TMP"
    warn "не удалось записать справочник"
    exit 0
fi
# Права ставятся до закрепления: после него имя уже может указывать на чужой файл.
chown "$OWNER" "$TMP" 2>/dev/null || warn "не удалось сменить владельца файла"
chmod 644 "$TMP" 2>/dev/null || warn "не удалось выставить права файла"

if ! ln "$TMP" "$TARGET" 2>/dev/null && [ ! -e "$TARGET" ]; then
    mv -n "$TMP" "$TARGET" 2>/dev/null || true
fi
rm -f "$TMP"

if [ -f "$TARGET" ]; then
    echo "cities: создан data/cities/cities.txt (справочник городов)"
else
    warn "файл data/cities/cities.txt не удалось создать"
fi
exit 0
