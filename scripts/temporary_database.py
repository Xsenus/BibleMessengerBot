"""Изолированные PostgreSQL-базы для pytest и замера рассылки на существующем сервере."""
from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from uuid import uuid4

import asyncpg


def database_urls(name: str) -> tuple[str, str]:
    """Выбрать тестовое подключение и заменить только имя базы без переопределений через query."""
    original = os.getenv('TEST_DATABASE_URL') or os.environ['DATABASE_URL']
    try:
        parsed = urlsplit(original)
        if (parsed.scheme not in {'postgres', 'postgresql'} or not parsed.hostname or parsed.fragment
                or any(key.lower() in {'database', 'dbname', 'host', 'hostaddr', 'port', 'user', 'password'}
                       for key, _ in parse_qsl(parsed.query, keep_blank_values=True))):
            raise ValueError
        return original, urlunsplit(parsed._replace(path='/' + name))
    except ValueError:
        raise ValueError('Expected a PostgreSQL test URL without connection overrides') from None


async def _drop_database(admin: asyncpg.Connection, name: str) -> None:
    """Повторить удаление только при временном конфликте прав с фоновым процессом autovacuum."""
    for attempt in range(20):
        try:
            await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
            return
        except asyncpg.InsufficientPrivilegeError:
            if attempt == 19:
                raise
            await asyncio.sleep(0.25)


@asynccontextmanager
async def temporary_database(purpose: str = 'test') -> AsyncIterator[str]:
    """Создать БД с уникальным именем, отдать URL и удалить только после успешного CREATE."""
    if purpose not in {'test', 'cli_test', 'load'}:
        raise ValueError('Unknown database purpose')
    name = f'biblebot_{purpose}_{uuid4().hex}'
    original, dsn = database_urls(name)
    admin = await asyncpg.connect(original, timeout=15)
    try:
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        try:
            yield dsn
        finally:
            await _drop_database(admin, name)
    finally:
        await admin.close()
