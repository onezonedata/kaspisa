"""Справочник городов сверки: файл `cities.txt`, читается при запуске API (ADR 0052)."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from fastapi import APIRouter

from kaspisa.api.deps import CurrentPrincipal, Deps
from kaspisa.api.schemas import CityOut

logger = logging.getLogger("kaspisa.api")

router = APIRouter(prefix="/api")

_LINE = re.compile(r"^([0-9]{1,32})(?:\s*[-–—]\s*|\s+)(.+)$")
_MAX_NAME = 100


def _valid_name(name: str) -> bool:
    return 1 <= len(name) <= _MAX_NAME and name.isprintable() and any(ch.isalpha() for ch in name)


def parse_cities(text: str) -> tuple[CityOut, ...]:
    """Города из текста «код — название» в порядке файла.

    Плохие строки и повторы кода пропускаются; в журнал идёт только номер строки.
    """
    result: list[CityOut] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE.match(line)
        name = match[2].strip() if match else ""
        if match is None or not _valid_name(name) or match[1] in seen:
            logger.warning("cities_line_skipped: %d", number)
            continue
        seen.add(match[1])
        result.append(CityOut(city_id=match[1], name=name))
    return tuple(result)


def load_cities(path: Path | None) -> tuple[CityOut, ...]:
    """Читает справочник; без файла или при сбое чтения - пустой, исключений не бросает."""
    if path is None:
        return ()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        logger.warning("cities_file_missing")
        return ()
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("cities_file_unreadable: %s", type(exc).__name__)
        return ()
    cities = parse_cities(text)
    logger.info("cities_loaded: %d", len(cities))
    return cities


@router.get("/cities")
async def list_cities(principal: CurrentPrincipal, deps: Deps) -> list[CityOut]:
    """Справочник городов; нужна сессия.

    Справочник общий для установки и данных арендатора не содержит, поэтому фильтра
    по арендатору здесь нет.
    """
    return list(deps.cities)
