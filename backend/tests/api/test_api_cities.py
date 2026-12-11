"""Т1–Т11: справочник городов (`kaspisa.api.cities`, `GET /api/cities`, ADR 0052)."""

import dataclasses
import logging
from pathlib import Path

import pytest
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    make_api,
    redis_client,
    redis_prefix,
    signed_in,
)

from kaspisa.api import ApiDeps
from kaspisa.api.cities import load_cities, parse_cities
from kaspisa.api.deps import ApiSettings
from kaspisa.api.schemas import CityOut

__all__ = ["api_cipher", "api_database_url", "deps", "redis_client", "redis_prefix"]

STARTER = (
    "# Города сверки для списка в настройках магазина: "
    "одна строка — один город, «код — название».\n"
    "# Код — цифры из адреса Kaspi (?c=...). "
    "После правки выполните в папке kaspisa: docker compose restart api\n"
    "710000000 — Астана\n"
    "750000000 — Алматы\n"
    "591010000 — Петропавловск\n"
)

THREE = (
    CityOut(city_id="710000000", name="Астана"),
    CityOut(city_id="750000000", name="Алматы"),
    CityOut(city_id="591010000", name="Петропавловск"),
)


def _skipped(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "cities_line_skipped" in r.getMessage()]


def test_starter_text_is_parsed(caplog: pytest.LogCaptureFixture) -> None:
    """Т1: начальный справочник — три города, пропущенных строк нет."""
    caplog.set_level(logging.DEBUG)
    assert parse_cities(STARTER) == THREE
    assert _skipped(caplog) == []


def test_crlf_spaces_tabs_and_bom(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Т2: CRLF, пробелы, табы, пустые строки и комментарий; BOM снимает чтение файла."""
    caplog.set_level(logging.DEBUG)
    text = "710000000 — Астана  \r\n\r\n\t750000000—Алматы\t\n   \n# x\n591010000 -  Петропавловск"
    assert parse_cities(text) == THREE
    assert _skipped(caplog) == []
    path = tmp_path / "cities.txt"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    assert load_cities(path) == THREE


def test_separators() -> None:
    """Т3: дефис, короткое и длинное тире, одни пробелы."""
    text = "1 - А\n2 – Б\n3—В\n4 Усть-Каменогорск"
    assert parse_cities(text) == (
        CityOut(city_id="1", name="А"),
        CityOut(city_id="2", name="Б"),
        CityOut(city_id="3", name="В"),
        CityOut(city_id="4", name="Усть-Каменогорск"),
    )


def test_bad_lines_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    """Т4: плохие строки пропускаются с номером, хорошие остаются."""
    caplog.set_level(logging.DEBUG)
    lines = [
        "710000000 — Астана",
        "Алматы — 750000000",
        "75a000000 — Б",
        "1" * 33 + " — В",
        "710000001 —",
        "710000002 — " + "Я" * 101,
        "710000003 — 123",
        "750000000 — Алматы",
    ]
    assert parse_cities("\n".join(lines)) == (
        CityOut(city_id="710000000", name="Астана"),
        CityOut(city_id="750000000", name="Алматы"),
    )
    assert _skipped(caplog) == [f"cities_line_skipped: {n}" for n in range(2, 8)]


def test_name_length_boundary() -> None:
    """Название ровно в 100 знаков принимается, в 101 пропускается."""
    assert parse_cities("1 — " + "Я" * 100) == (CityOut(city_id="1", name="Я" * 100),)
    assert parse_cities("1 — " + "Я" * 101) == ()


def test_duplicate_code_first_wins(caplog: pytest.LogCaptureFixture) -> None:
    """Т5: повтор кода пропускается, первый остаётся."""
    caplog.set_level(logging.DEBUG)
    assert parse_cities("1 — А\n1 — Б\n2 — В") == (
        CityOut(city_id="1", name="А"),
        CityOut(city_id="2", name="В"),
    )
    assert _skipped(caplog) == ["cities_line_skipped: 2"]


def test_none_and_missing_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Т6: путь не задан — тихо; файла нет — `cities_file_missing`."""
    caplog.set_level(logging.DEBUG)
    assert load_cities(None) == ()
    assert caplog.records == []
    assert load_cities(tmp_path / "нет.txt") == ()
    assert [r.getMessage() for r in caplog.records] == ["cities_file_missing"]


def test_unreadable_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Т7: cp1251 и каталог вместо файла — пустой список и класс исключения в журнале."""
    caplog.set_level(logging.DEBUG)
    broken = tmp_path / "cities.txt"
    broken.write_bytes("710000000 — Астана".encode("cp1251"))
    assert load_cities(broken) == ()
    folder = tmp_path / "dir"
    folder.mkdir()
    assert load_cities(folder) == ()
    messages = [r.getMessage() for r in caplog.records]
    assert "cities_file_unreadable: UnicodeDecodeError" in messages
    assert "cities_file_unreadable: IsADirectoryError" in messages


def test_loaded_count_and_no_names_in_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Т8: `cities_loaded: 3`; файл из плохих строк — пустой список; названий в журнале нет."""
    caplog.set_level(logging.DEBUG)
    good = tmp_path / "good.txt"
    good.write_text(STARTER, encoding="utf-8")
    assert load_cities(good) == THREE
    assert "cities_loaded: 3" in [r.getMessage() for r in caplog.records]
    caplog.clear()
    bad = tmp_path / "bad.txt"
    bad.write_text("Секретный — 1\nx\n75a — Б\n", encoding="utf-8")
    assert load_cities(bad) == ()
    assert _skipped(caplog) == [f"cities_line_skipped: {n}" for n in (1, 2, 3)]
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Секретный" not in text
    assert "Астана" not in text


async def test_endpoint_returns_list_in_order(deps: ApiDeps) -> None:
    """Т9: три города — в порядке файла; пустой справочник — `[]`."""
    custom = dataclasses.replace(deps, cities=THREE)
    client = await signed_in(custom)
    response = await client.get("/api/cities")
    assert response.status_code == 200
    assert response.json() == [
        {"city_id": "710000000", "name": "Астана"},
        {"city_id": "750000000", "name": "Алматы"},
        {"city_id": "591010000", "name": "Петропавловск"},
    ]
    empty = await signed_in(dataclasses.replace(deps, cities=()), email="b@example.com")
    response = await empty.get("/api/cities")
    assert response.status_code == 200
    assert response.json() == []


async def test_endpoint_requires_session(deps: ApiDeps) -> None:
    """Т10: без сессии — 401."""
    response = await make_api(deps).get("/api/cities")
    assert response.status_code == 401


def test_settings_cities_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Т11: переменная `KASPISA_CITIES_FILE` задаёт путь, без неё — `None`."""
    monkeypatch.delenv("KASPISA_CITIES_FILE", raising=False)
    assert ApiSettings(_env_file=None).cities_file is None
    monkeypatch.setenv("KASPISA_CITIES_FILE", "/run/kaspisa/cities/cities.txt")
    assert ApiSettings(_env_file=None).cities_file == Path("/run/kaspisa/cities/cities.txt")
