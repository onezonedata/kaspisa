"""Т64 этапа 28: `ReleaseCheck.published_at` - дата публикации выпуска (ADR 0044)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from typing import Any

import pytest
import respx
from api_testing import (
    api_cipher,
    api_database_url,
    deps,
    redis_client,
    redis_prefix,
    signed_in,
)

from kaspisa.api import ApiDeps
from kaspisa.api.version import ReleaseCheck

__all__ = ["api_cipher", "api_database_url", "deps", "redis_client", "redis_prefix"]

URL = "https://api.github.com/repos/owner/kaspisa/releases/latest"


async def _get(body: dict[str, Any]) -> ReleaseCheck:
    check = ReleaseCheck("owner/kaspisa", "1.0.0")
    with respx.mock() as mock:
        mock.get(URL).respond(json=body)
        version = await check.get()
    assert version.latest == "1.2.0"
    assert version.update_available is True
    return check


async def test_published_at_is_parsed_with_zone() -> None:
    check = await _get({"tag_name": "v1.2.0", "published_at": "2026-12-07T10:05:00Z"})
    assert check.published_at == datetime(2026, 12, 7, 10, 5, tzinfo=UTC)
    assert check.published_at is not None
    assert check.published_at.utcoffset() is not None


@pytest.mark.parametrize(
    "value",
    [None, 12345, "yesterday", "", "2026-12-07T10:05:00", ["2026-12-07T10:05:00Z"]],
    ids=["null", "number", "garbage", "empty", "no_zone", "list"],
)
async def test_bad_published_at_gives_none_and_version_still_found(value: Any) -> None:
    check = await _get({"tag_name": "v1.2.0", "published_at": value})
    assert check.published_at is None


async def test_missing_published_at_gives_none() -> None:
    check = await _get({"tag_name": "v1.2.0"})
    assert check.published_at is None


async def test_published_at_is_none_before_first_get_and_without_repo() -> None:
    assert ReleaseCheck("owner/kaspisa", "1.0.0").published_at is None
    empty = ReleaseCheck("", "1.0.0")
    await empty.get()
    assert empty.published_at is None


async def test_failed_fetch_leaves_no_date() -> None:
    check = ReleaseCheck("owner/kaspisa", "1.0.0")
    with respx.mock() as mock:
        mock.get(URL).respond(500)
        await check.get()
    assert check.published_at is None


async def test_endpoint_body_does_not_contain_date(deps: ApiDeps) -> None:
    check = ReleaseCheck("owner/kaspisa", "1.0.0")
    custom = dataclasses.replace(deps, release_check=check)
    client = await signed_in(custom)
    with respx.mock() as mock:
        mock.get(URL).respond(json={"tag_name": "v1.2.0", "published_at": "2026-12-07T10:05:00Z"})
        response = await client.get("/api/version")
    assert response.status_code == 200
    assert set(response.json()) == {
        "current",
        "latest",
        "update_available",
        "release_url",
        "install_method",
    }
