"""Контракт временных баз без подключения к серверу."""
from unittest.mock import AsyncMock

import pytest

from scripts import temporary_database as databases


@pytest.mark.parametrize('option', ['database', 'dbname', 'db%6Eame', 'host', 'port', 'user', 'password'])
async def test_ambiguous_url_rejected_before_connect(monkeypatch, option):
    connect = AsyncMock()
    monkeypatch.setattr(databases.asyncpg, 'connect', connect)
    monkeypatch.setenv('TEST_DATABASE_URL', f'postgresql://test.invalid/base?{option}=private-fixture')
    with pytest.raises(ValueError) as error:
        async with databases.temporary_database():
            pytest.fail('unexpected database')
    assert 'private-fixture' not in str(error.value)
    connect.assert_not_awaited()


async def test_failed_create_never_drops_existing_database(monkeypatch):
    admin = AsyncMock()
    admin.execute.side_effect = RuntimeError('create failed')
    monkeypatch.setattr(databases.asyncpg, 'connect', AsyncMock(return_value=admin))
    monkeypatch.setenv('TEST_DATABASE_URL', 'postgresql://test.invalid/postgres')
    with pytest.raises(RuntimeError, match='create failed'):
        async with databases.temporary_database('cli_test'):
            pytest.fail('unexpected database')
    admin.execute.assert_awaited_once()
    assert admin.execute.await_args.args[0].startswith('CREATE DATABASE')
    admin.close.assert_awaited_once()


async def test_cleanup_after_failure_uses_only_created_database(monkeypatch):
    admin = AsyncMock()
    connect = AsyncMock(return_value=admin)
    monkeypatch.setattr(databases.asyncpg, 'connect', connect)
    monkeypatch.setenv('DATABASE_URL', 'postgresql://unused.invalid/base')
    original = 'postgresql://test.invalid:5433/postgres?sslmode=require'
    monkeypatch.setenv('TEST_DATABASE_URL', original)
    with pytest.raises(RuntimeError, match='fixture'):
        async with databases.temporary_database() as dsn:
            name = databases.urlsplit(dsn).path[1:]
            assert name.startswith('biblebot_test_')
            assert dsn == original.replace('/postgres?', f'/{name}?')
            raise RuntimeError('fixture')
    connect.assert_awaited_once_with(original, timeout=15)
    assert [call.args[0] for call in admin.execute.await_args_list] == [
        f'CREATE DATABASE "{name}" TEMPLATE template0', f'DROP DATABASE "{name}" WITH (FORCE)']
    admin.close.assert_awaited_once()
