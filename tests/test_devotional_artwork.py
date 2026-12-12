"""Meaningful provider contracts, cost limits and authenticated backup integrity."""

import base64
from datetime import date
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from PIL import Image

from app.bot.commands import mode_name, parse_command
from app.services import artwork, cloud_backup, devotionals


def test_configuration_diagnostics_do_not_include_credentials(monkeypatch):
    from app.config import Settings

    for name in ["BOT_TOKEN", "OWNER_CLAIM_CODE", "DATABASE_URL", "ADMIN_API_KEY"]:
        monkeypatch.setenv(name, "private-fixture-" + name)
    settings = Settings.from_env(require_bot_token=False)
    assert "private-fixture-" not in repr(settings)


def jpeg():
    stream = BytesIO()
    Image.new("RGB", (256, 256), "blue").save(stream, format="JPEG")
    return stream.getvalue()


def test_context_changes_prompt_without_changing_verse():
    row = {"book_code": "PSA", "chapter": 1, "verse": 1, "text": "fixture text"}
    morning = artwork.prompt(
        row, {"title": "fixture"}, slot="morning_verse", day=date(2026, 10, 8), variant="historical"
    )
    evening = artwork.prompt(
        row, {"title": "fixture"}, slot="evening_verse", day=date(2026, 10, 8), variant="watercolor"
    )
    assert "dawn" in morning and "twilight" in evening and morning != evening
    assert "<verse>fixture text</verse>" in morning
    assert "No lettering" in morning
    assert devotionals.theme_for(date(2026, 10, 8), "morning_verse") != devotionals.theme_for(
        date(2026, 10, 15), "morning_verse"
    )


@pytest.mark.parametrize("alias,mode", [("morning", "morning_verse"), ("evening", "evening_verse")])
def test_devotional_command_modes_and_destination(alias, mode):
    assert mode_name(alias) == mode
    assert parse_command("/devotions off @example_channel").target == "@example_channel"


@pytest.mark.asyncio
async def test_openai_generation_contract_and_valid_bytes():
    image = jpeg()
    calls = []

    def response(request):
        import json

        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "data": [{"b64_json": base64.b64encode(image).decode()}],
                "usage": {"output_tokens": 100},
            },
            headers={"x-request-id": "fixture"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        data, usage, request = await artwork.generate(
            artwork.ArtSettings(key="fixture-secret"), "fixture prompt", client=client
        )
    assert data == image and request == "fixture" and usage["output_tokens"] == 100
    assert calls[0] == {
        "model": "gpt-image-2",
        "prompt": "fixture prompt",
        "n": 1,
        "quality": "medium",
        "size": "1536x1024",
        "output_format": "jpeg",
        "output_compression": 90,
    }
    assert "fixture-secret" not in repr(artwork.ArtSettings(key="fixture-secret"))


@pytest.mark.parametrize(
    "status,code,uncertain",
    [(401, "auth", False), (429, "rate_limited", False), (500, "server_uncertain", True)],
)
@pytest.mark.asyncio
async def test_provider_errors_are_classified_without_logging_body(status, code, uncertain):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"error": "SECRET"}))
    ) as client:
        with pytest.raises(artwork.GenerationError) as caught:
            await artwork.generate(artwork.ArtSettings(key="secret"), "fixture", client=client)
    assert caught.value.code == code and caught.value.uncertain == uncertain
    assert "SECRET" not in str(caught.value)


@pytest.mark.asyncio
async def test_timeout_is_uncertain_not_paid_auto_retry():
    def timeout(request):
        raise httpx.ReadTimeout("fixture")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(artwork.GenerationError) as error:
            await artwork.generate(artwork.ArtSettings(key="fixture"), "fixture", client=client)
    assert error.value.uncertain


def test_database_encryption_roundtrip_tamper_and_existing_file(tmp_path):
    original = tmp_path / "original.dump"
    original.write_bytes(b"PGDMP" + b"private-data" * 100000)
    encrypted = tmp_path / "backup.aesgcm"
    key = "ab" * 32
    cloud_backup.encrypt_file(original, encrypted, key)
    assert b"private-data" not in encrypted.read_bytes()
    restored = tmp_path / "restored.dump"
    cloud_backup.decrypt_file(encrypted, restored, key)
    assert restored.read_bytes() == original.read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        cloud_backup.decrypt_file(encrypted, restored, key)
    data = bytearray(encrypted.read_bytes())
    data[30] ^= 1
    encrypted.write_bytes(data)
    output = tmp_path / "tampered.dump"
    with pytest.raises(InvalidTag):
        cloud_backup.decrypt_file(encrypted, output, key)
    assert not output.exists() and not output.with_name(output.name + ".part").exists()


def test_cloud_copy_requires_actual_read_back_integrity():
    class S3:
        def put_object(self, **kwargs):
            self.kw = kwargs

        def head_object(self, **kwargs):
            return {"ContentLength": len(self.kw["Body"]), "Metadata": self.kw["Metadata"]}

        def get_object(self, **kwargs):
            return {"Body": BytesIO(b"WRONG")}

    with pytest.raises(ValueError, match="checksum mismatch"):
        cloud_backup.upload_checked(
            S3(), "fixture-bucket", cloud_backup.PREFIX + "images/fixture", b"correct"
        )


@pytest.mark.parametrize("tamper", [False, True])
def test_large_database_backup_uses_multipart_and_requires_full_integrity(tmp_path, tamper):
    source = tmp_path / "encrypted-backup.aesgcm"
    source.write_bytes(b"private-encrypted-fixture" * (8 * 1024**2 // 25 + 2))

    class S3:
        def upload_file(self, path, bucket, key, *, ExtraArgs, Config):
            assert Config.multipart_chunksize == 8 * 1024**2 and Config.max_concurrency == 1
            self.data = Path(path).read_bytes()
            self.metadata = ExtraArgs["Metadata"]

        def put_object(self, **kwargs):
            raise AssertionError("Large single PUT is forbidden")

        def head_object(self, **kwargs):
            return dict(ContentLength=len(self.data), Metadata=self.metadata)

        def get_object(self, **kwargs):
            return {"Body": BytesIO(b"CORRUPT" if tamper else self.data)}

    if tamper:
        with pytest.raises(ValueError, match="checksum mismatch"):
            cloud_backup.upload_checked(
                S3(), "fixture", cloud_backup.PREFIX + "database/fixture", source
            )
    else:
        receipt = cloud_backup.upload_checked(
            S3(), "fixture", cloud_backup.PREFIX + "database/fixture", source
        )
        assert receipt["byte_count"] == source.stat().st_size and receipt[
            "sha256"
        ] == cloud_backup.digest_file(source)


def test_local_retention_leaves_foreign_files_and_newest(tmp_path):
    import os

    from app.services.cloud_backup import prune_local

    foreign = tmp_path / "another-project.dump"
    foreign.write_bytes(b"foreign")
    for index in range(3):
        own = tmp_path / f"biblebot-2026100{index + 1}T000000Z-123.dump"
        own.write_bytes(b"snapshot")
        os.utime(own, (100 + index, 100 + index))
    assert prune_local(tmp_path, keep=1) == 2
    assert foreign.read_bytes() == b"foreign"
    assert (tmp_path / "biblebot-20261003T000000Z-123.dump").exists()


def test_thematic_pool_prefers_devotional_books_without_borrowing_coordinates():
    from app.services.devotionals import thematic_candidates

    narrative = {"book_code": "JDG", "chapter": 19, "verse": 6}
    wisdom = {"book_code": "PRO", "chapter": 3, "verse": 5}
    assert thematic_candidates([narrative, wisdom], set()) == [wisdom]
    assert thematic_candidates([narrative, wisdom], {("PRO", 3, 5)}) == [narrative]


def test_new_provider_secrets_are_redacted(monkeypatch):
    from app.logging import redact

    for key in ["OPENAI_API_KEY", "S3_ACCESS_KEY", "S3_SECRET_KEY", "BACKUP_ENCRYPTION_KEY"]:
        secret = "private-value-" + key
        monkeypatch.setenv(key, secret)
        assert secret not in redact("provider error " + secret)


async def test_curated_selection_does_not_scan_unrelated_verses(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import AsyncMock, Mock

    connection = AsyncMock()
    connection.transaction = Mock(return_value=nullcontext())
    connection.fetchrow.side_effect = [None, {'id': 7}]
    connection.fetch.return_value = []
    unit = dict(book_code='PSA', chapter=1, verse=1, text='synthetic')
    readings = devotionals.readings
    monkeypatch.setattr(readings, 'daily', AsyncMock(return_value=None))
    monkeypatch.setattr(readings, 'units', AsyncMock(return_value=[dict(unit, reading_rows=[unit])]))
    edition = dict(readings.catalog(), id=1)

    result = await devotionals.selection(connection, edition, 101, date(2026, 1, 1), 'morning_verse')

    assert result == {'id': 7}
    assert connection.fetch.await_count == 1
    assert 'daily_verse_selections' in connection.fetch.await_args.args[0]
    assert connection.fetchrow.await_args.args[5:9] == ('PSA', 1, 1, 'synthetic')
