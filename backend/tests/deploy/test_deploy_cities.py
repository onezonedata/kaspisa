"""Т69–Т72: `deploy/cities.sh` — справочник городов в установке через `install.sh` (ADR 0052)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from deploy_testing import REPO

from kaspisa.api.cities import parse_cities

SCRIPT = REPO / "deploy" / "cities.sh"
BASH = shutil.which("bash")
RESTART = "docker compose -f docker-compose.prod.yml restart api"
CITIES = [
    ("710000000", "Астана"),
    ("750000000", "Алматы"),
    ("591010000", "Петропавловск"),
]


def _run(data: Path, path_prefix: Path | None = None) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    path = os.environ["PATH"]
    if path_prefix is not None:
        path = f"{path_prefix}{os.pathsep}{path}"
    env = {
        "PATH": path,
        "KASPISA_DATA_DIR": str(data),
        "KASPISA_UID": str(os.getuid()),
        "KASPISA_GID": str(os.getgid()),
    }
    return subprocess.run(  # noqa: S603
        [BASH, str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _listed(path: Path) -> list[tuple[str, str]]:
    return [(c.city_id, c.name) for c in parse_cities(path.read_text(encoding="utf-8"))]


def test_t69_creates_initial_cities(tmp_path: Path) -> None:
    data = tmp_path / "data"
    done = _run(data)
    assert done.returncode == 0, done.stderr
    target = data / "cities" / "cities.txt"
    assert _listed(target) == CITIES
    assert _mode(data / "cities") == 0o755
    assert _mode(target) == 0o644
    assert target.stat().st_uid == os.getuid()
    assert "cities.txt" in done.stdout
    assert RESTART in target.read_text(encoding="utf-8")


def test_t70_existing_file_is_never_touched(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "cities").mkdir(parents=True)
    target = data / "cities" / "cities.txt"
    target.write_text("1 — Свой город\n", encoding="utf-8")
    target.chmod(0o600)
    os.utime(target, (1_000_000_000, 1_000_000_000))
    for _ in range(2):
        done = _run(data)
        assert done.returncode == 0, done.stderr
        assert "создан" not in done.stdout
    assert target.read_text(encoding="utf-8") == "1 — Свой город\n"
    assert _mode(target) == 0o600
    assert target.stat().st_mtime_ns == 1_000_000_000 * 10**9


def test_t71_fixes_folder_mode_and_recreates_deleted_file(tmp_path: Path) -> None:
    data = tmp_path / "data"
    folder = data / "cities"
    folder.mkdir(parents=True)
    folder.chmod(0o700)
    target = folder / "cities.txt"
    assert _run(data).returncode == 0
    assert _mode(folder) == 0o755
    assert _listed(target) == CITIES
    target.unlink()
    assert _run(data).returncode == 0
    assert _listed(target) == CITIES


def test_t72_failure_is_a_warning_and_leftovers_are_removed(tmp_path: Path) -> None:
    blocker = tmp_path / "data"
    blocker.write_text("не папка\n", encoding="utf-8")
    done = _run(blocker)
    assert done.returncode == 0
    assert "cities: предупреждение" in done.stderr
    assert "Traceback" not in done.stderr
    assert blocker.read_text(encoding="utf-8") == "не папка\n"

    data = tmp_path / "ok"
    folder = data / "cities"
    folder.mkdir(parents=True)
    leftover = folder / ".cities.txt.tmp.123"
    leftover.write_text("мусор\n", encoding="utf-8")
    assert _run(data).returncode == 0
    assert not leftover.exists()


def test_t72_dangling_symlink_is_not_replaced(tmp_path: Path) -> None:
    data = tmp_path / "data"
    folder = data / "cities"
    folder.mkdir(parents=True)
    target = folder / "cities.txt"
    missing = tmp_path / "нет-такого.txt"
    target.symlink_to(missing)
    for _ in range(2):
        done = _run(data)
        assert done.returncode == 0, done.stderr
        assert "создан" not in done.stdout
    assert target.is_symlink()
    assert target.readlink() == missing
    assert not missing.exists()


def test_t72_symlink_to_foreign_file_keeps_its_content(tmp_path: Path) -> None:
    data = tmp_path / "data"
    folder = data / "cities"
    folder.mkdir(parents=True)
    foreign = tmp_path / "чужой.txt"
    foreign.write_text("1 — Чужой\n", encoding="utf-8")
    foreign.chmod(0o600)
    target = folder / "cities.txt"
    target.symlink_to(foreign)
    assert _run(data).returncode == 0
    assert target.is_symlink()
    assert foreign.read_text(encoding="utf-8") == "1 — Чужой\n"
    assert _mode(foreign) == 0o600


def _fake_tools(tmp_path: Path, *names: str) -> Path:
    """Папка с подменами команд, которые всегда завершаются ошибкой."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in names:
        tool = bin_dir / name
        tool.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        tool.chmod(0o755)
    return bin_dir


def test_t72_falls_back_to_move_when_hard_link_fails(tmp_path: Path) -> None:
    data = tmp_path / "data"
    done = _run(data, _fake_tools(tmp_path, "ln"))
    assert done.returncode == 0, done.stderr
    target = data / "cities" / "cities.txt"
    assert _listed(target) == CITIES
    assert _mode(target) == 0o644
    assert "создан" in done.stdout
    assert [p.name for p in (data / "cities").iterdir()] == ["cities.txt"]


def test_t72_link_and_move_failure_is_a_warning(tmp_path: Path) -> None:
    data = tmp_path / "data"
    done = _run(data, _fake_tools(tmp_path, "ln", "mv"))
    assert done.returncode == 0, done.stderr
    assert "не удалось создать" in done.stderr
    assert not (data / "cities" / "cities.txt").exists()
    assert [p.name for p in (data / "cities").iterdir()] == []
