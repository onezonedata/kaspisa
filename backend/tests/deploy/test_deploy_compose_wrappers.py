"""Т24–Т27, Т34: `secrets-env.sh`, `db-entrypoint.sh`, `as-owner.sh`, `db-health.sh`."""

from __future__ import annotations

from pathlib import Path

from compose_testing import (
    AS_OWNER_SH,
    BASH,
    DB_ENTRYPOINT_SH,
    DB_HEALTH_SH,
    HEX_A,
    HEX_B,
    KEY,
    SECRETS_ENV_SH,
    SH,
    assert_no_secrets,
    base_env,
    log_lines,
    make_stubs,
    run,
)
from deploy_testing import write_stub

LOG_ARGS = (
    'printf "pgpassword=%s\\n" "$PGPASSWORD"; for a in "$@"; do printf "arg=%s\\n" "$a"; done'
)
PRINT_ENV = (
    'printf "%s\\n" "key=${KASPISA_ENCRYPTION_KEY-UNSET}" "url=${KASPISA_DATABASE_URL-UNSET}" '
    '"keyfile=${KASPISA_ENCRYPTION_KEY_FILE-UNSET}" "pwfile=${KASPISA_DB_PASSWORD_FILE-UNSET}" '
    '"other=${OTHER-UNSET}"'
)


def _secrets_env(tmp_path: Path, **env: str) -> tuple[int, dict[str, str], str]:
    done = run([SH, str(SECRETS_ENV_SH), SH, "-c", PRINT_ENV], base_env(**env))
    pairs = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    return done.returncode, pairs, done.stdout + done.stderr


def _file(tmp_path: Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="")
    return str(path)


def test_secrets_env_exports_key_and_database_url(tmp_path: Path) -> None:
    """Т24: ключ и адрес базы собраны из файлов, `*_FILE` сняты, CRLF и пробел отрезаны."""
    for user in ("kaspisa_app", "kaspisa"):
        rc, got, _ = _secrets_env(
            tmp_path,
            KASPISA_ENCRYPTION_KEY_FILE=_file(tmp_path, "key", KEY + " \r\n"),
            KASPISA_DB_PASSWORD_FILE=_file(tmp_path, "pw", HEX_A + "\r\n"),
            KASPISA_DB_USER=user,
        )
        assert rc == 0
        assert got["key"] == KEY
        assert got["url"] == f"postgresql+asyncpg://{user}:{HEX_A}@db:5432/kaspisa"
        assert got["keyfile"] == "UNSET"
        assert got["pwfile"] == "UNSET"


def test_secrets_env_refuses_bad_input_without_printing_values(tmp_path: Path) -> None:
    """Т25: нет файла, пустой ключ, пароль не hex, чужой пользователь — код 1 и без значений."""
    good_pw = _file(tmp_path, "pw", HEX_B + "\n")
    cases = [
        {"KASPISA_ENCRYPTION_KEY_FILE": str(tmp_path / "missing")},
        {"KASPISA_ENCRYPTION_KEY_FILE": _file(tmp_path, "empty", "\n")},
        {
            "KASPISA_DB_PASSWORD_FILE": _file(tmp_path, "bad", "not-hex-SECRETVALUE\n"),
            "KASPISA_DB_USER": "kaspisa",
        },
        {"KASPISA_DB_PASSWORD_FILE": str(tmp_path / "missing"), "KASPISA_DB_USER": "kaspisa"},
        {"KASPISA_DB_PASSWORD_FILE": good_pw, "KASPISA_DB_USER": "postgres"},
        {"KASPISA_DB_PASSWORD_FILE": good_pw},
    ]
    for env in cases:
        rc, got, out = _secrets_env(tmp_path, **env)
        assert rc == 1, env
        assert got == {}, env
        for secret in ("SECRETVALUE", HEX_B, KEY):
            assert secret not in out


def test_secrets_env_without_file_variables_is_transparent(tmp_path: Path) -> None:
    """Т25: без `*_FILE` команда запускается с прежним окружением."""
    rc, got, _ = _secrets_env(
        tmp_path, KASPISA_ENCRYPTION_KEY="already-set", OTHER="x", KASPISA_DB_USER="whatever"
    )
    assert rc == 0
    assert got["key"] == "already-set"
    assert got["other"] == "x"
    assert got["url"] == "UNSET"


def _entrypoint_stub(stubs: Path, out: Path) -> None:
    write_stub(
        stubs,
        "docker-entrypoint.sh",
        f'{{ printf "owner=%s\\n" "$KASPISA_DB_OWNER_PASSWORD"; '
        f'printf "app=%s\\n" "$KASPISA_DB_APP_PASSWORD"; '
        f'for a in "$@"; do printf "arg=%s\\n" "$a"; done; }} > "{out}"\n',
    )


def test_db_entrypoint_exports_passwords_and_passes_arguments(tmp_path: Path) -> None:
    """Т26: пароли из файлов — в окружение сервера, аргументы передаются, значений в выводе нет."""
    stubs = make_stubs(tmp_path)
    out = tmp_path / "out.txt"
    _entrypoint_stub(stubs, out)
    done = run(
        [BASH, str(DB_ENTRYPOINT_SH), "postgres", "-c", "log_error_verbosity=terse"],
        base_env(
            stubs,
            KASPISA_DB_OWNER_PASSWORD_FILE=_file(tmp_path, "o", HEX_A + "\r\n"),
            KASPISA_DB_APP_PASSWORD_FILE=_file(tmp_path, "a", HEX_B + "\n"),
        ),
    )
    assert done.returncode == 0, done.stderr
    assert out.read_text().splitlines() == [
        f"owner={HEX_A}",
        f"app={HEX_B}",
        "arg=postgres",
        "arg=-c",
        "arg=log_error_verbosity=terse",
    ]
    assert_no_secrets(done, [HEX_A, HEX_B])


def test_db_entrypoint_refuses_missing_or_bad_file(tmp_path: Path) -> None:
    """Т26: нет файла или пароль не hex — код 1, сервер не запускается."""
    stubs = make_stubs(tmp_path)
    out = tmp_path / "out.txt"
    _entrypoint_stub(stubs, out)
    good = _file(tmp_path, "a", HEX_B + "\n")
    for owner in (str(tmp_path / "missing"), _file(tmp_path, "bad", "zz-SECRETVALUE\n")):
        done = run(
            [BASH, str(DB_ENTRYPOINT_SH), "postgres"],
            base_env(
                stubs, KASPISA_DB_OWNER_PASSWORD_FILE=owner, KASPISA_DB_APP_PASSWORD_FILE=good
            ),
        )
        assert done.returncode == 1
        assert not out.exists()
        assert_no_secrets(done, ["SECRETVALUE", HEX_B])


def test_as_owner_runs_command_under_directory_owner(tmp_path: Path) -> None:
    """Т27: `gosu <uid:gid каталога backups>`, PGPASSWORD из файла."""
    stubs = make_stubs(tmp_path)
    log = tmp_path / "gosu.log"
    write_stub(
        stubs,
        "gosu",
        f'{{ {LOG_ARGS}; }} > "{log}"\n',
    )
    backups = tmp_path / "backups"
    backups.mkdir()
    st = backups.stat()
    done = run(
        [BASH, str(AS_OWNER_SH), "bash", "backup.sh", "manual"],
        base_env(
            stubs,
            KASPISA_BACKUP_DIR=str(backups),
            KASPISA_PGPASSWORD_FILE=_file(tmp_path, "pw", HEX_A + "\r\n"),
        ),
    )
    assert done.returncode == 0, done.stderr
    assert log_lines(log) == [
        f"pgpassword={HEX_A}",
        f"arg={st.st_uid}:{st.st_gid}",
        "arg=bash",
        "arg=backup.sh",
        "arg=manual",
    ]
    assert_no_secrets(done, [HEX_A])


def test_as_owner_refuses_bad_password_file(tmp_path: Path) -> None:
    """Т27: пароль не hex — код 1, команда не запускается, значения в выводе нет."""
    stubs = make_stubs(tmp_path)
    log = tmp_path / "gosu.log"
    write_stub(stubs, "gosu", f'echo called > "{log}"\n')
    backups = tmp_path / "backups"
    backups.mkdir()
    done = run(
        [BASH, str(AS_OWNER_SH), "true"],
        base_env(
            stubs,
            KASPISA_BACKUP_DIR=str(backups),
            KASPISA_PGPASSWORD_FILE=_file(tmp_path, "pw", "zz-SECRETVALUE\n"),
        ),
    )
    assert done.returncode == 1
    assert not log.exists()
    assert_no_secrets(done, ["SECRETVALUE"])


def _health(tmp_path: Path, psql_rc: int) -> tuple[int, str, list[str]]:
    stubs = make_stubs(tmp_path)
    log = tmp_path / "psql.log"
    write_stub(
        stubs,
        "psql",
        f'{{ {LOG_ARGS}; }} > "{log}"\nexit {psql_rc}\n',
    )
    done = run(
        [BASH, str(DB_HEALTH_SH)],
        base_env(stubs, KASPISA_DB_OWNER_PASSWORD_FILE=_file(tmp_path, "pw", HEX_A + "\n")),
    )
    assert_no_secrets(done, [HEX_A])
    return done.returncode, done.stdout, log_lines(log)


def test_db_health_ok(tmp_path: Path) -> None:
    """Т34: psql вернул 0 — код 0; по TCP, пароль только через PGPASSWORD."""
    rc, _, args = _health(tmp_path, 0)
    assert rc == 0
    assert args[0] == f"pgpassword={HEX_A}"
    plain = args[1:]
    assert plain[plain.index("arg=-h") + 1] == "arg=127.0.0.1"
    assert all(HEX_A not in a for a in plain)


def test_db_health_failure_names_the_reason(tmp_path: Path) -> None:
    """Т34: psql вернул 2 — код 1 и причина в stdout, без пароля."""
    rc, stdout, _ = _health(tmp_path, 2)
    assert rc == 1
    assert "вход ролью kaspisa не прошёл" in stdout


def test_db_health_without_password_file_fails(tmp_path: Path) -> None:
    """Т34: нет файла пароля — код 1, а не вход без пароля."""
    stubs = make_stubs(tmp_path)
    write_stub(stubs, "psql", "exit 0\n")
    done = run(
        [BASH, str(DB_HEALTH_SH)],
        base_env(stubs, KASPISA_DB_OWNER_PASSWORD_FILE=str(tmp_path / "missing")),
    )
    assert done.returncode == 1
    assert "вход ролью kaspisa не прошёл" in done.stdout
