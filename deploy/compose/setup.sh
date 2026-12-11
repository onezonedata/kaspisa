#!/bin/bash
# Сервис setup установки одним compose-файлом (ADR 0041, проект этапа 26, раздел 2.6).
# Создаёт папки data, data/secrets, data/backups и четыре секрета: ключ шифрования и три пароля базы.
# В конце кладёт data/settings.env с KASPISA_DRY_RUN=true, если файла нет (существующий не трогает).
# Каждый секрет лежит в своей папке data/secrets/<имя>/<имя>: сервис подключает только свои папки.
# Входы: KASPISA_PROJECT_DIR (умолчание /project), KASPISA_PGDATA_DIR (умолчание /pgdata, только чтение).
# Значения секретов никогда не печатаются: ни в stdout, ни в сообщения об ошибках. Трассировки нет.
# Скрипт вызывается как `bash setup.sh`: бит исполнения не нужен.
set -euo pipefail
umask 077

PROJECT=${KASPISA_PROJECT_DIR:-/project}
PGDATA_DIR=${KASPISA_PGDATA_DIR:-/pgdata}
DATA=$PROJECT/data
SECRETS=$DATA/secrets
BACKUPS=$DATA/backups
CITIES=$DATA/cities
NAMES="encryption_key postgres_password db_owner_password db_app_password"
KEY_RE='^[0-9]{1,3}:[A-Za-z0-9+/]{43}=$'
HEX_RE='^[0-9a-f]{64}$'

fail() {
    echo "setup: $*" >&2
    exit 1
}

# Docker Desktop (macOS, Windows) распознаётся по ядру виртуальной машины.
kernel=$(uname -r 2>/dev/null || true)
case $kernel in
*linuxkit* | *microsoft* | *Microsoft*) DESKTOP=1 ;;
*) DESKTOP=0 ;;
esac
WARNED=0

# Сбой смены прав: на Docker Desktop права общих папок эмулируются, поэтому только предупреждение;
# на обычном Linux — отказ до записи секретов.
perm_fail() {
    if [ "$DESKTOP" = 1 ]; then
        if [ "$WARNED" = 0 ]; then
            echo "setup: предупреждение: не удалось сменить права или владельца ($1). На Docker Desktop права общих папок эмулируются; защита держится на правах вашей домашней папки." >&2
            WARNED=1
        fi
        return 0
    fi
    fail "не удалось сменить права или владельца ($1). $(secrets_state)"
}

# Что сказать про секреты в сообщении о сбое: до записи их нет, после — они уже лежат в папке.
secrets_state() {
    local n
    for n in $NAMES; do
        if [ -e "$SECRETS/$n/$n" ]; then
            echo "Секреты уже записаны в data/secrets, но права файлов не закрыты: не копируйте и не публикуйте папку data, исправьте права и повторите docker compose up -d."
            return 0
        fi
    done
    echo "Секреты не созданы."
}

mode_of() {
    stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"
}

OWNER=$(stat -c '%u:%g' "$PROJECT" 2>/dev/null || stat -f '%u:%g' "$PROJECT") ||
    fail "нет папки проекта: $PROJECT"

# set_perm РЕЖИМ ПУТЬ...: владелец папки проекта и режим.
set_perm() {
    local mode=$1
    shift
    chown "$OWNER" "$@" 2>/dev/null || perm_fail "chown"
    chmod "$mode" "$@" || perm_fail "chmod $mode"
}

apply_dir_perms() {
    local n d
    set_perm 700 "$DATA" "$SECRETS" "$BACKUPS"
    # Папку справочника читает api под другим UID: нужен 755, а не 700 от umask.
    set_perm 755 "$CITIES"
    for n in $NAMES; do
        set_perm 755 "$SECRETS/$n"
    done
    if [ "$DESKTOP" = 0 ]; then
        for d in "$DATA" "$SECRETS"; do
            [ "$(mode_of "$d")" = 700 ] ||
                fail "у папки $d режим не 700. $(secrets_state)"
        done
    fi
}

apply_file_perms() {
    local n
    for n in $NAMES; do
        if [ -f "$SECRETS/$n/$n" ]; then set_perm 644 "$SECRETS/$n/$n"; fi
    done
}

# valid_secret ИМЯ ПУТЬ: файл читается, концевые \r, \n, пробелы отрезаются, формат проверяется.
valid_secret() {
    local v
    [ -f "$2" ] || return 1
    v=$(cat "$2") || return 1
    while [[ $v == *[$'\r\n \t'] ]]; do v=${v%?}; done
    if [ "$1" = encryption_key ]; then
        [[ $v =~ $KEY_RE ]]
    else
        [[ $v =~ $HEX_RE ]]
    fi
}

new_value() {
    if [ "$1" = encryption_key ]; then
        printf '1:%s' "$(head -c 32 /dev/urandom | base64 | tr -d '\r\n')"
    else
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
    fi
}

# create_secret ИМЯ: запись во временный файл и закрепление через ln (без перезаписи).
create_secret() {
    local n=$1 dir target tmp
    dir=$SECRETS/$n
    target=$dir/$n
    tmp=$dir/.$n.tmp.$$
    printf '%s\n' "$(new_value "$n")" >"$tmp"
    if ln "$tmp" "$target" 2>/dev/null; then
        :
    elif [ ! -e "$target" ]; then
        # Жёсткие ссылки на общей папке могут не поддерживаться: запасной путь без перезаписи.
        mv -n "$tmp" "$target" 2>/dev/null || true
    fi
    rm -f "$tmp"
    # Файл мог появиться от второго одновременного setup: его проверяем как обычный.
    valid_secret "$n" "$target" || fail "файл data/secrets/$n/$n не удалось создать или он повреждён"
}

# create_settings: data/settings.env с выключенной записью цен, только если файла нет.
# Файл владельца не трогается никогда: ни содержимое, ни права.
create_settings() {
    local target=$DATA/settings.env tmp
    [ -e "$target" ] && return 0
    tmp=$DATA/.settings.env.tmp.$$
    cat >"$tmp" <<'EOF'
# Настройки kaspisa. После правки выполните в этой папке: docker compose up -d
# Запись цен в Kaspi: true — бот только считает цены (по умолчанию), false — отправляет их в Kaspi.
# Включать запись — решение владельца. Перед этим задайте у товаров минимальную и максимальную цену,
# затем переведите магазин в интерфейсе в режим «работает».
KASPISA_DRY_RUN=true
EOF
    if ! ln "$tmp" "$target" 2>/dev/null && [ ! -e "$target" ]; then
        mv -n "$tmp" "$target" 2>/dev/null || true
    fi
    rm -f "$tmp"
    [ -f "$target" ] || fail "файл data/settings.env не удалось создать"
    set_perm 600 "$target"
    echo "setup: создан data/settings.env (запись цен выключена)"
}

# create_cities: data/cities/cities.txt с начальным справочником, только если файла нет (ADR 0052).
# Файл владельца не трогается никогда: ни содержимое, ни права, ни mtime.
create_cities() {
    local target=$CITIES/cities.txt tmp
    [ -e "$target" ] && return 0
    tmp=$CITIES/.cities.txt.tmp.$$
    cat >"$tmp" <<'EOF'
# Города сверки для списка в настройках магазина: одна строка — один город, «код — название».
# Код — цифры из адреса Kaspi (?c=...). После правки выполните в папке kaspisa: docker compose restart api
710000000 — Астана
750000000 — Алматы
591010000 — Петропавловск
EOF
    if ! ln "$tmp" "$target" 2>/dev/null && [ ! -e "$target" ]; then
        mv -n "$tmp" "$target" 2>/dev/null || true
    fi
    rm -f "$tmp"
    [ -f "$target" ] || fail "файл data/cities/cities.txt не удалось создать"
    # umask 077 дал бы 600, и api (другой UID) не прочёл бы файл.
    set_perm 644 "$target"
    echo "setup: создан data/cities/cities.txt (справочник городов)"
}

mkdir -p "$DATA" "$SECRETS" "$BACKUPS" "$CITIES"
for n in $NAMES; do mkdir -p "$SECRETS/$n"; done
apply_dir_perms

# Остатки временных файлов оборванного запуска.
rm -f "$SECRETS"/*/.*.tmp "$SECRETS"/*/.*.tmp.* "$DATA"/.settings.env.tmp.* "$CITIES"/.cities.txt.tmp.*

DB_EXISTS=0
[ -e "$PGDATA_DIR/PG_VERSION" ] && DB_EXISTS=1

missing=""
corrupt=""
existing=0
for n in $NAMES; do
    f=$SECRETS/$n/$n
    if [ -e "$f" ]; then
        if valid_secret "$n" "$f"; then existing=$((existing + 1)); else corrupt="$corrupt $n"; fi
    else
        missing="$missing $n"
    fi
done

if [ -n "$corrupt" ]; then
    for n in $corrupt; do
        echo "setup: файл data/secrets/$n/$n повреждён. Если база ещё пустая (первый запуск), удалите файл и повторите docker compose up -d. Если нет — верните файл из своей копии папки data." >&2
    done
    exit 1
fi

if [ -n "$missing" ] && [ "$DB_EXISTS" = 1 ]; then
    echo "setup: база kaspisa уже есть, а секретов${missing} нет в папке data рядом с compose.yml. Если вы выполнили команду установки повторно внутри папки kaspisa, вернитесь в прежнюю папку (cd ..) и запускайте там. Иначе верните папку data/secrets из своей копии. Новые секреты не создаются: база перестала бы открываться, а доступы к магазинам — расшифровываться." >&2
    exit 1
fi

for n in $missing; do create_secret "$n"; done
apply_dir_perms
apply_file_perms
create_settings
create_cities

if [ -n "$missing" ]; then
    echo "setup: созданы секреты:${missing}"
fi
if [ "$DB_EXISTS" = 0 ] && [ "$existing" = 4 ]; then
    echo "setup: секреты найдены, база пустая (новый компьютер или сброс Docker). Если есть копия, восстановите её: docker compose run --rm restore ИМЯ.dump"
fi
echo "setup: готово"
