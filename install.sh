#!/bin/bash
# Установка kaspisa: создаёт .env (права 600) с ключом шифрования и паролями базы, собирает или
# скачивает образы и поднимает сервисы. Секретов не печатает: ключ показывает `make show-key`.
#   bash install.sh [local|tunnel|public] [--build]
# По умолчанию новая установка скачивает готовые образы выпуска из ghcr.io/onezonedata; --build
# (для разработчиков) собирает их на месте. Для существующей установки .env не меняется.
# Для public нужны KASPISA_DOMAIN и KASPISA_CADDY_TLS (e-mail для Let's Encrypt или internal):
# из окружения или вопросом в терминале. Повторный запуск .env не трогает.
# Переменные KASPISA_* из оболочки в compose не попадают: значения берутся только из .env.
# Только для проверок: COMPOSE_PROJECT_NAME, KASPISA_WEB_PORT, KASPISA_EDGE_SUBNET,
# KASPISA_HTTP_PORT, KASPISA_HTTPS_PORT из окружения попадают в .env.
set -euo pipefail
umask 077
# Трассировка (set -x) запрещена: она напечатала бы секреты.

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT"
# shellcheck source=deploy/lib.sh
source "$ROOT/deploy/lib.sh"

TMP_ENV=""
cleanup() {
    if [ -n "$TMP_ENV" ]; then rm -f "$TMP_ENV"; fi
    kaspisa_lock_release
}
trap cleanup EXIT

die() {
    echo "install.sh: $*" >&2
    exit 1
}

# Блокировка берётся до любого вызова docker.
kaspisa_lock_acquire "$ROOT" install.sh || exit 1

if ! docker compose version >/dev/null 2>&1; then
    die "не найден docker compose. Windows: запустите Docker Desktop и включите интеграцию WSL для Ubuntu (Settings, Resources, WSL integration); macOS: установите и запустите Docker Desktop; Linux на своём компьютере: установите Docker Engine с плагином compose по https://docs.docker.com/engine/install/; затем повторите команду. Docker внутри WSL ставить не нужно. Только на сервере Ubuntu/Debian: sudo bash deploy/prepare-server.sh"
fi
# `compose version` проходит и без доступа к демону: проверяем его до создания .env.
if ! docker info >/dev/null 2>&1; then
    die "нет доступа к демону docker: Docker не запущен или нет прав. Откройте Docker Desktop (Windows, macOS) и дождитесь Engine running, либо запустите службу docker (Linux: sudo systemctl start docker) и повторите. В Linux при запущенной службе добавьте себя в группу docker (sudo usermod -aG docker \$USER, затем войдите заново); через sudo запускать не нужно: копии получили бы владельца root"
fi

# В public закрытие регистрации держится на порте web только на 127.0.0.1. В Docker Engine до 28.0
# соседи по сегменту сети могли достучаться до такого порта (moby #45610), поэтому нужна версия 28+.
# Версию не удалось прочитать — предупреждаем и продолжаем.
check_docker_version() {
    local mode=$1 ver major
    [ "$mode" = public ] || return 0
    ver=$(docker version --format '{{.Server.Version}}' 2>/dev/null || true)
    major=${ver%%.*}
    if [[ $major =~ ^[0-9]+$ ]]; then
        if [ "$major" -lt 28 ]; then
            die "для режима public нужен Docker Engine 28 или новее (сейчас $ver): обновите Docker"
        fi
    else
        echo "install.sh: не удалось определить версию Docker; для режима public нужна 28 или новее." >&2
    fi
}

REGISTRY_PREFIX=$KASPISA_REGISTRY_PREFIX
CLONE_URL=https://github.com/onezonedata/kaspisa
RELEASE_RE='^v[0-9]+\.[0-9]+\.[0-9]+$'

# Разбор аргументов: режим и необязательный --build в любом порядке, не больше двух.
build=""
requested=""
if [ "$#" -gt 2 ]; then die "лишний параметр. Использование: bash install.sh local|tunnel|public [--build]"; fi
for arg in "$@"; do
    case "$arg" in
    --build)
        [ -z "$build" ] || die "лишний параметр: --build указан дважды"
        build=1
        ;;
    --*) die "неизвестный параметр: $arg (допустим только --build)" ;;
    *)
        [ -z "$requested" ] || die "лишний параметр: $arg (режим уже указан: $requested)"
        requested=$arg
        ;;
    esac
done

interactive=""
if [ -t 0 ]; then interactive=1; fi

# Метки выпуска на HEAD по шаблону vX.Y.Z, высшая первой.
head_release_tags() {
    git tag --points-at HEAD --sort=-v:refname | grep -E "$RELEASE_RE" || true
}

# Выбор метки для новой установки в режиме реестра: результат в переменной version.
# Проверки идут до любых изменений: git есть, папка — клон kaspisa, отслеживаемые файлы не тронуты.
# Метка на HEAD берётся как есть; иначе файлы переключаются на последнюю метку выпуска (сеть не нужна).
require_git_clone() {
    local top gitmsg
    command -v git >/dev/null 2>&1 ||
        die "не найден git. Поставьте git и скачайте kaspisa командой: git clone $CLONE_URL (для разработчиков: --build)"
    if ! top=$(git rev-parse --show-toplevel 2>/dev/null) || [ "$top" != "$(pwd -P)" ]; then
        gitmsg=$(git rev-parse --show-toplevel 2>&1 >/dev/null | head -n 1 || true)
        if [ -f .env ]; then
            # Установка уже есть: «скачайте заново» стёрло бы .env с ключом шифрования.
            die "эта папка не git-клон kaspisa${gitmsg:+ ($gitmsg)}, но установка в ней уже есть. Папку и .env не удаляйте: в .env ключ шифрования, без него копии базы не открыть. Сначала сохраните ключ и копию базы (docs/deploy.md, разделы 4 и 5), затем обратитесь к автору через Issues на GitHub. Новую установку поверх не делайте"
        fi
        die "эта папка не git-клон kaspisa${gitmsg:+ ($gitmsg)}. Скачайте kaspisa заново командой: git clone $CLONE_URL"
    fi
}

select_release() {
    local latest
    require_git_clone
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        die "изменены файлы проекта. Посмотрите список: git status. Верните файлы как были или скачайте kaspisa заново в другую папку. Для разработчиков — установка с --build"
    fi
    version=$(head_release_tags | head -n 1)
    if [ -z "$version" ]; then
        latest=$(git tag --list 'v*' --sort=-v:refname | grep -E "$RELEASE_RE" | head -n 1 || true)
        [ -n "$latest" ] ||
            die "в папке нет ни одного выпуска (метки vX.Y.Z). Скачайте kaspisa заново из официального репозитория командой: git clone $CLONE_URL (для разработчиков: --build)"
        echo "Переключаю файлы на выпуск $latest (для своих правок кода: установка с --build)."
        git checkout -q --detach "refs/tags/$latest" ||
            die "не удалось переключить файлы на выпуск $latest. Скачайте kaspisa заново командой: git clone $CLONE_URL"
        version=$latest
    fi
}

# Файловая система должна хранить права: иначе .env с ключами окажется открытым для всех.
check_fs_permissions() {
    local probe=$ROOT/.env.tmp.$$ listing ok=1
    : >"$probe"
    chmod 600 "$probe"
    listing=$(ls -ld "$probe")
    rm -f "$probe"
    [ "${listing:0:10}" = "-rw-------" ] || ok=""
    chmod 700 "$ROOT/backups"
    listing=$(ls -ld "$ROOT/backups")
    [ "${listing:0:10}" = "drwx------" ] || ok=""
    [ -n "$ok" ] ||
        die "эта папка не хранит права доступа (обычно это /mnt/c в WSL), а .env с ключами должен быть закрыт от других. Скачайте kaspisa в домашнюю папку Ubuntu: cd ~, затем git clone $CLONE_URL"
}

reject_line_breaks() {
    case "$2" in
    *$'\n'* | *$'\r'*) die "значение $1 содержит перевод строки: так в .env попала бы лишняя строка. Задайте значение одной строкой" ;;
    esac
}

pulled=""
fresh=""
if [ -f .env ]; then
    mode=$(kaspisa_env_get .env COMPOSE_PROFILES)
    if [ -n "$requested" ] && [ "$requested" != "$mode" ]; then
        die "режим уже выбран: $mode (в .env). Чтобы сменить, измените COMPOSE_PROFILES вручную"
    fi
    prefix=$(kaspisa_env_get .env KASPISA_IMAGE_PREFIX)
    version=$(kaspisa_env_get .env KASPISA_VERSION)
    if [ -n "$build" ] && [ -n "$prefix" ]; then
        die "установка скачивает готовые образы; --build — только для новой установки"
    fi
    check_docker_version "$mode"
    if [ -n "$prefix" ]; then
        [[ $prefix =~ $KASPISA_PREFIX_RE ]] || die "неверное значение KASPISA_IMAGE_PREFIX в .env"
        [[ $version =~ $RELEASE_RE ]] || die "неверное значение KASPISA_VERSION в .env (нужна метка вида vX.Y.Z)"
        if warning=$(kaspisa_foreign_prefix_message "$prefix"); then echo "install.sh: $warning" >&2; fi
        require_git_clone
        head_tags=$(head_release_tags)
        if ! grep -qxF "$version" <<<"$head_tags"; then
            die "файлы проекта и образы не совпадают: в .env версия $version, а файлы другой версии. Обновитесь: bash update.sh <нужная версия>, или верните файлы: git checkout $version"
        fi
    fi
    echo ".env уже существует, режим $mode: секреты не меняются."
else
    mode=$requested
    if [ -z "$mode" ]; then
        [ -n "$interactive" ] || die "укажите режим: bash install.sh local|tunnel|public"
        read -r -p "Режим установки (local, tunnel, public) [tunnel]: " mode
        mode=${mode:-tunnel}
    fi
    case "$mode" in
    local | tunnel | public) ;;
    *) die "неизвестный режим: $mode (нужен local, tunnel или public)" ;;
    esac
    check_docker_version "$mode"
    domain=""
    tls=""
    if [ "$mode" = public ]; then
        domain=${KASPISA_DOMAIN:-}
        tls=${KASPISA_CADDY_TLS:-}
        if [ -z "$domain" ] && [ -n "$interactive" ]; then read -r -p "Домен (например, kaspisa.example.com): " domain; fi
        if [ -z "$tls" ] && [ -n "$interactive" ]; then read -r -p "E-mail для Let's Encrypt (или internal): " tls; fi
        [ -n "$domain" ] && [ -n "$tls" ] || die "для public нужны KASPISA_DOMAIN и KASPISA_CADDY_TLS"
        reject_line_breaks KASPISA_DOMAIN "$domain"
        reject_line_breaks KASPISA_CADDY_TLS "$tls"
    fi
    # Значения из окружения попадают в .env построчно: перевод строки добавил бы чужую строку.
    for name in COMPOSE_PROJECT_NAME KASPISA_WEB_PORT KASPISA_EDGE_SUBNET KASPISA_HTTP_PORT KASPISA_HTTPS_PORT; do
        reject_line_breaks "$name" "${!name:-}"
    done

    # Права проверяются до появления секретов в файлах (в обоих режимах).
    check_fs_permissions
    if [ -n "$build" ]; then
        # Сборка на месте (для разработчиков): версия из git describe, префикс пуст.
        prefix=""
        version=$(git describe --tags --always 2>/dev/null || echo dev)
    else
        prefix=$REGISTRY_PREFIX
        select_release
        # Образы kaspisa скачиваются до записи .env: при сбое не остаётся ничего, повтор чистый.
        echo "Скачиваю образы kaspisa $version из $prefix (несколько минут)..."
        kaspisa_pull_release_images "$prefix" "$version" ||
            die "образы не скачались из $prefix. Проверьте интернет и повторите: bash install.sh $mode (для разработчиков: --build)"
        pulled=1
    fi

    # Секреты живут только в переменных оболочки и попадают в файл перенаправлением.
    key="1:$(head -c 32 /dev/urandom | base64 | tr -d '\n')"
    pg_password=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
    owner_password=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
    app_password=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
    cookie_secure=false
    if [ "$mode" = public ]; then cookie_secure=true; fi

    TMP_ENV=$ROOT/.env.tmp.$$
    {
        if [ -n "${COMPOSE_PROJECT_NAME:-}" ]; then printf 'COMPOSE_PROJECT_NAME=%s\n' "$COMPOSE_PROJECT_NAME"; fi
        printf 'COMPOSE_PROFILES=%s\n' "$mode"
        printf 'KASPISA_VERSION=%s\n' "$version"
        printf 'KASPISA_IMAGE_PREFIX=%s\n' "$prefix"
        printf 'KASPISA_DRY_RUN=true\n'
        printf 'KASPISA_COOKIE_SECURE=%s\n' "$cookie_secure"
        printf 'KASPISA_ENCRYPTION_KEY=%s\n' "$key"
        printf 'KASPISA_ENCRYPTION_OLD_KEYS=\n'
        printf 'POSTGRES_PASSWORD=%s\n' "$pg_password"
        printf 'KASPISA_DB_OWNER_PASSWORD=%s\n' "$owner_password"
        printf 'KASPISA_DB_APP_PASSWORD=%s\n' "$app_password"
        printf 'KASPISA_WEB_PORT=%s\n' "${KASPISA_WEB_PORT:-3000}"
        printf 'KASPISA_UID=%s\n' "$(id -u)"
        printf 'KASPISA_GID=%s\n' "$(id -g)"
        printf 'KASPISA_UPDATE_REPO=onezonedata/kaspisa\n'
        printf 'KASPISA_EDGE_SUBNET=%s\n' "${KASPISA_EDGE_SUBNET:-172.29.247.0/29}"
        if [ -n "${KASPISA_HTTP_PORT:-}" ]; then printf 'KASPISA_HTTP_PORT=%s\n' "$KASPISA_HTTP_PORT"; fi
        if [ -n "${KASPISA_HTTPS_PORT:-}" ]; then printf 'KASPISA_HTTPS_PORT=%s\n' "$KASPISA_HTTPS_PORT"; fi
        if [ "$mode" = public ]; then
            printf 'KASPISA_DOMAIN=%s\n' "$domain"
            printf 'KASPISA_CADDY_TLS=%s\n' "$tls"
        fi
    } >"$TMP_ENV"
    chmod 600 "$TMP_ENV"
    mv "$TMP_ENV" .env
    TMP_ENV=""
    unset key pg_password owner_password app_password
    echo "Создан .env (права 600), режим $mode."
    fresh=1
fi

if [ -z "$prefix" ]; then
    echo "Собираю образы (первый раз это несколько минут)..."
    kaspisa_compose build
else
    # Образы kaspisa при новой установке уже скачаны; при повторе — только недостающие (без сети).
    if [ -z "$pulled" ]; then
        kaspisa_pull_release_images "$prefix" "$version" missing ||
            die "образы не скачались из $prefix. Проверьте интернет и повторите: bash install.sh $mode"
    fi
    kaspisa_compose pull --policy missing ||
        die "образы postgres, redis и caddy не скачались (Docker Hub ограничивает число скачиваний без входа: подождите). Проверьте интернет и повторите: bash install.sh $mode"
fi
kaspisa_check_edge_subnet .env || exit 1
echo "Запускаю сервисы..."
kaspisa_compose up -d --no-build --wait --wait-timeout 300

port=$(kaspisa_env_get .env KASPISA_WEB_PORT)
port=${port:-3000}
echo
# Повторный запуск (.env уже был) — это «Запустить»: без регистрации и напоминания о ключе.
if [ -z "$fresh" ]; then
    echo "kaspisa запущена."
    case "$mode" in
    local) echo "Откройте http://localhost:$port" ;;
    tunnel)
        echo "Интерфейс слушает только 127.0.0.1:$port на этом сервере:"
        echo "  ssh -L $port:127.0.0.1:$port <сервер>   затем http://localhost:$port"
        ;;
    public) echo "Интерфейс: https://$(kaspisa_env_get .env KASPISA_DOMAIN)" ;;
    esac
    exit 0
fi
echo "kaspisa установлена."
case "$mode" in
local)
    echo "Откройте http://localhost:$port и зарегистрируйтесь."
    ;;
tunnel)
    echo "Интерфейс слушает только 127.0.0.1:$port на этом сервере. Два способа открыть его:"
    echo "  ssh -L $port:127.0.0.1:$port <сервер>   затем http://localhost:$port"
    echo "  tailscale serve --bg $port              затем адрес *.ts.net из вывода команды"
    ;;
public)
    domain=$(kaspisa_env_get .env KASPISA_DOMAIN)
    echo "Интерфейс: https://$domain"
    echo "Регистрация снаружи закрыта. Первую учётную запись заведите через петлю сервера:"
    echo "  ssh -L 3000:127.0.0.1:$port <сервер>   затем http://localhost:3000/register"
    ;;
esac
echo
echo "Сохраните ключ шифрования отдельно от копий (менеджер паролей). Ключ не нужен для работы,"
echo "только для восстановления: без него копия базы не вернёт доступы к магазинам."
echo "Покажите его в своём терминале на этом компьютере (из любой папки):"
echo "  cd $ROOT && make show-key"
