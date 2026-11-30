"""Пул переживает разрыв соединений: восстановление копии рвёт их без перезапуска процессов."""

from __future__ import annotations

from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import create_async_engine

from kaspisa.db import Database


async def _terminate_other_backends(database_url: str) -> int:
    """Оборвать все чужие соединения тестовой базы, как `restore.sh` (pg_terminate_backend)."""
    engine = create_async_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(
                text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid()"
                )
            )
            return int(result.scalar_one())
    finally:
        await engine.dispose()


async def test_query_after_terminated_connections_succeeds(
    committed_database: Database, database_url: str
) -> None:
    # Первый запрос кладёт соединение в пул.
    async with committed_database.system() as scope:
        assert await scope.has_users() in (True, False)

    assert await _terminate_other_backends(database_url) >= 1

    # Следующий запрос берёт из пула оборванное соединение; без проверки перед выдачей — ошибка.
    async with committed_database.system() as scope:
        assert await scope.find_user_by_email("nobody@example.kz") is None
