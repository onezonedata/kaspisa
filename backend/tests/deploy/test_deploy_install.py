"""Т29–Т34, Т57: `install.sh`, `make show-key`, блокировка `backups/.lock.d`.

Скрипты запускаются во временной копии репозитория с заглушкой `docker` в PATH (пишет argv в файл).
Значения секретов в сообщения проверок не попадают: сравнения сводятся к булевым флагам.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from deploy_testing import REPO, write_stub

from kaspisa.security.keys import SecuritySettings, load_keyring

HEX64 = re.compile(r"^[0-9a-f]{64}$")
COPIED = [
    ".gitignore",
    "install.sh",
    "update.sh",
    "Makefile",
    "docker-compose.prod.yml",
    "deploy/lib.sh",
    "deploy/restore.sh",
    "backend/pyproject.toml",
]
SECRET_NAMES = [
    "KASPISA_ENCRYPTION_KEY",
    "POSTGRES_PASSWORD",
    "KASPISA_DB_OWNER_PASSWORD",
    "KASPISA_DB_APP_PASSWORD",
]
MAKE = shutil.which("make")
GIT = shutil.which("git")

pytestmark = pytest.mark.skipif(GIT is None, reason="нужен git")


def _clean_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "KASPISA_"))}
    # Переменные внешнего make: вложенный GNU Make 4.3 иначе печатает «Entering directory».
    for name in ("MAKELEVEL", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
        env.pop(name, None)
    env["PATH"] = f"{tmp_path / 'bin'}{os.pathsep}{env['PATH']}"
    env.update(
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_SYSTEM="/dev/null",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.test",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.test",
        DOCKER_ARGV=str(tmp_path / "docker-argv.txt"),
    )
    env.update(extra or {})
    return env


# Ответ заглушки на `compose ps --status running --services`: по строке на запущенный сервис.
RUNNING_SERVICES = (
    'case "$*" in *"ps --status running --services"*)\n'
    '  for s in ${DOCKER_RUNNING-backup}; do printf "%s\\n" "$s"; done ;;\nesac\n'
)


def write_docker_stub(bindir: Path, fail_on: str | None = None) -> None:
    """Заглушка docker: пишет argv в файл; `image ls -q` печатает `$DOCKER_IMAGES`.

    `ps --status running --services` печатает `$DOCKER_RUNNING` (по умолчанию `backup`).
    `fail_on` — шаблон оболочки (glob) для строки аргументов: совпало — код 1.
    """
    body = 'printf "%s\\n" "$*" >> "$DOCKER_ARGV"\n'
    body += 'case "$*" in "image ls -q "*)\n'
    body += '  if [ -n "${DOCKER_IMAGES:-}" ]; then printf "%s\\n" "$DOCKER_IMAGES"; fi ;;\nesac\n'
    body += RUNNING_SERVICES
    if fail_on is not None:
        body += f'case "$*" in {fail_on}) exit 1 ;; esac\n'
    body += "exit 0\n"
    write_stub(bindir, "docker", body)


def git_cmd(root: Path, *args: str) -> str:
    assert GIT is not None
    done = subprocess.run(  # noqa: S603
        [GIT, *args],
        cwd=root,
        env=_clean_env(root.parent),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit(root: Path, tag: str | None = None) -> None:
    """Пустой коммит, при `tag` — с меткой."""
    git_cmd(root, "commit", "-q", "--allow-empty", "-m", "next", "--no-gpg-sign")
    if tag:
        git_cmd(root, "tag", tag)


def argv_lines(tmp_path: Path) -> list[str]:
    path = tmp_path / "docker-argv.txt"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def forget_argv(tmp_path: Path) -> None:
    (tmp_path / "docker-argv.txt").unlink(missing_ok=True)


def env_hash(root: Path) -> str:
    return hashlib.sha256((root / ".env").read_bytes()).hexdigest()


def has_word(lines: list[str], word: str) -> bool:
    return any(word in line.split() for line in lines)


GHCR = "ghcr.io/onezonedata"


def make_project(tmp_path: Path, name: str = "p") -> Path:
    """Временная копия нужных файлов, git с одним коммитом и меткой v0.1.0, заглушка docker."""
    root = tmp_path / name
    root.mkdir()
    for rel in COPIED:
        src = REPO / rel
        if src.exists():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, root / rel)
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    write_docker_stub(bindir)
    assert GIT is not None
    env = _clean_env(tmp_path)
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["commit", "-q", "-m", "init", "--no-gpg-sign"],
        ["tag", "v0.1.0"],
    ):
        subprocess.run([GIT, *args], cwd=root, env=env, check=True, capture_output=True)  # noqa: S603
    return root


def run_script(
    root: Path,
    args: list[str],
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Запуск скрипта без терминала (stdin — /dev/null) в очищенном окружении."""
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(  # noqa: S603
        [bash, *args],
        cwd=root,
        env=_clean_env(root.parent, extra_env),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def read_env(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in (root / ".env").read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        result[name] = value
    return result


def secret_values(env: dict[str, str]) -> list[str]:
    return [env[name] for name in SECRET_NAMES]


def leaks(text: str, values: list[str]) -> bool:
    """Есть ли в тексте значение секрета или любая его подстрока длиной 12."""
    for value in values:
        for candidate in [value, value.removeprefix("1:")]:
            if candidate in text:
                return True
            if any(candidate[i : i + 12] in text for i in range(len(candidate) - 11)):
                return True
    return False


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_install_creates_env_with_keys(tmp_path: Path) -> None:
    """Т29: `.env` 600, строки режима, ключ в формате связки, три разных пароля, backups 700."""
    root = make_project(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    assert mode_of(root / ".env") == 0o600
    env = read_env(root)
    assert env["COMPOSE_PROFILES"] == "tunnel"
    assert env["KASPISA_DRY_RUN"] == "true"
    assert env["KASPISA_COOKIE_SECURE"] == "false"
    assert env["KASPISA_UPDATE_REPO"] == "onezonedata/kaspisa"
    assert env["KASPISA_IMAGE_PREFIX"] == GHCR
    assert env["KASPISA_VERSION"] == "v0.1.0"
    assert env["KASPISA_EDGE_SUBNET"] == "172.29.247.0/29"
    assert env["KASPISA_WEB_PORT"] == "3000"
    assert env["KASPISA_UID"] == str(os.getuid())
    assert env["KASPISA_GID"] == str(os.getgid())
    ring = load_keyring(SecuritySettings(encryption_key=env["KASPISA_ENCRYPTION_KEY"]))
    assert ring.primary_id == 1
    assert len(ring.key(1)) == 32
    passwords = [env[n] for n in SECRET_NAMES[1:]]
    assert all(HEX64.match(p) for p in passwords), "пароль не 64 hex-символа"
    assert len(set(passwords)) == 3, "пароли совпадают"
    assert mode_of(root / "backups") == 0o700
    assert not list(root.glob(".env.tmp*"))


def test_install_prints_no_secrets(tmp_path: Path) -> None:
    """Т30: ни вывод, ни аргументы docker не содержат ключа и паролей (и их подстрок)."""
    root = make_project(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    argv = (tmp_path / "docker-argv.txt").read_text(encoding="utf-8")
    assert argv, "docker не вызывался"
    values = secret_values(read_env(root))
    assert not leaks(done.stdout + done.stderr + argv, values), "секрет в выводе или argv docker"


def test_install_is_idempotent(tmp_path: Path) -> None:
    """Т31: повторный запуск не меняет `.env`; другой режим — код 1."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    before = hashlib.sha256((root / ".env").read_bytes()).hexdigest()
    again = run_script(root, ["install.sh", "tunnel"])
    assert again.returncode == 0, again.stderr
    assert "уже существует" in again.stdout + again.stderr
    assert hashlib.sha256((root / ".env").read_bytes()).hexdigest() == before
    assert mode_of(root / ".env") == 0o600
    other = run_script(root, ["install.sh", "public"])
    assert other.returncode == 1
    assert hashlib.sha256((root / ".env").read_bytes()).hexdigest() == before


def test_install_rerun_says_started_not_installed(tmp_path: Path) -> None:
    """Повторный запуск — «kaspisa запущена», без регистрации и напоминания о ключе."""
    root = make_project(tmp_path)
    first = run_script(root, ["install.sh", "local"])
    assert first.returncode == 0, first.stderr
    assert "kaspisa установлена." in first.stdout
    assert "зарегистрируйтесь" in first.stdout
    assert "make show-key" in first.stdout
    again = run_script(root, ["install.sh", "local"])
    assert again.returncode == 0, again.stderr
    assert "kaspisa запущена." in again.stdout
    assert "http://localhost:3000" in again.stdout
    assert "установлена" not in again.stdout
    assert "зарегистрируйтесь" not in again.stdout
    assert "make show-key" not in again.stdout


def test_install_generates_unique_secrets(tmp_path: Path) -> None:
    """Т32: две установки не делят ни ключ, ни пароли."""
    first = make_project(tmp_path, "a")
    second = make_project(tmp_path, "b")
    assert run_script(first, ["install.sh", "tunnel"]).returncode == 0
    assert run_script(second, ["install.sh", "tunnel"]).returncode == 0
    a, b = secret_values(read_env(first)), secret_values(read_env(second))
    assert not any(x == y for x in a for y in b), "секреты двух установок совпали"


def test_install_public_and_bad_arguments(tmp_path: Path) -> None:
    """Т33: `public` берёт домен из окружения; неверные вызовы не оставляют `.env`."""
    ok = make_project(tmp_path, "ok")
    done = run_script(
        ok,
        ["install.sh", "public"],
        {"KASPISA_DOMAIN": "kaspisa.test", "KASPISA_CADDY_TLS": "internal"},
    )
    assert done.returncode == 0, done.stderr
    env = read_env(ok)
    assert env["COMPOSE_PROFILES"] == "public"
    assert env["KASPISA_COOKIE_SECURE"] == "true"
    assert env["KASPISA_DOMAIN"] == "kaspisa.test"
    assert env["KASPISA_CADDY_TLS"] == "internal"
    assert env["KASPISA_IMAGE_PREFIX"] == GHCR

    for name, args in [
        ("nodomain", ["install.sh", "public"]),
        ("unknown", ["install.sh", "foo"]),
        ("noarg", ["install.sh"]),
    ]:
        root = make_project(tmp_path, name)
        failed = run_script(root, args)
        assert failed.returncode == 1, name
        assert not (root / ".env").exists(), name
        assert not list(root.glob(".env.tmp*")), name
        assert not (root / "backups" / ".lock.d").exists(), name


@pytest.mark.skipif(MAKE is None, reason="нужен make")
def test_make_show_key_prints_only_key(tmp_path: Path) -> None:
    """Т34: `make show-key` печатает ровно значение ключа и перевод строки (ключ одноразовый)."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    key = read_env(root)["KASPISA_ENCRYPTION_KEY"]
    assert MAKE is not None
    done = subprocess.run(  # noqa: S603
        [MAKE, "show-key"],
        cwd=root,
        env=_clean_env(tmp_path),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    exact = done.stdout == key + "\n"
    assert done.returncode == 0
    assert exact, "вывод show-key не равен ключу"


def test_clean_env_drops_make_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Окружение вложенного make чистое: GNU Make 4.3 при MAKELEVEL печатает «Entering directory».

    Тест pytest, запущенный из `make test`, наследует эти переменные; на macOS (Make 3.81)
    сбой Т34 не воспроизводится, поэтому проверяется само окружение.
    """
    for name in ("MAKELEVEL", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
        monkeypatch.setenv(name, "1")
    env = _clean_env(tmp_path)
    assert not {"MAKELEVEL", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"} & env.keys()


LOCKED = [
    pytest.param(["install.sh", "tunnel"], id="install"),
    pytest.param(["update.sh", "v0.1.0"], id="update"),
    pytest.param(["deploy/restore.sh", "--yes", "backups/x.dump"], id="restore"),
]


@pytest.mark.parametrize("args", LOCKED)
def test_lock_blocks_scripts(tmp_path: Path, args: list[str]) -> None:
    """Т57: занятая блокировка — код 1, ни одного вызова docker, `.env` нет, блокировка цела."""
    root = make_project(tmp_path)
    lock = root / "backups" / ".lock.d"
    lock.mkdir(parents=True)
    (lock / "pid").write_text("99999 other.sh\n", encoding="utf-8")
    done = run_script(root, args)
    assert done.returncode == 1
    assert "уже выполняется" in done.stderr
    assert not (tmp_path / "docker-argv.txt").exists(), "docker вызван при занятой блокировке"
    assert not (root / ".env").exists()
    assert (lock / "pid").exists()


def test_lock_released_after_install(tmp_path: Path) -> None:
    """Т57: без блокировки установка проходит и снимает свою блокировку."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    assert not (root / "backups" / ".lock.d").exists()


def test_install_pulls_release_images_by_default(tmp_path: Path) -> None:
    """Т2: без флага образы скачиваются (`docker pull`, затем `compose pull`), сборки нет."""
    root = make_project(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    lines = argv_lines(tmp_path)
    backend = f"pull {GHCR}/kaspisa-backend:v0.1.0"
    web = f"pull {GHCR}/kaspisa-web:v0.1.0"
    assert backend in lines and web in lines
    assert "compose -f docker-compose.prod.yml pull --policy missing" in lines
    assert not has_word(lines, "build"), "образы собраны на месте"
    up = next(i for i, line in enumerate(lines) if " up " in f" {line} ")
    assert lines.index(backend) < up and lines.index(web) < up


@pytest.mark.parametrize(
    "args",
    [["tunnel", "--build"], ["--build", "tunnel"], ["tunnel", "--build", "+commit"]],
)
def test_install_build_flag_builds_locally(tmp_path: Path, args: list[str]) -> None:
    """Т3: `--build` собирает образы на месте, префикс пуст; порядок аргументов любой."""
    root = make_project(tmp_path)
    after_tag = "+commit" in args
    if after_tag:
        commit(root)
    head_before = git_cmd(root, "rev-parse", "HEAD")
    done = run_script(root, ["install.sh", *[a for a in args if a != "+commit"]])
    assert done.returncode == 0, done.stderr
    env = read_env(root)
    assert env["KASPISA_IMAGE_PREFIX"] == ""
    if after_tag:
        assert re.fullmatch(r"v0\.1\.0-1-g[0-9a-f]+", env["KASPISA_VERSION"])
    else:
        assert env["KASPISA_VERSION"] == "v0.1.0"
    lines = argv_lines(tmp_path)
    assert has_word(lines, "build")
    assert not has_word(lines, "pull")
    assert git_cmd(root, "rev-parse", "HEAD") == head_before


def test_install_rerun_on_build_install_keeps_env(tmp_path: Path) -> None:
    """Т4: установка в режиме сборки при повторе без флага остаётся в сборке, `.env` прежний."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel", "--build"]).returncode == 0
    before = env_hash(root)
    commit(root)
    forget_argv(tmp_path)
    again = run_script(root, ["install.sh", "tunnel"])
    assert again.returncode == 0, again.stderr
    assert env_hash(root) == before
    lines = argv_lines(tmp_path)
    assert has_word(lines, "build")
    assert not has_word(lines, "pull")


def test_install_build_flag_rejected_on_registry_install(tmp_path: Path) -> None:
    """Т5: `--build` при `.env` с префиксом реестра — код 1, `.env` и docker не тронуты."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    before = env_hash(root)
    forget_argv(tmp_path)
    done = run_script(root, ["install.sh", "tunnel", "--build"])
    assert done.returncode == 1
    assert "--build" in done.stderr
    assert env_hash(root) == before
    lines = argv_lines(tmp_path)
    for word in ("build", "pull", "up"):
        assert not has_word(lines, word), word


def test_install_switches_to_latest_release(tmp_path: Path) -> None:
    """Т6: HEAD не на метке — при чистом дереве файлы переключаются на последнюю метку."""
    root = make_project(tmp_path)
    commit(root, "v0.2.0")
    release_head = git_cmd(root, "rev-parse", "HEAD")
    commit(root)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    assert "v0.2.0" in done.stdout
    assert git_cmd(root, "rev-parse", "HEAD") == release_head
    assert (
        subprocess.run(  # noqa: S603
            [GIT or "git", "symbolic-ref", "-q", "HEAD"],
            cwd=root,
            env=_clean_env(tmp_path),
            capture_output=True,
            check=False,
        ).returncode
        == 1
    ), "HEAD не отделён"
    assert read_env(root)["KASPISA_VERSION"] == "v0.2.0"
    assert f"pull {GHCR}/kaspisa-backend:v0.2.0" in argv_lines(tmp_path)


def test_install_keeps_head_on_release_tag(tmp_path: Path) -> None:
    """Т6: HEAD уже на метке выпуска — выбор владельца уважается, переключения нет."""
    root = make_project(tmp_path)
    commit(root, "v0.2.0")
    git_cmd(root, "checkout", "-q", "v0.1.0")
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    assert read_env(root)["KASPISA_VERSION"] == "v0.1.0"
    assert git_cmd(root, "describe", "--tags", "--exact-match") == "v0.1.0"


@pytest.mark.parametrize(
    ("extra_tags", "expected"),
    [(["v0.1.0-rc1"], "v0.1.0"), (["v0.1.1"], "v0.1.1")],
)
def test_install_picks_release_tag_among_several(
    tmp_path: Path, extra_tags: list[str], expected: str
) -> None:
    """Т7: на HEAD несколько меток — берётся высшая по шаблону `vX.Y.Z`, без переключения."""
    root = make_project(tmp_path)
    for tag in extra_tags:
        git_cmd(root, "tag", tag)
    head_before = git_cmd(root, "rev-parse", "HEAD")
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 0, done.stderr
    assert read_env(root)["KASPISA_VERSION"] == expected
    assert git_cmd(root, "rev-parse", "HEAD") == head_before


def _systools_without_git(tmp_path: Path) -> str:
    """PATH с заглушками и системными утилитами, но без git."""
    tools_dir = tmp_path / "systools"
    tools_dir.mkdir()
    for name in ("bash", "date", "sed", "tail", "mkdir", "rm", "cat", "dirname", "env", "chmod",
                 "mv", "sleep", "kill", "ls", "head", "tr", "id", "uname", "mktemp", "stat",
                 "cut", "grep", "awk", "touch", "cp", "ln", "basename", "readlink", "sort",
                 "wc", "base64", "od"):  # fmt: skip
        found = shutil.which(name)
        if found:
            (tools_dir / name).symlink_to(found)
    return f"{tmp_path / 'bin'}{os.pathsep}{tools_dir}"


@pytest.mark.parametrize(
    ("kind", "needle"),
    [
        ("no-tags", "нет ни одного выпуска"),
        ("rc-only", "нет ни одного выпуска"),
        ("no-git-dir", "не git-клон"),
        ("nested", "не git-клон"),
        ("no-git-tool", "не найден git"),
    ],
)
def test_install_refuses_without_release(tmp_path: Path, kind: str, needle: str) -> None:
    """Т8: нет выпуска, нет клона или нет git — понятная ошибка, ничего не создано."""
    root = make_project(tmp_path)
    extra: dict[str, str] = {}
    if kind == "no-tags":
        git_cmd(root, "tag", "-d", "v0.1.0")
    elif kind == "rc-only":
        git_cmd(root, "tag", "-d", "v0.1.0")
        git_cmd(root, "tag", "v0.1.0-rc1")
    elif kind == "no-git-dir":
        shutil.rmtree(root / ".git")
        extra["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
    elif kind == "nested":
        shutil.rmtree(root / ".git")
        git_cmd(tmp_path, "init", "-q")
        git_cmd(tmp_path, "commit", "-q", "--allow-empty", "-m", "outer", "--no-gpg-sign")
        git_cmd(tmp_path, "tag", "v9.9.9")
    else:
        extra["PATH"] = _systools_without_git(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"], extra)
    assert done.returncode == 1, done.stdout + done.stderr
    assert needle in done.stderr
    assert "git clone" in done.stderr
    assert "v9.9.9" not in done.stdout + done.stderr + argv_lines_text(tmp_path)
    assert not (root / ".env").exists()
    assert not list(root.glob(".env.tmp*"))
    assert not (root / "backups" / ".lock.d").exists()
    lines = argv_lines(tmp_path)
    for word in ("pull", "build", "up"):
        assert not has_word(lines, word), word


def argv_lines_text(tmp_path: Path) -> str:
    return "\n".join(argv_lines(tmp_path))


def test_install_dirty_tree(tmp_path: Path) -> None:
    """Т9: правка отслеживаемого файла — отказ без флага; `--build` и неотслеживаемые не мешают."""
    root = make_project(tmp_path, "dirty")
    head_before = git_cmd(root, "rev-parse", "HEAD")
    with (root / "Makefile").open("a", encoding="utf-8") as handle:
        handle.write("# правка владельца\n")
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    assert "изменены файлы" in done.stderr and "git status" in done.stderr
    assert "checkout --" not in done.stderr
    assert not (root / ".env").exists()
    assert git_cmd(root, "rev-parse", "HEAD") == head_before
    built = run_script(root, ["install.sh", "tunnel", "--build"])
    assert built.returncode == 0, built.stderr

    clean = make_project(tmp_path, "untracked")
    (clean / "notes.txt").write_text("заметка\n", encoding="utf-8")
    ok = run_script(clean, ["install.sh", "tunnel"])
    assert ok.returncode == 0, ok.stderr


def test_install_kaspisa_pull_failure_leaves_nothing(tmp_path: Path) -> None:
    """Т10: образ kaspisa не скачался — ни `.env`, ни блокировки; повтор и `--build` работают."""
    root = make_project(tmp_path)
    write_docker_stub(tmp_path / "bin", f'"pull {GHCR}/kaspisa-web:v0.1.0"')
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    for needle in ("не скачались", GHCR, "bash install.sh"):
        assert needle in done.stderr, needle
    assert not (root / ".env").exists()
    assert not list(root.glob(".env.tmp*"))
    assert not (root / "backups" / ".lock.d").exists()
    lines = argv_lines(tmp_path)
    assert not has_word(lines, "up") and not has_word(lines, "build")

    write_docker_stub(tmp_path / "bin")
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    assert (root / ".env").exists()

    other = make_project(tmp_path, "other")
    write_docker_stub(tmp_path / "bin", f'"pull {GHCR}/kaspisa-web:v0.1.0"')
    assert run_script(other, ["install.sh", "tunnel"]).returncode == 1
    built = run_script(other, ["install.sh", "tunnel", "--build"])
    assert built.returncode == 0, built.stderr
    assert read_env(other)["KASPISA_IMAGE_PREFIX"] == ""


def test_install_compose_pull_failure_keeps_env(tmp_path: Path) -> None:
    """Т11: сбой `compose pull` (postgres, redis, caddy) оставляет `.env`; повтор продолжает."""
    root = make_project(tmp_path)
    write_docker_stub(tmp_path / "bin", '"compose "*" pull "*')
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    assert "Docker Hub" in done.stderr
    assert mode_of(root / ".env") == 0o600
    assert read_env(root)["KASPISA_IMAGE_PREFIX"] == GHCR
    assert not has_word(argv_lines(tmp_path), "up")
    assert not leaks(
        done.stdout + done.stderr + argv_lines_text(tmp_path), secret_values(read_env(root))
    )
    before = env_hash(root)
    write_docker_stub(tmp_path / "bin")
    again = run_script(root, ["install.sh", "tunnel"])
    assert again.returncode == 0, again.stderr
    assert env_hash(root) == before


@pytest.mark.parametrize("extra", [[], ["--build"]])
def test_install_refuses_when_permissions_not_kept(tmp_path: Path, extra: list[str]) -> None:
    """Т12: файловая система не хранит права — отказ до появления секретов."""
    root = make_project(tmp_path)
    real_chmod = shutil.which("chmod")
    assert real_chmod is not None
    # Каталоги не трогаем (иначе тест не смог бы убрать за собой): ломаются права файлов.
    body = (
        'for last in "$@"; do :; done\n'
        f'if [ -d "$last" ]; then exec {real_chmod} "$@"; fi\n'
        f'exec {real_chmod} 666 "$last"\n'
    )
    write_stub(tmp_path / "bin", "chmod", body)
    done = run_script(root, ["install.sh", "tunnel", *extra])
    assert done.returncode == 1, done.stdout + done.stderr
    assert "права" in done.stderr and "cd ~" in done.stderr
    assert not (root / ".env").exists()
    assert not list(root.glob(".env.tmp*"))
    assert not has_word(argv_lines(tmp_path), "pull")
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not rel.startswith(".git/") and rel not in COPIED:
            assert b"KASPISA_ENCRYPTION_KEY=" not in path.read_bytes(), rel


@pytest.mark.parametrize(
    "args",
    [["tunnel", "--force"], ["tunnel", "local"], ["--build", "--build", "tunnel"]],
)
def test_install_rejects_unknown_and_extra_arguments(tmp_path: Path, args: list[str]) -> None:
    """Т13: неизвестный и лишний параметр — код 1, `.env` нет, блокировка снята."""
    root = make_project(tmp_path)
    done = run_script(root, ["install.sh", *args])
    assert done.returncode == 1
    assert not (root / ".env").exists()
    assert not (root / "backups" / ".lock.d").exists()


def test_install_rerun_offline_uses_local_images(tmp_path: Path) -> None:
    """Т15: повтор без сети — образы уже есть локально, скачивание не вызывается."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    before = env_hash(root)
    forget_argv(tmp_path)
    write_docker_stub(tmp_path / "bin", '"pull ghcr.io/"*')
    again = run_script(root, ["install.sh", "tunnel"], {"DOCKER_IMAGES": "sha256:stub"})
    assert again.returncode == 0, again.stderr
    lines = argv_lines(tmp_path)
    assert not any(line.startswith("pull ") for line in lines)
    assert has_word(lines, "up")
    assert env_hash(root) == before


def test_install_pull_names_match_compose_images(tmp_path: Path) -> None:
    """Т16: имена образов в `docker pull` равны `image:` сервисов backend и web в compose."""
    text = (REPO / "docker-compose.prod.yml").read_text(encoding="utf-8")
    templates = re.findall(
        r"^\s+image: (\$\{KASPISA_IMAGE_PREFIX:-local\}/kaspisa-(?:backend|web)"
        r":\$\{KASPISA_VERSION:\?\})$",
        text,
        re.MULTILINE,
    )
    assert len(templates) == 2
    expected = {
        t.replace("${KASPISA_IMAGE_PREFIX:-local}", GHCR).replace("${KASPISA_VERSION:?}", "v0.1.0")
        for t in templates
    }
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    pull_lines = [line for line in argv_lines(tmp_path) if line.startswith("pull ")]
    pulled = {line.removeprefix("pull ") for line in pull_lines}
    assert pulled == expected


def test_install_rerun_refuses_files_of_other_version(tmp_path: Path) -> None:
    """Т17: файлы не той версии, что в `.env` — отказ с двумя выходами, `.env` и docker целы."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    before = env_hash(root)
    commit(root)
    forget_argv(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    for needle in ("не совпадают", "v0.1.0", "bash update.sh"):
        assert needle in done.stderr, needle
    assert env_hash(root) == before
    lines = argv_lines(tmp_path)
    assert not has_word(lines, "pull") and not has_word(lines, "up")


def test_install_rerun_rejects_bad_prefix(tmp_path: Path) -> None:
    """Т18: префикс образов в `.env` неверного формата — код 1, скачивания нет."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    name = "KASPISA_IMAGE_PREFIX="
    fixed = [name + "-oops" if x.startswith(name) else x for x in lines]
    (root / ".env").write_text("\n".join(fixed) + "\n", encoding="utf-8")
    forget_argv(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    assert not has_word(argv_lines(tmp_path), "pull")


def test_install_refuses_when_directory_permissions_not_kept(tmp_path: Path) -> None:
    """Т12: каталог `backups` не принимает права 700 — отказ до появления секретов."""
    root = make_project(tmp_path)
    (root / "backups").mkdir(exist_ok=True)
    (root / "backups").chmod(0o755)
    real_chmod = shutil.which("chmod")
    assert real_chmod is not None
    # Права каталогов не меняются, файлов — как обычно.
    body = (
        'for last in "$@"; do :; done\n'
        'if [ -d "$last" ]; then exit 0; fi\n'
        f'exec {real_chmod} "$@"\n'
    )
    write_stub(tmp_path / "bin", "chmod", body)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1, done.stdout + done.stderr
    assert "права" in done.stderr and "cd ~" in done.stderr
    assert not (root / ".env").exists()
    assert not has_word(argv_lines(tmp_path), "pull")


def test_install_rejects_repeated_build_flag(tmp_path: Path) -> None:
    """Т13: `--build` дважды — отдельное сообщение, а не общий отказ без режима."""
    root = make_project(tmp_path)
    done = run_script(root, ["install.sh", "--build", "--build"])
    assert done.returncode == 1
    assert "дважды" in done.stderr
    assert not (root / ".env").exists()


def test_install_rerun_pulls_images_missing_locally(tmp_path: Path) -> None:
    """Т15: повтор, когда образов локально нет, скачивает оба образа kaspisa."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    forget_argv(tmp_path)
    again = run_script(root, ["install.sh", "tunnel"])
    assert again.returncode == 0, again.stderr
    lines = argv_lines(tmp_path)
    assert f"pull {GHCR}/kaspisa-backend:v0.1.0" in lines
    assert f"pull {GHCR}/kaspisa-web:v0.1.0" in lines


def test_install_rerun_rejects_bad_version(tmp_path: Path) -> None:
    """Т18: метка в `.env` не вида vX.Y.Z — код 1 с именем переменной, скачивания нет."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    name = "KASPISA_VERSION="
    fixed = [name + "main" if x.startswith(name) else x for x in lines]
    (root / ".env").write_text("\n".join(fixed) + "\n", encoding="utf-8")
    forget_argv(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    assert "KASPISA_VERSION" in done.stderr
    assert not has_word(argv_lines(tmp_path), "pull")


def test_install_docker_not_running_names_docker_desktop(tmp_path: Path) -> None:
    """Демон недоступен: сначала Docker Desktop, `usermod` — для Linux, без `prepare-server`."""
    root = make_project(tmp_path)
    write_docker_stub(tmp_path / "bin", '"info"')
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    err = done.stderr
    assert "нет доступа к демону docker" in err and "Docker не запущен" in err
    assert "Docker Desktop" in err and "prepare-server" not in err
    assert "usermod" in err and err.index("Docker Desktop") < err.index("usermod")
    assert not (root / ".env").exists()


def test_install_docker_missing_names_wsl_integration(tmp_path: Path) -> None:
    """Нет `docker compose`: в WSL — интеграция Docker Desktop; `prepare-server` для сервера."""
    root = make_project(tmp_path)
    write_docker_stub(tmp_path / "bin", '"compose version"')
    done = run_script(root, ["install.sh", "tunnel"])
    assert done.returncode == 1
    err = done.stderr
    assert "не найден docker compose" in err
    assert "Docker Desktop" in err and "интеграци" in err and "WSL" in err
    assert "prepare-server.sh" in err
    assert "Linux" in err and "https://docs.docker.com/engine/install/" in err
    assert err.index("Linux") < err.index("prepare-server.sh")
    assert err.index("Docker Desktop") < err.index("prepare-server.sh")
    assert "на сервере" in err[: err.index("prepare-server.sh")]


@pytest.mark.parametrize("sep", ["\n", "\r"])
@pytest.mark.parametrize(
    ("mode", "name"),
    [
        ("public", "KASPISA_DOMAIN"),
        ("public", "KASPISA_CADDY_TLS"),
        ("tunnel", "KASPISA_WEB_PORT"),
        ("tunnel", "KASPISA_EDGE_SUBNET"),
        ("tunnel", "KASPISA_HTTP_PORT"),
        ("tunnel", "KASPISA_HTTPS_PORT"),
        ("tunnel", "COMPOSE_PROJECT_NAME"),
    ],
)
def test_install_rejects_line_breaks_in_env_values(
    tmp_path: Path, mode: str, name: str, sep: str
) -> None:
    """Значение из окружения с переводом строки дописало бы лишнюю строку в `.env`: отказ."""
    root = make_project(tmp_path)
    extra = {"KASPISA_DOMAIN": "kaspisa.test", "KASPISA_CADDY_TLS": "internal"}
    extra[name] = f"x{sep}KASPISA_DRY_RUN=false"
    done = run_script(root, ["install.sh", mode], extra)
    assert done.returncode == 1, done.stdout + done.stderr
    assert name in done.stderr and "перевод строки" in done.stderr
    assert not (root / ".env").exists()
    assert not list(root.glob(".env.tmp*"))
    assert not has_word(argv_lines(tmp_path), "pull")


def test_install_rerun_outside_git_clone_says_so(tmp_path: Path) -> None:
    """Повтор в папке без git: причина «не git-клон», а не «версии не совпадают»."""
    root = make_project(tmp_path)
    assert run_script(root, ["install.sh", "tunnel"]).returncode == 0
    shutil.rmtree(root / ".git")
    forget_argv(tmp_path)
    done = run_script(root, ["install.sh", "tunnel"], {"GIT_CEILING_DIRECTORIES": str(tmp_path)})
    assert done.returncode == 1
    assert "не git-клон" in done.stderr and "не совпадают" not in done.stderr
    # Установка уже есть: «скачайте заново» привело бы к потере `.env` с ключом шифрования.
    assert "git clone" not in done.stderr and "заново" not in done.stderr
    assert "не удаляйте" in done.stderr and ".env" in done.stderr
    assert "docs/deploy.md" in done.stderr
    assert (root / ".env").exists()


def test_install_warns_on_foreign_registry_prefix(tmp_path: Path) -> None:
    """Префикс не `ghcr.io/onezonedata` — предупреждение (не отказ); у стандартного его нет."""
    root = make_project(tmp_path)
    first = run_script(root, ["install.sh", "tunnel"])
    assert first.returncode == 0 and "предупреждение" not in first.stderr
    again = run_script(root, ["install.sh", "tunnel"], {"DOCKER_IMAGES": "sha256:stub"})
    assert again.returncode == 0 and "предупреждение" not in again.stderr
    lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    name = "KASPISA_IMAGE_PREFIX="
    fixed = [name + "localhost:1/kaspisa" if x.startswith(name) else x for x in lines]
    (root / ".env").write_text("\n".join(fixed) + "\n", encoding="utf-8")
    done = run_script(root, ["install.sh", "tunnel"], {"DOCKER_IMAGES": "sha256:stub"})
    assert done.returncode == 0, done.stderr
    assert "предупреждение" in done.stderr and GHCR in done.stderr


def test_t75_cities_file_keeps_git_status_clean(tmp_path: Path) -> None:
    """Т75: `data/` в `.gitignore`: `update.sh` смотрит и неотслеживаемые файлы."""
    root = make_project(tmp_path)
    (root / "data" / "cities").mkdir(parents=True)
    (root / "data" / "cities" / "cities.txt").write_text("1 — Город\n", encoding="utf-8")
    assert GIT is not None
    done = subprocess.run(  # noqa: S603
        [GIT, "status", "--porcelain"],
        cwd=root,
        env=_clean_env(tmp_path),
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == ""
