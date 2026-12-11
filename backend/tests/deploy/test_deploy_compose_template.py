"""Т1–Т11, Т13: шаблон `compose.yml`, `render.sh` и `release.yml` (разбор YAML, docker не нужен)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from compose_testing import BASH, COMPOSE_DIR, base_env, run
from deploy_testing import REPO, docker_compose_available

RENDER = COMPOSE_DIR / "render.sh"
TEMPLATE = COMPOSE_DIR / "compose.template.yml"
RELEASE = REPO / ".github" / "workflows" / "release.yml"
VERSION = "v1.2.3"
PREFIX = "ghcr.io/onezonedata"

SECRETS = {
    "setup": set(),
    "db": {"postgres_password", "db_owner_password", "db_app_password"},
    "redis": set(),
    "pre-migrate": {"db_owner_password"},
    "migrate": {"db_owner_password"},
    "api": {"encryption_key", "db_app_password"},
    "worker": {"encryption_key", "db_app_password"},
    "web": set(),
    "backup": {"db_owner_password"},
    "restore": {"postgres_password"},
}


def render(*args: str, template: Path | None = None) -> subprocess.CompletedProcess[str]:
    extra = {"KASPISA_COMPOSE_TEMPLATE": str(template)} if template else {}
    return run([BASH, str(RENDER), *args], base_env(**extra))


@pytest.fixture(scope="module")
def text() -> str:
    done = render(VERSION)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture(scope="module")
def config(text: str) -> dict[str, Any]:
    loaded = yaml.safe_load(text)
    assert isinstance(loaded, dict)
    return loaded


@pytest.fixture(scope="module")
def services(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = config["services"]
    return result


def _mounts(service: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Подключения: (источник, назначение, режим)."""
    result = []
    for volume in service.get("volumes", []):
        assert isinstance(volume, str), volume
        parts = volume.split(":")
        result.append((parts[0], parts[1], parts[2] if len(parts) > 2 else "rw"))
    return result


def _depends(service: dict[str, Any]) -> dict[str, str]:
    raw = service.get("depends_on", {})
    assert isinstance(raw, dict)
    return {name: item["condition"] for name, item in raw.items()}


def test_t1_rendered_images_and_name(text: str, config: dict[str, Any], services: Any) -> None:
    assert config["name"] == "kaspisa-local"
    assert "@" not in text
    images = {name: s["image"] for name, s in services.items()}
    assert images["web"] == f"{PREFIX}/kaspisa-web:{VERSION}"
    assert images["api"] == images["worker"] == images["migrate"]
    assert images["api"] == f"{PREFIX}/kaspisa-backend:{VERSION}"
    for name in ("setup", "db", "pre-migrate", "backup", "restore"):
        assert images[name] == f"{PREFIX}/kaspisa-db:{VERSION}", name
    assert images["redis"] == "redis:7"
    assert services["web"]["ports"] == ["127.0.0.1:3000:3000"]
    assert text.startswith(f"# kaspisa {VERSION}. Не правьте")


def test_t2_no_build(services: Any) -> None:
    assert all("build" not in s for s in services.values())


def test_t3_host_mounts_are_data_only(services: Any) -> None:
    for name, service in services.items():
        for source, _, mode in _mounts(service):
            if not source.startswith((".", "/")):
                continue  # именованный том
            if name == "setup" and source == ".":
                assert mode == "ro"
                continue
            if name == "setup" and source == "./data":
                continue
            assert source.startswith("./data/"), (name, source)
            if source.startswith("./data/secrets/"):
                assert mode == "ro", (name, source)
    for bad in ("./deploy", "./backend", "./frontend", "./backups"):
        for service in services.values():
            assert all(not s.startswith(bad) for s, _, _ in _mounts(service))


def test_t4_no_substitutions(text: str) -> None:
    assert "$" not in text.replace("$$", "")


def test_t5_each_service_sees_only_its_secrets(services: Any) -> None:
    assert set(services) == set(SECRETS)
    for name, service in services.items():
        seen = set()
        for source, target, _ in _mounts(service):
            if source.startswith("./data/secrets/"):
                folder = source.removeprefix("./data/secrets/")
                assert "/" not in folder
                assert target == f"/run/secrets/{folder}", (name, target)
                seen.add(folder)
            assert source != "./data/secrets"
        assert seen == SECRETS[name], name
    whole_data = [n for n, s in services.items() if any(m[0] == "./data" for m in _mounts(s))]
    assert whole_data == ["setup"]


def test_t19_cities_folder_is_mounted_only_into_api(services: Any) -> None:
    """Т19: справочник городов — папка `./data/cities` только в `api` (и весь `./data` в setup)."""
    assert ("./data/cities", "/run/kaspisa/cities", "ro") in _mounts(services["api"])
    assert services["api"]["environment"]["KASPISA_CITIES_FILE"] == (
        "/run/kaspisa/cities/cities.txt"
    )
    others = [
        name
        for name, s in services.items()
        if name not in ("api", "setup") and any(m[0] == "./data/cities" for m in _mounts(s))
    ]
    assert others == []


def test_t5_file_variables_point_into_mounted_secrets(services: Any) -> None:
    for name, service in services.items():
        mounted = {target for _, target, _ in _mounts(service)}
        for key, value in (service.get("environment") or {}).items():
            if key.endswith("_FILE"):
                folder = str(value).rsplit("/", 1)[0]
                assert folder in mounted, (name, key)


def test_t6_start_order(services: Any) -> None:
    assert _depends(services["db"]) == {"setup": "service_completed_successfully"}
    assert _depends(services["pre-migrate"]) == {"db": "service_healthy"}
    assert _depends(services["migrate"]) == {
        "db": "service_healthy",
        "pre-migrate": "service_completed_successfully",
    }
    for name in ("api", "worker"):
        deps = _depends(services[name])
        assert deps["migrate"] == "service_completed_successfully"
        assert deps["redis"] == "service_healthy"
    assert _depends(services["web"]) == {"api": "service_healthy"}
    assert _depends(services["backup"]) == {"db": "service_healthy"}
    assert _depends(services["restore"]) == {"db": "service_healthy"}
    assert "depends_on" not in services["setup"] and "depends_on" not in services["redis"]


def test_t7_literals(config: dict[str, Any], services: Any) -> None:
    api_env = services["api"]["environment"]
    assert api_env["KASPISA_INSTALL_METHOD"] == "compose"
    assert api_env["KASPISA_MODE"] == "local"
    assert api_env["KASPISA_UPDATE_REPO"] == "onezonedata/kaspisa"
    assert api_env["KASPISA_DB_USER"] == "kaspisa_app"
    worker = services["worker"]
    assert "KASPISA_DRY_RUN" not in worker["environment"]
    assert worker["env_file"] == [{"path": "./data/settings.env", "required": False}]
    assert "env_file" not in services["api"]
    assert services["pre-migrate"]["environment"]["KASPISA_VERSION"] == VERSION
    assert services["migrate"]["environment"]["KASPISA_DB_USER"] == "kaspisa"
    for name in ("pre-migrate", "backup"):
        env = services[name]["environment"]
        assert (env["PGHOST"], env["PGUSER"], env["PGDATABASE"]) == ("db", "kaspisa", "kaspisa")
    env = services["restore"]["environment"]
    assert (env["PGHOST"], env["PGUSER"], env["PGDATABASE"]) == ("db", "postgres", "kaspisa")
    assert all(p.startswith("127.0.0.1:") for p in services["web"]["ports"])
    assert "caddy" not in services
    assert "edge" not in (config.get("networks") or {})
    for service in services.values():
        assert "edge" not in (service.get("networks") or [])
        assert "ports" not in service or service is services["web"]
    assert "db-health.sh" in " ".join(services["db"]["healthcheck"]["test"])
    secret_file = services["db"]["environment"]["POSTGRES_PASSWORD_FILE"]
    assert secret_file.endswith("/postgres_password/postgres_password")


def test_t8_entrypoints_and_restart(services: Any) -> None:
    restore = services["restore"]
    assert restore["profiles"] == ["restore"]
    joined = " ".join(restore["entrypoint"])
    assert "compose/as-owner.sh bash /opt/kaspisa/deploy/compose/restore.sh" in joined
    assert restore["command"] == []
    for name in ("backup", "pre-migrate"):
        assert services[name]["entrypoint"][1].endswith("/compose/as-owner.sh"), name
    for name in ("migrate", "api", "worker"):
        assert services[name]["entrypoint"] == ["sh", "docker/secrets-env.sh"], name
    assert services["db"]["entrypoint"][1].endswith("/compose/db-entrypoint.sh")
    assert services["setup"]["entrypoint"][1].endswith("/compose/setup.sh")
    for name in ("setup", "pre-migrate", "migrate", "restore"):
        assert services[name]["restart"] == "no", name
    for name in ("db", "redis", "api", "worker", "web", "backup"):
        assert services[name]["restart"] == "unless-stopped", name
    for name, service in services.items():
        if name != "restore":
            assert "profiles" not in service


def test_t8_referenced_scripts_exist(services: Any) -> None:
    for service in services.values():
        for word in service.get("entrypoint", []) + service.get("command", []):
            if word.startswith("/opt/kaspisa/deploy/compose/"):
                assert (COMPOSE_DIR / Path(word).name).is_file(), word
            if word == "/opt/kaspisa/deploy/backup.sh":
                assert (REPO / "deploy" / "backup.sh").is_file()
            if word.startswith("docker/"):
                assert (REPO / "backend" / word).is_file(), word


@pytest.mark.parametrize("version", ["1.2.3", "v1.2", "v1.2.3-rc", "", "v1.2.3 "])
def test_t9_bad_version(version: str) -> None:
    assert render(version).returncode == 1


@pytest.mark.parametrize("prefix", ["ghcr.io/a$b", "ghcr.io/a b", "", "-x"])
def test_t9_bad_prefix(prefix: str) -> None:
    assert render(VERSION, prefix).returncode == 1


@pytest.mark.parametrize("port", ["abc", "123456", "0", "70000", ""])
def test_t9_bad_port(port: str) -> None:
    assert render(VERSION, PREFIX, port).returncode == 1


def test_t9_leftover_placeholder_is_an_error(tmp_path: Path) -> None:
    copy = tmp_path / "template.yml"
    copy.write_text(TEMPLATE.read_text(encoding="utf-8") + "# @UNKNOWN@\n", encoding="utf-8")
    done = render(VERSION, template=copy)
    assert done.returncode == 1
    assert done.stdout == ""


def test_t9_without_arguments_is_usage_error() -> None:
    assert render().returncode == 2


def test_t10_custom_prefix_and_port() -> None:
    done = render(VERSION, "kaspisa-s26", "3400")
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load(done.stdout)
    assert config["services"]["web"]["ports"] == ["127.0.0.1:3400:3000"]
    assert config["services"]["db"]["image"] == f"kaspisa-s26/kaspisa-db:{VERSION}"


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = job["steps"]
    return steps


def test_t11_release_workflow() -> None:
    workflow = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))
    images = _steps(workflow["jobs"]["images"])
    builds = [s for s in images if str(s.get("uses", "")).startswith("docker/build-push-action")]
    assert len(builds) == 3
    first = builds[0]["with"]
    assert first["context"] == "deploy"
    assert first["file"] == "deploy/db.Dockerfile"
    assert first["platforms"] == "linux/amd64,linux/arm64"
    assert first["push"] is True
    assert first["tags"] == "ghcr.io/${{ env.OWNER }}/kaspisa-db:${{ env.TAG }}"

    job = workflow["jobs"]["release"]
    assert job["permissions"]["contents"] == "write"
    # Образы проверяются без входа: непубличный пакет не должен дать выпуск.
    assert not any("login-action" in str(s.get("uses", "")) for s in _steps(job))
    commands = [s["run"] for s in _steps(job) if "run" in s]
    joined = "\n".join(commands)

    def at(needle: str) -> int:
        positions = [i for i, c in enumerate(commands) if needle in c]
        assert positions, needle
        return positions[0]

    render_at = at('bash deploy/compose/render.sh "$TAG" "ghcr.io/$OWNER" > compose.yml')
    config_at = at("docker compose -f compose.yml config --quiet")
    manifest_at = at("docker manifest inspect")
    create_at = at('gh release create "$TAG" compose.yml')
    assert render_at < config_at < manifest_at < create_at
    for image in ("backend", "web", "db"):
        assert image in commands[manifest_at]
    assert "--verify-tag" in joined
    assert 'gh release upload "$TAG" compose.yml --clobber' in joined
    assert "gh release view" in joined


def test_t13_rendered_file_passes_compose_config_quiet(text: str, tmp_path: Path) -> None:
    if not docker_compose_available():
        pytest.skip("нет docker compose")
    docker = shutil.which("docker")
    assert docker is not None
    (tmp_path / "compose.yml").write_text(text, encoding="utf-8")
    done = subprocess.run(  # noqa: S603
        [docker, "compose", "-f", str(tmp_path / "compose.yml"), "config", "--quiet"],
        capture_output=True,
        check=False,
        timeout=60,
        cwd=tmp_path,
    )
    assert done.returncode == 0
