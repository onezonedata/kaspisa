"""Т14–Т23, Т33: `deploy/compose/setup.sh` — секреты и права в папке data."""

from __future__ import annotations

import base64
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from compose_testing import (
    BASH,
    KEY,
    KEY_OTHER,
    SETUP_SH,
    assert_no_secrets,
    base_env,
    make_stubs,
    run,
)
from deploy_testing import write_stub

from kaspisa.api.cities import parse_cities

NAMES = ["encryption_key", "postgres_password", "db_owner_password", "db_app_password"]
KEY_RE = re.compile(r"^[0-9]{1,3}:[A-Za-z0-9+/]{43}=$")
HEX_RE = re.compile(r"^[0-9a-f]{64}$")


class Site:
    """Папка установки и том pgdata во временной папке."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.project = root / "kaspisa"
        self.project.mkdir()
        self.pgdata = root / "pgdata"
        self.pgdata.mkdir()
        self.stubs = make_stubs(root)
        self.data = self.project / "data"

    def secret(self, name: str) -> Path:
        return self.data / "secrets" / name / name

    def put(self, name: str, text: str) -> Path:
        path = self.secret(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def db_exists(self) -> None:
        (self.pgdata / "PG_VERSION").write_text("17\n", encoding="utf-8")

    def known_values(self) -> list[str]:
        values = [KEY, KEY_OTHER]
        for name in NAMES:
            path = self.secret(name)
            if path.is_file():
                values.append(path.read_text(encoding="utf-8").strip())
        return values

    def run(self) -> subprocess.CompletedProcess[str]:
        env = base_env(
            self.stubs,
            KASPISA_PROJECT_DIR=str(self.project),
            KASPISA_PGDATA_DIR=str(self.pgdata),
        )
        before = self.known_values()
        done = run([BASH, str(SETUP_SH)], env)
        # Т23: значения секретов (и заранее известные, и созданные) не печатаются.
        assert_no_secrets(done, before + self.known_values())
        return done

    def files(self) -> dict[str, tuple[bytes, int]]:
        """Все файлы под data: содержимое и mtime в наносекундах."""
        result: dict[str, tuple[bytes, int]] = {}
        if self.data.exists():
            for path in sorted(self.data.rglob("*")):
                if path.is_file():
                    result[str(path.relative_to(self.data))] = (
                        path.read_bytes(),
                        path.stat().st_mtime_ns,
                    )
        return result


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_first_run_creates_four_secrets(site: Site) -> None:
    """Т14: четыре файла в своих папках, форматы по проекту, значения попарно разные."""
    done = site.run()
    assert done.returncode == 0, done.stderr
    values = {name: site.secret(name).read_text(encoding="utf-8") for name in NAMES}
    assert all(v.endswith("\n") and v.count("\n") == 1 for v in values.values())
    assert KEY_RE.match(values["encryption_key"].strip())
    for name in NAMES[1:]:
        assert HEX_RE.match(values[name].strip()), name
    assert len({v.strip() for v in values.values()}) == 4


def test_second_run_changes_nothing(site: Site) -> None:
    """Т15: повторный запуск не меняет ни содержимое, ни mtime."""
    assert site.run().returncode == 0
    before = site.files()
    assert len(before) == 6  # четыре секрета, settings.env и справочник городов
    assert site.run().returncode == 0
    assert site.files() == before


def test_partial_set_keeps_existing_key(site: Site) -> None:
    """Т16: без PG_VERSION недостающие создаются, заранее положенный ключ не меняется."""
    site.put("encryption_key", KEY + "\n")
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert site.secret("encryption_key").read_text(encoding="utf-8") == KEY + "\n"
    for name in NAMES[1:]:
        assert HEX_RE.match(site.secret(name).read_text(encoding="utf-8").strip())


@pytest.mark.parametrize("missing", NAMES)
def test_existing_db_and_missing_secret_is_refused(site: Site, missing: str) -> None:
    """Т17: база есть, секрета нет — код 1, имя и подсказка про `cd ..`, новых файлов нет."""
    assert site.run().returncode == 0
    site.secret(missing).unlink()
    site.db_exists()
    before = site.files()
    done = site.run()
    assert done.returncode == 1
    assert missing in done.stderr
    assert "cd .." in done.stderr
    assert site.files() == before
    assert not site.secret(missing).exists()


def test_existing_db_and_all_secrets_is_fine(site: Site) -> None:
    """Т18: база и все четыре файла — код 0, ничего не меняется."""
    assert site.run().returncode == 0
    site.db_exists()
    before = site.files()
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert site.files() == before


@pytest.mark.parametrize(
    "content",
    ["", "abc\n", "1:" + base64.b64encode(bytes(23)).decode() + "\n"],
    ids=["empty", "abc", "short-key"],
)
def test_corrupted_file_is_refused_and_untouched(site: Site, content: str) -> None:
    """Т19: повреждённый файл — код 1, файл не изменён, в stderr имя без содержимого."""
    path = site.put("encryption_key", content)
    done = site.run()
    assert done.returncode == 1
    assert "encryption_key" in done.stderr
    assert path.read_text(encoding="utf-8") == content
    if content.strip():
        assert content.strip() not in done.stdout + done.stderr
    # Остальные секреты не создаются, пока набор не в порядке.
    assert not site.secret("db_owner_password").exists()


def test_crlf_and_trailing_space_are_accepted(site: Site) -> None:
    """Т20: файл после Блокнота (CRLF, пробел) принимается и не переписывается."""
    raw = "ef" * 32 + " \r\n"
    path = site.put("db_app_password", raw)
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert path.read_bytes() == raw.encode()


def test_stale_temp_file_is_removed(site: Site) -> None:
    """Т21: остаток `.encryption_key.tmp.123` удаляется, ключ создаётся."""
    stale = site.secret("encryption_key").parent / ".encryption_key.tmp.123"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale\n", encoding="utf-8")
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert not stale.exists()
    assert KEY_RE.match(site.secret("encryption_key").read_text(encoding="utf-8").strip())


def test_permissions(site: Site) -> None:
    """Т22: data, secrets, backups — 700; папки секретов — 755; файлы — 644."""
    done = site.run()
    assert done.returncode == 0, done.stderr
    for directory in (site.data, site.data / "secrets", site.data / "backups"):
        assert _mode(directory) == 0o700, directory
    for name in NAMES:
        assert _mode(site.secret(name).parent) == 0o755
        assert _mode(site.secret(name)) == 0o644
    assert _mode(site.data / "cities") == 0o755
    assert _mode(site.data / "cities" / "cities.txt") == 0o644


def _stub_chmod_and_uname(site: Site, kernel: str) -> None:
    write_stub(site.stubs, "chmod", "exit 1\n")
    write_stub(site.stubs, "uname", f'echo "{kernel}"\n')


@pytest.mark.parametrize("kernel", ["6.10.14-linuxkit", "5.15.167.4-microsoft-standard-WSL2"])
def test_chmod_failure_on_docker_desktop_is_a_warning(site: Site, kernel: str) -> None:
    """Т22: на ядре Docker Desktop сбой chmod — предупреждение, код 0."""
    _stub_chmod_and_uname(site, kernel)
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert "предупрежд" in (done.stdout + done.stderr).lower()
    assert all(site.secret(name).is_file() for name in NAMES)


def test_chmod_failure_on_plain_linux_is_refused(site: Site) -> None:
    """Т22: на обычном ядре сбой chmod — код 1 и ни одного файла секрета."""
    _stub_chmod_and_uname(site, "6.8.0-45-generic")
    done = site.run()
    assert done.returncode == 1
    assert not any(site.secret(name).exists() for name in NAMES)


def test_file_chmod_failure_after_secrets_written_does_not_claim_they_are_missing(
    site: Site,
) -> None:
    """Сбой прав файла идёт после записи секретов: сообщение не говорит, что секретов нет."""
    write_stub(
        site.stubs,
        "chmod",
        'case " $* " in *" 644 "*) exit 1 ;; esac\nexec /bin/chmod "$@"\n',
    )
    write_stub(site.stubs, "uname", 'echo "6.8.0-45-generic"\n')
    done = site.run()
    assert done.returncode == 1
    assert all(site.secret(name).is_file() for name in NAMES)
    assert "Секреты не созданы" not in done.stderr
    assert "data/secrets" in done.stderr


def test_chmod_that_does_nothing_but_succeeds_is_refused_by_mode_check(site: Site) -> None:
    """Вторая мера на обычном Linux: режим 700 проверяется, а не только код chmod."""
    site.data.mkdir()
    site.data.chmod(0o755)
    write_stub(site.stubs, "chmod", "exit 0\n")
    write_stub(site.stubs, "uname", 'echo "6.8.0-45-generic"\n')
    done = site.run()
    assert done.returncode == 1
    assert not any(site.secret(name).exists() for name in NAMES)


def test_race_with_second_setup_keeps_the_winner(site: Site) -> None:
    """Т33: второй `setup` успел раньше — его ключ остаётся, временный файл удалён, код 0."""
    real_ln = "/bin/ln"
    write_stub(
        site.stubs,
        "ln",
        f"""\
for last; do :; done
case "$last" in
*/encryption_key/encryption_key)
    if [ ! -e "$last" ]; then printf '%s\\n' '{KEY_OTHER}' > "$last"; fi ;;
esac
exec {real_ln} "$@"
""",
    )
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert site.secret("encryption_key").read_text(encoding="utf-8").strip() == KEY_OTHER
    leftovers = [p for p in (site.data / "secrets").rglob(".*.tmp*")]
    assert leftovers == []


def _settings_lines(site: Site) -> list[str]:
    """Строки data/settings.env без комментариев и пустых."""
    text = (site.data / "settings.env").read_text(encoding="utf-8")
    return [s for s in text.splitlines() if s.strip() and not s.lstrip().startswith("#")]


def test_first_run_creates_settings_with_write_disabled(site: Site) -> None:
    """Первый запуск кладёт data/settings.env: запись выключена, подсказка, как включить."""
    done = site.run()
    assert done.returncode == 0, done.stderr
    path = site.data / "settings.env"
    assert _settings_lines(site) == ["KASPISA_DRY_RUN=true"]
    text = path.read_text(encoding="utf-8")
    assert "docker compose up -d" in text
    assert "false" in text
    assert _mode(path) == 0o600
    assert "settings.env" in done.stdout


def test_existing_settings_are_never_overwritten(site: Site) -> None:
    """Файл владельца (запись включена, свои строки) не меняется ни содержимым, ни mtime."""
    site.data.mkdir(parents=True)
    path = site.data / "settings.env"
    path.write_text("KASPISA_DRY_RUN=false\n", encoding="utf-8")
    mtime = path.stat().st_mtime_ns
    assert site.run().returncode == 0
    assert path.read_text(encoding="utf-8") == "KASPISA_DRY_RUN=false\n"
    assert path.stat().st_mtime_ns == mtime


def test_existing_install_without_settings_gets_them_on_update(site: Site) -> None:
    """Старая установка: база и секреты есть, settings.env нет — файл появляется с true."""
    assert site.run().returncode == 0
    (site.data / "settings.env").unlink()
    site.db_exists()
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert _settings_lines(site) == ["KASPISA_DRY_RUN=true"]


def test_refused_run_does_not_create_settings(site: Site) -> None:
    """Отказ (база есть, секрета нет) не создаёт settings.env."""
    assert site.run().returncode == 0
    (site.data / "settings.env").unlink()
    site.secret("encryption_key").unlink()
    site.db_exists()
    assert site.run().returncode == 1
    assert not (site.data / "settings.env").exists()


def _cities_file(site: Site) -> Path:
    return site.data / "cities" / "cities.txt"


def test_first_run_creates_cities(site: Site) -> None:
    """Т12: справочник создаётся, в нём три города; папка 755, файл 644."""
    done = site.run()
    assert done.returncode == 0, done.stderr
    text = _cities_file(site).read_text(encoding="utf-8")
    assert [(c.city_id, c.name) for c in parse_cities(text)] == [
        ("710000000", "Астана"),
        ("750000000", "Алматы"),
        ("591010000", "Петропавловск"),
    ]
    assert _mode(site.data / "cities") == 0o755
    assert _mode(_cities_file(site)) == 0o644
    assert "cities.txt" in done.stdout


def test_existing_cities_are_never_touched(site: Site) -> None:
    """Т13: файл владельца не меняется: содержимое, mtime и режим 600."""
    (site.data / "cities").mkdir(parents=True)
    path = _cities_file(site)
    path.write_text("1 — Свой город\n", encoding="utf-8")
    path.chmod(0o600)
    mtime = path.stat().st_mtime_ns
    assert site.run().returncode == 0
    assert path.read_text(encoding="utf-8") == "1 — Свой город\n"
    assert path.stat().st_mtime_ns == mtime
    assert _mode(path) == 0o600


def test_existing_install_without_cities_gets_them_on_update(site: Site) -> None:
    """Т14: старая установка без `data/cities` получает справочник."""
    assert site.run().returncode == 0
    shutil.rmtree(site.data / "cities")
    site.db_exists()
    done = site.run()
    assert done.returncode == 0, done.stderr
    assert len(parse_cities(_cities_file(site).read_text(encoding="utf-8"))) == 3


def test_cities_folder_mode_is_fixed(site: Site) -> None:
    """Т15: пустая папка с режимом 700 получает 755 и файл внутри."""
    (site.data / "cities").mkdir(parents=True)
    (site.data / "cities").chmod(0o700)
    assert site.run().returncode == 0
    assert _mode(site.data / "cities") == 0o755
    assert _cities_file(site).is_file()


def test_refused_run_does_not_create_cities(site: Site) -> None:
    """Т16: отказ (база есть, секрета нет) — справочник не создаётся."""
    assert site.run().returncode == 0
    shutil.rmtree(site.data / "cities")
    site.secret("encryption_key").unlink()
    site.db_exists()
    assert site.run().returncode == 1
    assert not _cities_file(site).exists()
