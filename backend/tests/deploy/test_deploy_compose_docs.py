"""Т44–Т46: документы и агентские файлы пути через `compose.yml`. База и сеть не нужны."""

from __future__ import annotations

import re

from deploy_testing import REPO

INSTALLER = REPO / "public-root" if (REPO / "public-root").is_dir() else REPO
URL = "https://github.com/onezonedata/kaspisa/releases/latest/download/compose.yml"


def _install_local_section() -> str:
    """Раздел «1. Локально» до раздела «1а»."""
    text = (REPO / "docs" / "install.md").read_text(encoding="utf-8")
    start = text.index("## 1. Локально")
    return text[start : text.index("## 1а.", start)]


def _rule(name: str) -> str:
    """Текст правила агента от `А<N>.` до следующего правила."""
    text = (INSTALLER / "AGENTS.md").read_text(encoding="utf-8")
    match = re.search(rf"^{name}\. .*$", text, flags=re.MULTILINE)
    assert match is not None, name
    return match.group(0)


def test_t44_install_md_local_section_commands() -> None:
    """Т44: установка, обновление, остановка, восстановление, копия и откат в разделе «1»."""
    section = _install_local_section()
    for tool in ("curl.exe", "curl"):
        command = f"mkdir kaspisa; cd kaspisa; {tool} -fLO {URL}; docker compose up -d"
        assert command in section, tool
    assert "releases/latest/download/compose.yml" in section
    assert "http://localhost:3000" in section
    assert "docker compose stop" in section
    assert "docker compose up -d" in section
    update = re.search(
        r"docker compose stop api worker\n\s*curl\.exe -fLO \S+\n\s*docker compose up -d",
        section,
    )
    assert update is not None
    assert re.search(r"домашн\w+ папк", section)
    for folder in ("Документ", "Рабочего стола", "OneDrive"):
        assert folder in section, folder
    restore = section.index("docker compose run --rm restore ИМЯ.dump\n")
    # Восстановление — одна команда: перезапуск api и worker не нужен.
    assert section[restore:].lstrip().splitlines()[1].strip() == "```"
    assert "restart api worker" not in section
    assert "as-owner.sh" in section
    assert "bash /opt/kaspisa/deploy/backup.sh manual" in section
    rollback = section[section.index("Откат версии") :]
    assert re.search(r"1\. `docker compose stop api worker`", rollback)
    assert rollback.index("stop api worker") < rollback.index("restore")
    # Т61: ключ — файл, перенос на новый компьютер описан.
    assert "data/secrets/encryption_key/encryption_key" in section
    assert "Перенос на новый компьютер" in section
    assert "docker volume rm kaspisa-local_pgdata" in section
    assert "страницу «Ключ шифрования»" not in section
    assert "страница «Ключ шифрования»" not in section
    transfer = section[section.index("Перенос на новый компьютер") :]
    run_restore = transfer.index("docker compose run --rm restore")
    assert transfer.index("docker compose up -d") < run_restore


def test_t44_install_md_unverified_mentions_selinux_and_keeps_wsl() -> None:
    """Т44: SELinux — в «Что не проверено»; путь через WSL и `install.sh` остаётся."""
    text = (REPO / "docs" / "install.md").read_text(encoding="utf-8")
    unverified = text[text.index("## Что не проверено") :]
    assert "SELinux" in unverified
    assert "## 1а. Локально через WSL и install.sh" in text
    assert "install.sh" in text[text.index("## 1а.") :]


def test_t45_agents_rules_for_compose_install() -> None:
    """Т45: запреты А1, А2, А3, А7, А8 охватывают путь через `compose.yml`."""
    a1 = _rule("А1")
    assert "data/secrets" in a1
    assert "data/backups/*.dump" in a1
    a2 = _rule("А2")
    assert "data/settings.env" in a2
    assert "data/secrets" in a2
    assert "`.env`" in a2
    assert "compose.yml" in a2
    assert "скачивани" in a2
    a3 = _rule("А3")
    assert "KASPISA_DRY_RUN=false" in a3
    assert "data/settings.env" in a3
    assert "решение владельца" in a3
    a8 = _rule("А8")
    assert "docker compose run --rm restore" in a8
    a7 = _rule("А7")
    for command in (
        "make show-key",
        "docker compose config",
        "docker compose convert",
        "docker inspect",
        "docker run",
        "docker cp",
        "kaspisa.api.add_user",
        "kaspisa.api.reset_token",
    ):
        assert command in a7, command
    # Т59: показа ключа в интерфейсе нет, страницы «Ключ шифрования» нет.
    assert "/api/encryption-key/reveal" not in a7
    assert "reveal" not in a7
    assert "Ключ шифрования" not in a7


def test_t45_skills_mention_compose_path() -> None:
    """Т45: скиллы установки, обновления и копии описывают путь через `compose.yml`."""
    for skill in ("kaspisa-install", "kaspisa-update", "kaspisa-backup"):
        text = (INSTALLER / ".claude" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
        assert "compose.yml" in text, skill
    update = (INSTALLER / ".claude" / "skills" / "kaspisa-update" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "docker compose stop api worker" in update
    assert "curl.exe -fLO" in update
    backup = (INSTALLER / ".claude" / "skills" / "kaspisa-backup" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "docker compose run --rm restore ИМЯ.dump" in backup
    assert "restart api worker" not in backup
    # Т62: шаг e установки — копия папки `data`, а не страница с ключом.
    install = (INSTALLER / ".claude" / "skills" / "kaspisa-install" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    step_e = re.search(r"^e\. .*$", install, flags=re.MULTILINE)
    assert step_e is not None
    assert "копию папки `data`" in step_e.group(0)
    assert "Ключ шифрования" not in step_e.group(0)
    assert "странице" not in step_e.group(0)


def test_t46_deploy_and_security_docs_describe_secrets() -> None:
    """Т46: расположение секретов, показ ключа и совет хранить `secrets` и `backups` раздельно."""
    deploy = (REPO / "docs" / "deploy.md").read_text(encoding="utf-8")
    assert "не храните `data/secrets` и `data/backups` вместе" in deploy
    # В зеркале установщика документа по безопасности нет: он остаётся в закрытом репозитории.
    security_path = REPO / "docs" / "security.md"
    if not security_path.exists():
        return
    security = security_path.read_text(encoding="utf-8")
    for name, text in (("deploy.md", deploy), ("security.md", security)):
        assert "data/secrets" in text, name
        assert "data/backups" in text, name
        assert "data/secrets/encryption_key/encryption_key" in text, name
        assert "encryption-key/reveal" not in text, name
    assert "Ключ по HTTP не отдаётся" in security
    assert "Храните их раздельно" in security
    assert "Каждый сервис подключает только свои папки секретов" in security


def test_local_section_write_mode_and_update_steps() -> None:
    """Раздел «1»: как включить запись цен и как узнать о выпуске и обновиться."""
    section = _install_local_section()
    write = section[section.index("### Запись цен") :]
    write = write[: write.index("\n### ", 1)]
    # Файл создаёт setup со строкой true; владелец меняет её на false.
    assert "data/settings.env" in write
    assert "KASPISA_DRY_RUN=false" in write
    assert "при первом запуске kaspisa создаёт его" in write
    assert 'Set-Content -Path data\\settings.env -Value "KASPISA_DRY_RUN=false"' in write
    assert "echo KASPISA_DRY_RUN=false > data/settings.env" in write
    assert "docker compose up -d" in write
    assert "dry_run=False" in write
    assert "«работает»" in write
    assert "KASPISA_DRY_RUN=true" in write
    update = section[section.index("### Обновление") :]
    update = update[: update.index("\n### ", 1)]
    assert "Вышла версия" in update
    assert "https://github.com/onezonedata/kaspisa/releases" in update
    assert re.search(
        r"docker compose stop api worker\n\s*curl\.exe -fLO \S+\n\s*docker compose up -d", update
    )
    assert "data/backups" in update
    # Команды — в папке с compose.yml, не внутри data (иначе setup не найдёт секреты).
    assert "cd ~/kaspisa" in update
    assert "не запускайте команды внутри `data`" in update
    # Что остаётся после обновления: данные, папка data и settings.env.
    assert "settings.env" in update
    deploy = (REPO / "docs" / "deploy.md").read_text(encoding="utf-8")
    eight = deploy[deploy.index("## 8. Запись цен") : deploy.index("## 9.")]
    assert "data/settings.env" in eight
