#!/bin/bash
# Сборка compose.yml выпуска из шаблона (ADR 0041): подставляет версию, префикс образов и порт web.
#   render.sh ВЕРСИЯ [ПРЕФИКС [ПОРТ]]   готовый файл — в stdout
# ВЕРСИЯ вида v1.2.3; ПРЕФИКС по умолчанию — официальный реестр из lib.sh; ПОРТ по умолчанию 3000
# (другой порт нужен только приёмке deploy/check). Шаблон: KASPISA_COMPOSE_TEMPLATE (для тестов).
# Скрипт запускается в репозитории, а не в образе: образ kaspisa-db его не использует.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=../lib.sh
source "$HERE/../lib.sh"

die() {
    echo "render.sh: $*" >&2
    exit 1
}

if [ $# -lt 1 ] || [ $# -gt 3 ]; then
    echo "использование: render.sh ВЕРСИЯ [ПРЕФИКС [ПОРТ]]" >&2
    exit 2
fi

version=$1
prefix=${2-$KASPISA_REGISTRY_PREFIX}
port=${3-3000}
template=${KASPISA_COMPOSE_TEMPLATE:-$HERE/compose.template.yml}

[[ $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "версия должна быть вида v1.2.3"
[[ $prefix =~ $KASPISA_PREFIX_RE ]] || die "недопустимый префикс образов"
[[ $port =~ ^[0-9]{1,5}$ ]] && [ "$((10#$port))" -ge 1 ] && [ "$((10#$port))" -le 65535 ] ||
    die "порт должен быть числом от 1 до 65535"
[ -f "$template" ] || die "нет шаблона: $template"

content=$(cat "$template")
content=${content//@VERSION@/$version}
content=${content//@PREFIX@/$prefix}
content=${content//@PORT@/$((10#$port))}

if [[ $content =~ @[A-Za-z_]+@ ]]; then
    die "в шаблоне осталась неподставленная метка ${BASH_REMATCH[0]}"
fi
printf '%s\n' "$content"
