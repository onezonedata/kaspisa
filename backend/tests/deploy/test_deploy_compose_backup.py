"""Т28, Т29: `pre-migrate.sh` и `restore.sh` на заглушках psql, pg_restore, flock и backup.sh."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from compose_testing import (
    BASH,
    PRE_MIGRATE_SH,
    RESTORE_SH,
    base_env,
    log_lines,
    make_stubs,
    run,
    write_flock,
)
from deploy_testing import write_stub

NAME = "daily-20261130T030000Z.dump"
SAFETY = "restore-20261130T030000Z.dump"

PSQL = """\
echo "psql $*" >> "$STUB_LOG"
[ -n "${STUB_PSQL_RC:-}" ] && exit "$STUB_PSQL_RC"
case "$*" in
*has_database_privilege*) echo "${STUB_CAN_CONNECT:-t}" ;;
*to_regclass*) echo "${STUB_TABLE:-t}" ;;
*count*)
    if [ -n "${STUB_CONNS_FILE:-}" ] && [ -s "$STUB_CONNS_FILE" ]; then
        head -n 1 "$STUB_CONNS_FILE"
        tail -n +2 "$STUB_CONNS_FILE" > "$STUB_CONNS_FILE.next"
        mv "$STUB_CONNS_FILE.next" "$STUB_CONNS_FILE"
    else
        echo "${STUB_CONNS:-0}"
    fi ;;
*version_num*) echo "${STUB_BEFORE:-}" ;;
esac
exit 0
"""
PG_RESTORE = """\
echo "pg_restore $*" >> "$STUB_LOG"
case "$*" in
*--list*) exit "${STUB_LIST_RC:-0}" ;;
*"-f -"*)
    printf 'COPY public.alembic_version (version_num) FROM stdin;\\n%s\\n\\\\.\\n' \\
        "${STUB_DUMP_REV:-}"
    exit 0 ;;
esac
exit "${STUB_RESTORE_RC:-0}"
"""
BACKUP_SH = """\
echo "backup.sh $*" >> "$STUB_LOG"
[ -n "${STUB_BACKUP_RC:-}" ] && exit "$STUB_BACKUP_RC"
if [ "$1 $2" = "dump restore" ]; then : > "$KASPISA_BACKUP_DIR/restore-20261130T030000Z.dump"; fi
exit 0
"""


class Box:
    def __init__(self, root: Path) -> None:
        self.stubs = make_stubs(root)
        write_stub(self.stubs, "psql", PSQL)
        write_stub(self.stubs, "pg_restore", PG_RESTORE)
        write_flock(self.stubs)
        self.deploy = root / "deploy"
        (self.deploy / "postgres").mkdir(parents=True)
        (self.deploy / "backup.sh").write_text("#!/bin/sh\n" + BACKUP_SH, encoding="utf-8")
        (self.deploy / "postgres" / "grants.sql").write_text("-- stub\n", encoding="utf-8")
        self.backups = root / "backups"
        self.backups.mkdir()
        self.log = root / "calls.log"

    def calls(self) -> list[str]:
        return log_lines(self.log)

    def env(self, **extra: str) -> dict[str, str]:
        # Ожидание старых api и worker в тестах выключено, кроме тех, что его проверяют.
        values = {"KASPISA_PREMIGRATE_WAIT": "0", **extra}
        return base_env(
            self.stubs,
            KASPISA_DEPLOY_DIR=str(self.deploy),
            KASPISA_BACKUP_DIR=str(self.backups),
            STUB_LOG=str(self.log),
            **values,
        )

    def label(self) -> str | None:
        path = self.backups / ".version"
        return path.read_text(encoding="utf-8").strip() if path.exists() else None

    def set_label(self, value: str) -> None:
        (self.backups / ".version").write_text(value + "\n", encoding="utf-8")


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


# ---------- Т28: pre-migrate.sh ----------


def _pre(box: Box, version: str = "v1.1.0", **extra: str) -> subprocess.CompletedProcess[str]:
    return run([BASH, str(PRE_MIGRATE_SH)], box.env(KASPISA_VERSION=version, **extra))


def _backup_calls(box: Box) -> list[str]:
    return [c for c in box.calls() if c.startswith("backup.sh")]


def test_pre_migrate_empty_database_writes_label_only(box: Box) -> None:
    done = _pre(box, STUB_TABLE="f")
    assert done.returncode == 0, done.stderr
    assert _backup_calls(box) == []
    assert box.label() == "v1.1.0"


def test_pre_migrate_without_label_but_with_data_makes_copy(box: Box) -> None:
    done = _pre(box)
    assert done.returncode == 0, done.stderr
    assert _backup_calls(box) == ["backup.sh update"]
    assert box.label() == "v1.1.0"


def test_pre_migrate_new_version_makes_copy(box: Box) -> None:
    box.set_label("v1.0.0")
    done = _pre(box)
    assert done.returncode == 0, done.stderr
    assert _backup_calls(box) == ["backup.sh update"]
    assert box.label() == "v1.1.0"


def test_pre_migrate_same_version_does_nothing(box: Box) -> None:
    box.set_label("v1.1.0")
    done = _pre(box, STUB_CONNS="2")
    assert done.returncode == 0, done.stderr
    assert box.calls() == []


def test_pre_migrate_backup_failure_keeps_label(box: Box) -> None:
    box.set_label("v1.0.0")
    done = _pre(box, STUB_BACKUP_RC="1")
    assert done.returncode == 1
    assert box.label() == "v1.0.0"


def test_pre_migrate_psql_failure_keeps_label(box: Box) -> None:
    box.set_label("v1.0.0")
    done = _pre(box, STUB_PSQL_RC="2")
    assert done.returncode == 1
    assert box.label() == "v1.0.0"
    assert _backup_calls(box) == []


def test_pre_migrate_refuses_while_old_app_is_connected(box: Box) -> None:
    box.set_label("v1.0.0")
    done = _pre(box, STUB_CONNS="2")
    assert done.returncode == 1
    assert _backup_calls(box) == []
    assert box.label() == "v1.0.0"
    assert "docker compose stop api worker" in done.stderr


def test_pre_migrate_waits_for_old_app_to_reconnect(box: Box) -> None:
    """Живая проверка этапа 26: после пересоздания db старые api и worker переподключаются не
    сразу, поэтому соединения проверяются в течение окна ожидания, а не один раз."""
    box.set_label("v1.0.0")
    seq = box.backups.parent / "conns.txt"
    seq.write_text("0\n0\n2\n", encoding="utf-8")
    done = _pre(box, KASPISA_PREMIGRATE_WAIT="5", STUB_CONNS_FILE=str(seq))
    assert done.returncode == 1
    assert _backup_calls(box) == []
    assert box.label() == "v1.0.0"
    assert "docker compose stop api worker" in done.stderr


def test_pre_migrate_connection_appearing_on_second_check_refuses(box: Box) -> None:
    """Т28: psql отвечает 0, затем 1 при KASPISA_PREMIGRATE_WAIT=2 - код 1, копии нет."""
    box.set_label("v1.0.0")
    seq = box.backups.parent / "conns.txt"
    seq.write_text("0\n1\n", encoding="utf-8")
    done = _pre(box, KASPISA_PREMIGRATE_WAIT="2", STUB_CONNS_FILE=str(seq))
    assert done.returncode == 1
    assert _backup_calls(box) == []
    assert box.label() == "v1.0.0"


def test_pre_migrate_makes_copy_when_nobody_connects_during_the_wait(box: Box) -> None:
    box.set_label("v1.0.0")
    done = _pre(box, KASPISA_PREMIGRATE_WAIT="2")
    assert done.returncode == 0, done.stderr
    assert _backup_calls(box) == ["backup.sh update"]
    assert len([c for c in box.calls() if "pg_stat_activity" in c]) >= 2


def test_pre_migrate_empty_database_ignores_connections(box: Box) -> None:
    done = _pre(box, STUB_TABLE="f", STUB_CONNS="3")
    assert done.returncode == 0, done.stderr
    assert box.label() == "v1.1.0"
    assert not any("pg_stat_activity" in c for c in box.calls())


def test_pre_migrate_requires_version(box: Box) -> None:
    done = run([BASH, str(PRE_MIGRATE_SH)], box.env())
    assert done.returncode == 2
    assert "KASPISA_VERSION" in done.stderr
    assert box.calls() == []


# ---------- Т29: restore.sh ----------


def _restore(
    box: Box, *args: str, create: bool = True, **extra: str
) -> subprocess.CompletedProcess[str]:
    if create:
        (box.backups / NAME).write_bytes(b"dump")
    return run([BASH, str(RESTORE_SH), *args], box.env(**extra))


def _index(calls: list[str], *needles: str, absent: tuple[str, ...] = ()) -> int:
    for i, call in enumerate(calls):
        if all(n in call for n in needles) and not any(a in call for a in absent):
            return i
    raise AssertionError(f"нет вызова {needles}: {calls}")


def _mutating(calls: list[str]) -> list[str]:
    marks = ("REVOKE", "DROP SCHEMA", "--role=kaspisa", "GRANT CONNECT", "backup.sh dump")
    return [c for c in calls if any(m in c for m in marks)]


@pytest.mark.parametrize(
    "name", ["../x.dump", "daily-1.dump", "evil.dump", "daily-20261130T030000Z.dump.sh"]
)
def test_restore_rejects_bad_names(box: Box, name: str) -> None:
    done = _restore(box, name, "--yes", create=False)
    assert done.returncode == 2
    assert box.calls() == []


def test_restore_without_name_is_usage_error(box: Box) -> None:
    assert run([BASH, str(RESTORE_SH)], box.env()).returncode == 2
    assert box.calls() == []


def test_restore_missing_file(box: Box) -> None:
    done = _restore(box, NAME, "--yes", create=False)
    assert done.returncode == 1
    assert box.calls() == []


@pytest.mark.parametrize(
    "arg", [f"data\\backups\\{NAME}", f"data/backups/{NAME}", f"/backups/{NAME}"]
)
def test_restore_strips_path_from_name(box: Box, arg: str) -> None:
    done = _restore(box, arg, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a1")
    assert done.returncode == 0, done.stderr
    assert any(NAME in c for c in box.calls())


def test_restore_accepts_safety_copy_class(box: Box) -> None:
    (box.backups / SAFETY).write_bytes(b"dump")
    done = _restore(box, SAFETY, "--yes", create=False, STUB_BEFORE="a1", STUB_DUMP_REV="a1")
    assert done.returncode == 0, done.stderr


def test_restore_without_tty_and_yes_is_refused_before_changes(box: Box) -> None:
    done = _restore(box, NAME, STUB_BEFORE="a1", STUB_DUMP_REV="a1")
    assert done.returncode != 0
    assert _mutating(box.calls()) == []


def test_restore_corrupt_file_changes_nothing(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_LIST_RC="1", STUB_BEFORE="a1", STUB_DUMP_REV="a1")
    assert done.returncode == 1
    assert _mutating(box.calls()) == []
    assert any("pg_restore --list" in c for c in box.calls())


def test_restore_same_version_runs_in_order(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a1", STUB_CONNS="3")
    assert done.returncode == 0, done.stderr
    calls = box.calls()
    order = [
        _index(calls, "pg_restore", "--list"),
        _index(calls, "backup.sh dump restore"),
        _index(calls, "REVOKE CONNECT"),
        _index(calls, "pg_terminate_backend"),
        _index(calls, "DROP SCHEMA"),
        _index(calls, "pg_restore", "--role=kaspisa", absent=("--list",)),
        _index(calls, "grants.sql"),
    ]
    assert order == sorted(order)
    assert len(set(order)) == len(order)
    # grants.sql сам выдаёт CONNECT: отдельного повторного GRANT после него нет
    assert not any("GRANT CONNECT" in c and "grants.sql" not in c for c in calls)
    assert "Готово" in done.stdout
    # Пул api и worker сам заменяет оборванные соединения: перезапуск не нужен.
    assert "restart" not in done.stdout
    assert "docker compose up -d" not in done.stdout


def test_restore_other_version_with_live_app_is_refused(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a0", STUB_CONNS="1")
    assert done.returncode == 1
    assert _mutating(box.calls()) == []
    assert "docker compose stop api worker" in done.stderr


def test_restore_other_version_with_stopped_app_asks_to_start(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a0", STUB_CONNS="0")
    assert done.returncode == 0, done.stderr
    assert any("grants.sql" in c for c in box.calls())
    assert "docker compose up -d" in done.stdout


def test_restore_safety_copy_failure_changes_nothing(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a1", STUB_BACKUP_RC="1")
    assert done.returncode == 1
    calls = box.calls()
    assert not any(m in c for c in calls for m in ("REVOKE", "DROP SCHEMA"))


def test_restore_failure_keeps_database_closed(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a1", STUB_RESTORE_RC="1")
    assert done.returncode == 1
    calls = box.calls()
    assert any("DROP SCHEMA" in c for c in calls)
    opened = [c for c in calls if "GRANT CONNECT" in c and "REVOKE" not in c]
    assert opened == []
    assert SAFETY in done.stderr


def test_restore_retry_on_closed_database_keeps_first_safety_copy(box: Box) -> None:
    """Повтор после сбоя: база закрыта прошлой попыткой, новая копия с неё не снимается, а
    подсказка ведёт на копию, снятую до первой попытки."""
    first = "restore-20261129T010000Z.dump"
    (box.backups / first).write_bytes(b"dump")
    done = _restore(
        box,
        NAME,
        "--yes",
        STUB_BEFORE="a1",
        STUB_DUMP_REV="a1",
        STUB_CAN_CONNECT="f",
        STUB_RESTORE_RC="1",
    )
    assert done.returncode == 1
    calls = box.calls()
    assert any("has_database_privilege" in c for c in calls)
    assert not any(c.startswith("backup.sh") for c in calls)
    assert not (box.backups / SAFETY).exists()
    assert first in done.stderr
    assert SAFETY not in done.stderr
    assert "закрыта" in done.stderr


def test_restore_retry_on_closed_database_succeeds_without_new_copy(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_BEFORE="a1", STUB_DUMP_REV="a1", STUB_CAN_CONNECT="f")
    assert done.returncode == 0, done.stderr
    assert not any(c.startswith("backup.sh") for c in box.calls())
    assert any("grants.sql" in c for c in box.calls())


def test_restore_empty_database_skips_safety_copy(box: Box) -> None:
    done = _restore(box, NAME, "--yes", STUB_TABLE="f", STUB_DUMP_REV="a1")
    assert done.returncode == 0, done.stderr
    calls = box.calls()
    assert not any(c.startswith("backup.sh") for c in calls)
    assert any("--role=kaspisa" in c for c in calls)
