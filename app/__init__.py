"""Версия приложения из того же файла, который использует выпуск релиза."""
import re
from pathlib import Path


def read_version(root: Path) -> str | None:
    """Прочитать безопасную метку версии из каталога сборки, если она доступна."""
    try:
        value = (root / 'VERSION').read_text(encoding='utf-8')[:80].strip()
    except OSError:
        return None
    return value if re.fullmatch(r'[0-9][A-Za-z0-9.+_-]{0,39}', value) else None


__version__ = read_version(Path(__file__).resolve().parents[1]) or 'unknown'
