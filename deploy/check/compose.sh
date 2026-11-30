#!/bin/bash
# Приёмка этапа 26, Т48-Т52: установка одним compose.yml на настоящем docker (не входит в `make test`).
# Запуск: S26_WORK=<папка ВНЕ репозитория> bash deploy/check/compose.sh
# Необязательно: S26_PROJECT (умолчание kaspisa-stage26-check), S26_PORT (3026), S26_SKIP_BUILD=1
# (образы уже собраны), S26_KEEP=1 (ничего не удалять в конце).
# Образы собираются локально с префиксом kaspisa-s26 и метками v0.0.1, v0.0.2 и не публикуются.
# Проект compose свой (-p): чужие контейнеры, тома и сети (в том числе kaspisa-prod, kaspisa-local)
# не затрагиваются. Содержимое секретов не читается и не печатается: только существование,
# непустота, права и хеши для сравнения. `docker compose config` и `docker inspect` не вызываются.
# shellcheck disable=SC2034  # S9_* читает common.sh
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=common.sh
source ./common.sh

die() {
    echo "compose.sh: $*" >&2
    exit 2
}

WORK=${S26_WORK:-}
[ -n "$WORK" ] || die "задайте S26_WORK: папку вне репозитория для проверки"
case $WORK in
"$S9_ROOT" | "$S9_ROOT"/*) die "S26_WORK не должна лежать внутри репозитория" ;;
esac
PROJECT=${S26_PROJECT:-kaspisa-stage26-check}
case $PROJECT in
kaspisa | kaspisa-prod | kaspisa-local | kaspisa-dev) die "имя проекта $PROJECT занято установкой: задайте другое" ;;
esac
PORT=${S26_PORT:-3026}
case $PORT in 3000 | 5432 | 6379) die "порт $PORT занят: задайте другой" ;; esac
PREFIX=kaspisa-s26
V1=v0.0.1
V2=v0.0.2
V3=v0.0.3
INST=$WORK/inst
LOGS=$WORK/logs
SERVICES="db redis api worker web backup"
SECRETS="encryption_key postgres_password db_owner_password db_app_password"
mkdir -p "$INST" "$LOGS"

dc() { (cd "$INST" && docker compose -p "$PROJECT" "$@"); }

cleanup() {
    if [ -n "${S26_KEEP:-}" ]; then
        s9_say "S26_KEEP: проект $PROJECT и папка $WORK оставлены"
        return 0
    fi
    if [ -f "$INST/compose.yml" ]; then
        dc down -v --remove-orphans >/dev/null 2>&1 || true
    fi
    # Файлы data созданы контейнером (на Linux — от владельца, но под root они могут быть чужими).
    if docker image inspect "$PREFIX/kaspisa-db:$V1" >/dev/null 2>&1; then
        docker run --rm --entrypoint rm -v "$WORK:/d" "$PREFIX/kaspisa-db:$V1" -rf /d/inst/data >/dev/null 2>&1 || true
    fi
    rm -rf "$INST" # журналы в $LOGS остаются: в них нет секретов
    local img v
    for img in backend web db; do
        for v in "$V1" "$V2" "$V3"; do docker image rm "$PREFIX/kaspisa-$img:$v" >/dev/null 2>&1 || true; done
    done
}
trap cleanup EXIT

# ---- помощники ----
sha() { shasum -a 256 "$1" 2>/dev/null || sha256sum "$1"; }
stat_fp() { stat -c '%i %Y %s' "$1" 2>/dev/null || stat -f '%i %m %z' "$1"; }
# Отпечаток четырёх секретов: хеш, inode, mtime, размер. Содержимое не печатается.
fingerprint() {
    local n f
    for n in $SECRETS; do
        f=$INST/data/secrets/$n/$n
        printf '%s %s %s\n' "$(sha "$f" | cut -d' ' -f1)" "$(stat_fp "$f")" "$n"
    done
}
render() { bash "$S9_ROOT/deploy/compose/render.sh" "$1" "$PREFIX" "$PORT" >"$INST/compose.yml"; }
# shellcheck disable=SC2086  # SERVICES - список слов
up_all() { dc up -d --pull never --wait --wait-timeout 300 $SERVICES; }
running() { dc ps -q --status running "$1" | wc -l | tr -d ' '; }
dump_count() { find "$INST/data/backups" -maxdepth 1 -name "$1-*.dump" | wc -l | tr -d ' '; }
http_code() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$@" || true; }

pass=$(s9_rand_hex | head -c 24)
api_post() { # ПУТЬ ПОЧТА -> код ответа
    http_code -X POST -H 'X-Requested-With: kaspisa' -H 'Content-Type: application/json' \
        -d "$(printf '{"email":"%s","password":"%s"}' "$2" "$pass")" "http://127.0.0.1:$PORT$1"
}
sql() { dc exec -T db psql -U kaspisa -d kaspisa -Atc "$1"; }
table_hashes() {
    local t
    for t in $(sql "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"); do
        printf '%s %s\n' "$t" "$(sql "SELECT md5(coalesce(string_agg(x::text, E'\\n' ORDER BY x::text), '')) FROM public.\"$t\" x")"
    done
}
stable_hashes() { # хеши при остановленном worker (он пишет в базу)
    dc stop worker >/dev/null 2>&1
    table_hashes
}
logs_have() { # СЕРВИС ТЕКСТ: журнал сервиса содержит строку
    local out
    out=$(dc logs --no-color "$1" 2>/dev/null) || true
    grep -qF -- "$2" <<<"$out"
}
wait_code() { # КОД ПУТЬ СЕКУНДЫ: ждёт ответа web на GET
    local want=$1 path=$2 left=$3
    while [ "$left" -gt 0 ]; do
        [ "$(http_code "http://127.0.0.1:$PORT$path")" = "$want" ] && return 0
        sleep 1
        left=$((left - 1))
    done
    return 1
}
ok_if() { # ОПИСАНИЕ КОМАНДА...
    local what=$1
    shift
    if "$@"; then s9_ok "$what"; else s9_bad "$what"; fi
}
login_after_reset() { # ПРЕФИКС: вход A после разрыва соединений api с базой
    local codes="" code i
    for i in 1 2 3 4; do
        code=$(api_post /api/auth/login a@example.test)
        codes="$codes $code"
        [ "$code" = 200 ] && break
        sleep 1
    done
    codes=${codes# }
    case $codes in
    200) s9_ok "$1: вход A после разрыва соединений проходит с первого раза" ;;
    *200)
        s9_bad "$1: первый запрос после разрыва соединений api с базой не прошёл (коды: $codes)"
        dc logs --no-color api >"$LOGS/api-after-reset.log" 2>&1 || true
        ;;
    *) s9_bad "$1: вход A не восстановился (коды: $codes)" ;;
    esac
}
restore_run() { # ИМЯ [АРГУМЕНТЫ]: код возврата restore; вывод в журнал
    local rc=0
    dc run -T --rm restore "$@" >"$LOGS/restore.log" 2>&1 || rc=$?
    echo "$rc"
}

# ---- Т48: сборка образов и чистая установка ----
if [ -z "${S26_SKIP_BUILD:-}" ]; then
    s9_say "== сборка образов (журналы в $LOGS)"
    docker build -q -t "$PREFIX/kaspisa-backend:$V1" "$S9_ROOT/backend" >"$LOGS/build-backend.log" 2>&1 || die "сборка backend не удалась"
    docker build -q -t "$PREFIX/kaspisa-web:$V1" "$S9_ROOT/frontend" >"$LOGS/build-web.log" 2>&1 || die "сборка web не удалась"
    docker build -q -f "$S9_ROOT/deploy/db.Dockerfile" -t "$PREFIX/kaspisa-db:$V1" "$S9_ROOT/deploy" >"$LOGS/build-db.log" 2>&1 || die "сборка db не удалась"
fi
for img in backend web db; do
    docker tag "$PREFIX/kaspisa-$img:$V1" "$PREFIX/kaspisa-$img:$V2"
    docker tag "$PREFIX/kaspisa-$img:$V1" "$PREFIX/kaspisa-$img:$V3"
done

s9_say "== Т48: чистая установка"
render "$V1"
rc=0
up_all >"$LOGS/up1.log" 2>&1 || rc=$?
s9_eq "Т48: up -d --wait проходит" 0 "$rc"
if [ "$rc" != 0 ]; then
    dc logs --no-color >"$LOGS/logs-fail.log" 2>&1 || true
    s9_say "журнал контейнеров: $LOGS/logs-fail.log"
    s9_finish || exit 1
fi
for svc in $SERVICES; do s9_eq "Т48: $svc работает" 1 "$(running "$svc")"; done
for n in $SECRETS; do ok_if "Т48: секрет $n есть и не пуст" test -s "$INST/data/secrets/$n/$n"; done
if [ "$(uname -s)" = Linux ]; then
    s9_eq "Т48: data 700" 700 "$(stat_mode "$INST/data")"
    s9_eq "Т48: data/secrets 700" 700 "$(stat_mode "$INST/data/secrets")"
    s9_eq "Т48: data/backups 700" 700 "$(stat_mode "$INST/data/backups")"
    s9_eq "Т48: владелец data — пользователь" "$(id -u)" "$(stat_uid "$INST/data")"
    s9_eq "Т48: файл секрета 644" 644 "$(stat_mode "$INST/data/secrets/encryption_key/encryption_key")"
else
    s9_say "info: права data=$(stat_mode "$INST/data") secrets=$(stat_mode "$INST/data/secrets") (на Docker Desktop только для сведения)"
fi
s9_eq "Т48: /login отвечает 200" 200 "$(http_code "http://127.0.0.1:$PORT/login")"
s9_eq "Т48: /api/auth/me без входа — 401" 401 "$(http_code "http://127.0.0.1:$PORT/api/auth/me")"
s9_eq "Т48: копии перед миграцией на пустой базе нет" 0 "$(dump_count update)"
s9_eq "Т48: метка версии" "$V1" "$(cat "$INST/data/backups/.version")"

# ---- Т49: повторный up ----
s9_say "== Т49: повторный up"
fp1=$(fingerprint)
rc=0
up_all >"$LOGS/up2.log" 2>&1 || rc=$?
s9_eq "Т49: повторный up проходит" 0 "$rc"
s9_eq "Т49: секреты не изменились (хеш, inode, mtime, размер)" "$fp1" "$(fingerprint)"
s9_eq "Т49: копии перед миграцией нет" 0 "$(dump_count update)"

# ---- данные для следующих проверок ----
s9_eq "регистрация A" 201 "$(api_post /api/auth/register a@example.test)"

# ---- способ установки (ADR 0041); показа ключа в интерфейсе нет (ADR 0042) ----
s9_say "== Т48: способ установки"
jar=$INST/cookies.txt # сессия A; лежит в папке установки и удаляется вместе с ней
s9_eq "вход A с cookie" 200 "$(http_code -c "$jar" -X POST -H 'X-Requested-With: kaspisa' -H 'Content-Type: application/json' \
    -d "$(printf '{"email":"%s","password":"%s"}' a@example.test "$pass")" "http://127.0.0.1:$PORT/api/auth/login")"
version_body=$(curl -s --max-time 10 -b "$jar" "http://127.0.0.1:$PORT/api/version" || true)
case $version_body in
*'"install_method":"compose"'*) s9_ok "Т48: /api/version отдаёт install_method=compose" ;;
*) s9_bad "Т48: /api/version не отдал install_method=compose" ;;
esac
dc stop worker >/dev/null 2>&1
tid=$(sql "SELECT tenant_id FROM app_user WHERE email='a@example.test'")
dc exec -T api sh docker/secrets-env.sh python - "$tid" <"$S9_ROOT/deploy/check/seed_shop.py" >/dev/null
s9_eq "магазин A создан" 1 "$(sql "SELECT count(*) FROM shop")"
dc start worker >/dev/null 2>&1

# ---- Т50: обновление ----
s9_say "== Т50: смена версии"
# (а) старая команда без stop. Что compose делает со старыми api и worker, зависит от его версии:
# проверяется результат, а не порядок. Живой прогон показал, что compose 5.x пересоздаёт (то есть
# останавливает) старые контейнеры до запуска db, и миграция идёт без старых соединений.
render "$V2"
rc=0
up_all >"$LOGS/up-update-a.log" 2>&1 || rc=$?
s9_eq "Т50а: up без stop проходит" 0 "$rc"
s9_eq "Т50а: появилась одна копия update" 1 "$(dump_count update)"
s9_eq "Т50а: метка версии новая" "$V2" "$(cat "$INST/data/backups/.version")"
s9_eq "Т50а: api на новом образе" "$PREFIX/kaspisa-backend:$V2" "$(dc ps --format '{{.Image}}' api)"
for svc in $SERVICES; do s9_eq "Т50а: $svc работает" 1 "$(running "$svc")"; done
# (б) команда из документа: stop api worker, затем up (следующая версия).
render "$V3"
dc stop api worker >/dev/null 2>&1
rc=0
up_all >"$LOGS/up-update-b.log" 2>&1 || rc=$?
s9_eq "Т50б: stop api worker, затем up проходит" 0 "$rc"
s9_eq "Т50б: вторая копия update" 2 "$(dump_count update)"
s9_eq "Т50б: метка версии новая" "$V3" "$(cat "$INST/data/backups/.version")"
for svc in $SERVICES; do s9_eq "Т50б: $svc работает" 1 "$(running "$svc")"; done
# (в) тот же файл ещё раз: новой копии нет.
rc=0
up_all >"$LOGS/up-update-c.log" 2>&1 || rc=$?
s9_eq "Т50в: второй up проходит" 0 "$rc"
s9_eq "Т50в: новой копии нет" 2 "$(dump_count update)"
s9_eq "Т50: секреты не изменились" "$fp1" "$(fingerprint)"
# (г) защита pre-migrate на настоящей базе: живое соединение kaspisa_app и новая версия.
dc exec -d -T db psql -U kaspisa_app -d kaspisa -c 'select pg_sleep(60)' >/dev/null 2>&1
sleep 2
rc=0
dc run -T --rm -e KASPISA_VERSION=v9.9.9 pre-migrate >"$LOGS/pre-migrate-guard.log" 2>&1 || rc=$?
s9_eq "Т50г: pre-migrate при живом соединении kaspisa_app отказывает" 1 "$rc"
ok_if "Т50г: названа команда docker compose stop api worker" \
    grep -q 'docker compose stop api worker' "$LOGS/pre-migrate-guard.log"
s9_eq "Т50г: копии не прибавилось" 2 "$(dump_count update)"
s9_eq "Т50г: метка версии прежняя" "$V3" "$(cat "$INST/data/backups/.version")"

# ---- Т51: восстановление ----
s9_say "== Т51: восстановление"
dc stop worker >/dev/null 2>&1
dc exec -T backup bash /opt/kaspisa/deploy/compose/as-owner.sh bash /opt/kaspisa/deploy/backup.sh manual >"$LOGS/manual.log" 2>&1 ||
    s9_bad "Т51: ручная копия"
dump=$(find "$INST/data/backups" -maxdepth 1 -name 'manual-*.dump' | sort | tail -n 1)
dumpname=$(basename "$dump")
[ -n "$dump" ] || die "ручной копии нет"
if [ "$(uname -s)" = Linux ]; then s9_eq "Т51: права копии 600" 600 "$(stat_mode "$dump")"; fi
dump_hashes=$(table_hashes)
# Регистрация после первого пользователя закрыта (ADR 0027): состояние после копии - второй магазин.
dc exec -T api sh docker/secrets-env.sh python - "$tid" <"$S9_ROOT/deploy/check/seed_shop.py" >/dev/null
s9_eq "второй магазин создан после копии" 2 "$(sql "SELECT count(*) FROM shop")"

printf 'garbage' >"$INST/data/backups/daily-20200101T000000Z.dump"
s9_eq "Т51: оборванный файл — код 1" 1 "$(restore_run daily-20200101T000000Z.dump --yes)"
rm -f "$INST/data/backups/daily-20200101T000000Z.dump"
s9_eq "Т51: плохое имя — код 2" 2 "$(restore_run ../x.dump --yes)"
s9_eq "Т51: после отказов база не тронута (2 магазина)" 2 "$(sql "SELECT count(*) FROM shop")"
s9_eq "Т51: после отказов вход A проходит" 200 "$(api_post /api/auth/login a@example.test)"
dc stop worker >/dev/null 2>&1

s9_eq "Т51: restore проходит" 0 "$(restore_run "$dumpname" --yes)"
ok_if "Т51: restore печатает «Готово»" grep -q 'Готово' "$LOGS/restore.log"
# Восстановление — одна команда, без restart: api сам заменяет оборванные соединения пула
# (pool_pre_ping). Первый запрос api к базе после restore — вход в login_after_reset ниже.
s9_eq "Т51: хеши всех таблиц равны копии" "$dump_hashes" "$(stable_hashes)"
login_after_reset "Т51"
s9_eq "Т51: остался один магазин" 1 "$(sql "SELECT count(*) FROM shop")"
s9_eq "Т51: страховочная копия restore-* снята" 1 "$(dump_count restore)"
state_hashes=$(stable_hashes)
dc start worker >/dev/null 2>&1

# ---- Т52: сбросы ----
s9_say "== Т52: сбросы"
dc down >/dev/null 2>&1
rc=0
up_all >"$LOGS/up-down.log" 2>&1 || rc=$?
s9_eq "Т52: down без -v и up проходят" 0 "$rc"
s9_eq "Т52: данные на месте после down и up" "$state_hashes" "$(stable_hashes)"
s9_eq "Т52: секреты не изменились" "$fp1" "$(fingerprint)"

dc down >/dev/null 2>&1
docker volume rm "${PROJECT}_redisdata" >/dev/null 2>&1 || s9_bad "Т52: том redisdata не найден"
rc=0
up_all >"$LOGS/up-redis.log" 2>&1 || rc=$?
s9_eq "Т52: без тома redisdata up проходит" 0 "$rc"
s9_eq "Т52: секреты не изменились после сброса redis" "$fp1" "$(fingerprint)"
ok_if "Т52: копии на месте" test "$(dump_count manual)" = 1

dc down >/dev/null 2>&1
docker volume rm "${PROJECT}_pgdata" >/dev/null 2>&1 || s9_bad "Т52: том pgdata не найден"
rc=0
up_all >"$LOGS/up-pgdata.log" 2>&1 || rc=$?
s9_eq "Т52: без тома pgdata up проходит (пустая база)" 0 "$rc"
ok_if "Т52: setup сообщил о пустой базе и копии" logs_have setup 'база пустая'
s9_eq "Т52: секреты не изменились после сброса pgdata" "$fp1" "$(fingerprint)"
s9_eq "Т52: база пуста" 0 "$(sql "SELECT count(*) FROM app_user")"
s9_eq "Т52: restore в пустую базу проходит" 0 "$(restore_run "$dumpname" --yes)"
s9_eq "Т52: worker работает после restore без перезапуска" 1 "$(running worker)"
s9_eq "Т52: данные вернулись из копии" "$dump_hashes" "$(stable_hashes)"
login_after_reset "Т52"
dc start worker >/dev/null 2>&1

dc down >/dev/null 2>&1
mv "$INST/data/secrets" "$INST/data/secrets.off"
rc=0
up_all >"$LOGS/up-nosecrets.log" 2>&1 || rc=$?
if [ "$rc" != 0 ]; then s9_ok "Т52: pgdata есть, секретов нет — up отказал"; else s9_bad "Т52: up прошёл без секретов"; fi
s9_eq "Т52: новых секретов не создано" 0 "$(find "$INST/data/secrets" -type f 2>/dev/null | wc -l | tr -d ' ')"
dc down >/dev/null 2>&1
rm -rf "$INST/data/secrets"
mv "$INST/data/secrets.off" "$INST/data/secrets"
rc=0
up_all >"$LOGS/up-restored.log" 2>&1 || rc=$?
s9_eq "Т52: секреты возвращены, up проходит" 0 "$rc"
s9_eq "Т52: секреты прежние" "$fp1" "$(fingerprint)"

s9_finish
