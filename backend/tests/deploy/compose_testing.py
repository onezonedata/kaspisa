"""Помощники тестов скриптов установки через compose-файл (этап 26): окружение, заглушки."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path

from deploy_testing import REPO, write_stub

COMPOSE_DIR = REPO / "deploy" / "compose"
SETUP_SH = COMPOSE_DIR / "setup.sh"
DB_ENTRYPOINT_SH = COMPOSE_DIR / "db-entrypoint.sh"
DB_HEALTH_SH = COMPOSE_DIR / "db-health.sh"
AS_OWNER_SH = COMPOSE_DIR / "as-owner.sh"
PRE_MIGRATE_SH = COMPOSE_DIR / "pre-migrate.sh"
RESTORE_SH = COMPOSE_DIR / "restore.sh"
SECRETS_ENV_SH = REPO / "backend" / "docker" / "secrets-env.sh"

BASH = shutil.which("bash") or "bash"
SH = shutil.which("sh") or "sh"

# Выдуманные значения нужного формата. Это не настоящие секреты.
KEY = "7:" + base64.b64encode(bytes(range(32))).decode()
KEY_OTHER = "9:" + base64.b64encode(bytes(range(32, 64))).decode()
HEX_A = "ab" * 32
HEX_B = "cd" * 32

# Заглушка flock: в macOS его нет. Пропускает параметры и выполняет команду.
FLOCK = """\
while [ $# -gt 0 ]; do
    case "$1" in
    -n) shift ;;
    -w | -E) shift 2 ;;
    *) break ;;
    esac
done
shift
exec "$@"
"""


def base_env(stubs: Path | None = None, /, **extra: str) -> dict[str, str]:
    """Чистое окружение: только PATH (заглушки первыми) и явные переменные."""
    path = os.environ["PATH"]
    if stubs is not None:
        path = f"{stubs}{os.pathsep}{path}"
    return {"PATH": path, **extra}


def run(
    argv: list[str], env: Mapping[str, str], *, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Запуск без терминала: stdin закрыт, результат не зависит от места запуска pytest."""
    return subprocess.run(  # noqa: S603
        argv,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        input=stdin,
        stdin=None if stdin is not None else subprocess.DEVNULL,
    )


def assert_no_secrets(done: subprocess.CompletedProcess[str], values: Iterable[str]) -> None:
    """Т23: ни одно значение секрета не попало в stdout и stderr."""
    out = done.stdout + done.stderr
    for value in values:
        if value:
            assert value not in out


def make_stubs(root: Path) -> Path:
    stubs = root / "stubs"
    stubs.mkdir(exist_ok=True)
    return stubs


def write_flock(stubs: Path) -> None:
    write_stub(stubs, "flock", FLOCK)


def log_lines(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []
