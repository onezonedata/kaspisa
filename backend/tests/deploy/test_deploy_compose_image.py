"""Т12 (часть образов): `deploy/db.Dockerfile` и строка `backend/Dockerfile`."""

from __future__ import annotations

import re

from compose_testing import COMPOSE_DIR, SECRETS_ENV_SH
from deploy_testing import REPO


def _instructions(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def test_db_dockerfile_copies_scripts_into_postgres_image() -> None:
    lines = _instructions((REPO / "deploy" / "db.Dockerfile").read_text(encoding="utf-8"))
    assert lines[0] == "FROM postgres:17"
    text = "\n".join(lines)
    assert re.search(
        r"^COPY postgres/10-roles\.sql postgres/grants\.sql /docker-entrypoint-initdb\.d/$",
        text,
        re.M,
    )
    assert "COPY backup.sh /opt/kaspisa/deploy/backup.sh" in lines
    assert "COPY postgres/grants.sql /opt/kaspisa/deploy/postgres/grants.sql" in lines
    assert "COPY compose/*.sh /opt/kaspisa/deploy/compose/" in lines


def test_db_dockerfile_sources_exist_in_build_context() -> None:
    """Контекст сборки — `deploy/`: все исходные файлы COPY должны лежать в нём."""
    context = REPO / "deploy"
    assert (context / "postgres" / "10-roles.sql").is_file()
    assert (context / "postgres" / "grants.sql").is_file()
    assert (context / "backup.sh").is_file()
    for name in ("setup", "db-entrypoint", "db-health", "as-owner", "pre-migrate", "restore"):
        assert (COMPOSE_DIR / f"{name}.sh").is_file(), name


def test_backend_dockerfile_copies_docker_folder() -> None:
    lines = _instructions((REPO / "backend" / "Dockerfile").read_text(encoding="utf-8"))
    assert "COPY docker ./docker" in lines
    assert SECRETS_ENV_SH.is_file()
