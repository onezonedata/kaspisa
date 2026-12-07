"""Журнал действий владельца (ADR 0024, ADR 0046): события арендатора с отбором и подгрузкой."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from kaspisa.api.deps import CurrentPrincipal, Deps
from kaspisa.api.schemas import OwnerEventOut
from kaspisa.db import OwnerEventKind

router = APIRouter(prefix="/api/events")

EVENTS_LIMIT = 200  # размер страницы по умолчанию и предел (ADR 0046)
PAGE_MAX = 200
ID_MAX = 2**63 - 1  # предел `BIGINT`: больший курсор не дойдёт до базы


@router.get("")
async def list_events(
    principal: CurrentPrincipal,
    deps: Deps,
    kind: OwnerEventKind | None = None,
    before: Annotated[int | None, Query(ge=1, le=ID_MAX)] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = EVENTS_LIMIT,
) -> list[OwnerEventOut]:
    """`before` - `id` события-курсора: отдаются события строго старше него."""
    async with deps.database.tenant(principal.tenant_id) as scope:
        events = await scope.owner_events.list_recent(limit, kind=kind, before_id=before)
    return [OwnerEventOut.model_validate(event, from_attributes=True) for event in events]
