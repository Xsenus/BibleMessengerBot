"""Общая подготовка вложений для MAX и ВКонтакте."""
import io

from PIL import Image

from app.services.errors import SendError


def image_upload(data: bytes, mime: str) -> tuple[bytes, str, str]:
    """Подготовить картинку для MAX и VK: WebP не поддерживается, поэтому он перекодируется в JPEG (в БД оригинал не меняется); допустимы PNG и JPEG. Возвращает (байты, расширение, MIME)."""
    if mime == 'image/webp':
        with Image.open(io.BytesIO(data)) as source:
            buffer = io.BytesIO()
            source.convert('RGB').save(buffer, format='JPEG', quality=95)
            return buffer.getvalue(), 'jpg', 'image/jpeg'
    if mime not in {'image/png', 'image/jpeg'}:
        raise SendError('rejected')
    return data, 'png' if mime == 'image/png' else 'jpg', mime
