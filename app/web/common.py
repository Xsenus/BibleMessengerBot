"""Общие проверки для операций панели администратора."""
from typing import Any

from fastapi import HTTPException

from app.services import secrets_box


async def owner_id(conn: Any) -> int:
    """Найти активного владельца для действия от его имени или отклонить запрос."""
    found = await conn.fetchval('SELECT telegram_user_id FROM telegram_users WHERE is_owner AND NOT is_blocked ORDER BY created_at LIMIT 1')
    if found is None:
        raise HTTPException(409, 'owner_not_set')
    return found


def need_secrets() -> None:
    """Запретить сохранение ключей и адресов прокси без ключа шифрования."""
    if not secrets_box.configured():
        raise HTTPException(409, 'secrets_key_missing')
