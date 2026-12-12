"""Стабильный выбор утреннего и вечернего чтения для издания с замороженным планом на день."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from app.services import readings
from app.services.locks import chat_lock

SLOTS = ("morning_verse", "evening_verse")
VARIANTS = ("historical", "symbolic", "watercolor")
DEVOTIONAL_BOOKS = frozenset(
    [
        "PSA",
        "PRO",
        "MAT",
        "MRK",
        "LUK",
        "JHN",
        "ROM",
        "1CO",
        "2CO",
        "GAL",
        "EPH",
        "PHP",
        "COL",
        "1TH",
        "2TH",
        "1TI",
        "2TI",
        "TIT",
        "PHM",
        "HEB",
        "JAS",
        "1PE",
        "2PE",
        "1JN",
        "2JN",
        "3JN",
    ]
)


def thematic_candidates(candidates, blocked):
    """Отфильтровать кандидатов: убрать недавно использованные, предпочесть книги для размышления (Псалмы, Притчи, Евангелия, Послания)."""
    available = [r for r in candidates if coordinates(r) not in blocked]
    preferred = [r for r in available if r["book_code"] in DEVOTIONAL_BOOKS]
    return preferred or available


@lru_cache(maxsize=1)
def themes():
    """Темы утра и вечера (`data/devotional_themes.json`), кэшируются."""
    return json.loads(
        (Path(__file__).resolve().parents[2] / "data/devotional_themes.json").read_text(
            encoding="utf-8"
        )
    )


def theme_for(day: date, slot: str):
    """Тема дня и слота: смена акцента по дням недели и по неделям года."""
    if slot not in SLOTS:
        raise ValueError("Unknown devotional slot")
    # Every week rotates the weekday's emphasis; leap day has its own ordinal.
    ordinal = day.timetuple().tm_yday
    index = (day.weekday() + (ordinal - 1) // 7) % 7
    return themes()["morning" if slot == "morning_verse" else "evening"][index]


def rank(seed: str, row) -> bytes:
    """Детерминированный «вес» стиха по зерну — для стабильной сортировки кандидатов."""
    return hashlib.sha256(
        f"{seed}:{row['book_code']}:{row['chapter']}:{row['verse']}".encode()
    ).digest()


def coordinates(row):
    """Координаты стиха (книга, глава, стих)."""
    return row["book_code"], row["chapter"], row["verse"]


async def selection(connection, edition, chat_id: int, day: date, slot: str):
    """Выбрать и сохранить чтение на день и слот под блокировкой чата (утро резервируется раньше вечера, поэтому порядок вызовов не меняет выбор). Исключаются стихи за последние 30 дней и стих дня; подбор идёт по ключевым словам темы из реального текста издания (для Синодального — из выверенных блоков), иначе берётся любой подходящий стих. Результат и снимок строк чтения записываются в `daily_verse_selections`."""
    if slot not in SLOTS:
        raise ValueError("Unknown devotional slot")
    # Always reserve morning first, so call order cannot change the two choices.
    async with chat_lock(connection, chat_id), connection.transaction():
        result = None
        for current in SLOTS[: SLOTS.index(slot) + 1]:
            existing = await connection.fetchrow(
                """SELECT * FROM daily_verse_selections
                WHERE telegram_chat_id=$1 AND translation_id=$2 AND local_date=$3 AND slot=$4""",
                chat_id,
                edition["id"],
                day,
                current,
            )
            if existing:
                result = existing
                continue
            blocked: set[tuple[str, int, int]] = set()
            for past in await connection.fetch(
                """SELECT book_code,chapter,verse,verse_text AS text,reading_snapshot FROM daily_verse_selections
                WHERE telegram_chat_id=$1 AND translation_id=$2 AND local_date BETWEEN $3 AND $4""",
                chat_id,
                edition["id"],
                day - timedelta(days=30),
                day,
            ):
                snapshot = past["reading_snapshot"]
                snapshot = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
                expanded = (
                    None if snapshot else await readings.contextual(connection, edition, past)
                )
                blocked.update(
                    coordinates(r)
                    for r in (snapshot or (expanded["reading_rows"] if expanded else [past]))
                )
            daily = await readings.daily(connection, edition, str(chat_id), day)
            if daily:
                blocked.update(coordinates(r) for r in daily["reading_rows"])
            theme = theme_for(day, current)
            seed = f"devotional-v1:{chat_id}:{edition['id']}:{day.isoformat()}:{day.weekday()}:{current}"
            curated = readings.curated(edition)
            if curated:
                reviewed = await readings.units(connection, edition)
                keywords = [word.casefold().replace('ё', 'е') for word in theme['keywords']]
                matched = []
                for unit in reviewed:
                    text = ' '.join(v['text'] for v in unit['reading_rows']).casefold().replace('ё', 'е')
                    if any(word in text for word in keywords):
                        matched.append(unit)
                candidates = matched or reviewed
            else:
                candidates = await connection.fetch(
                    """SELECT book_code,chapter,verse,verse_end,text FROM verses
                    WHERE translation_id=$1 AND text<>'' AND NOT is_range_continuation
                    AND char_length(text) BETWEEN 35 AND 450
                    AND EXISTS(SELECT 1 FROM unnest($2::text[]) k WHERE search_text LIKE '%'||k||'%')
                    ORDER BY book_code,chapter,verse LIMIT 2000""",
                    edition["id"],
                    theme["keywords"],
                )
            available = thematic_candidates(candidates, blocked)
            if curated:
                available = [r for r in available if not any(coordinates(v) in blocked for v in r['reading_rows'])]
                if not available:
                    available = [r for r in reviewed if not any(coordinates(v) in blocked for v in r['reading_rows'])]
            if not available:
                # Languages without curated keywords still get a native-language verse.
                candidates = await connection.fetch(
                    """SELECT book_code,chapter,verse,verse_end,text FROM verses
                    WHERE translation_id=$1 AND text<>'' AND NOT is_range_continuation
                    ORDER BY ordinal LIMIT 5000""",
                    edition["id"],
                )
                available = [r for r in candidates if coordinates(r) not in blocked]
                theme = {
                    "name": "Утреннее чтение" if current == "morning_verse" else "Вечернее чтение"
                }
            if not available:
                raise ValueError("No distinct devotional verse available")
            row = reading = None
            for candidate in sorted(available, key=lambda r: rank(seed, r))[:64]:
                complete_reading = candidate if candidate.get('reading_rows') else await readings.contextual(connection, edition, candidate)
                if complete_reading and not any(
                    coordinates(r) in blocked for r in complete_reading["reading_rows"]
                ):
                    row = candidate
                    reading = complete_reading
                    break
            if row is None or reading is None:
                raise ValueError("No complete devotional reading available")
            variant = VARIANTS[
                int.from_bytes(hashlib.sha256(seed.encode()).digest()[:2], "big") % len(VARIANTS)
            ]
            result = await connection.fetchrow(
                """INSERT INTO daily_verse_selections
                (telegram_chat_id,translation_id,local_date,slot,book_code,chapter,verse,verse_text,text_sha256,theme,prompt_variant,reading_snapshot,reading_version)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,2) RETURNING *""",
                chat_id,
                edition["id"],
                day,
                current,
                row["book_code"],
                row["chapter"],
                row["verse"],
                row["text"],
                hashlib.sha256(row["text"].encode()).hexdigest(),
                theme["name"],
                variant,
                json.dumps(reading["reading_rows"], ensure_ascii=False),
            )
        return result


async def selected_verse(connection, edition, chat_id, day, slot):
    """Вернуть замороженное чтение дня: проверяет, что текст стиха и строки снимка не изменились (иначе — требуется проверка оператора); старые планы без снимка получают устойчивую замену и снимок. Возвращает (чтение, запись выбора)."""
    chosen = await selection(connection, edition, chat_id, day, slot)
    row = await connection.fetchrow(
        """SELECT book_code,chapter,verse,verse_end,text FROM verses
        WHERE translation_id=$1 AND book_code=$2 AND chapter=$3 AND verse=$4""",
        edition["id"],
        chosen["book_code"],
        chosen["chapter"],
        chosen["verse"],
    )
    if not row or hashlib.sha256(row["text"].encode()).hexdigest() != chosen["text_sha256"]:
        raise ValueError("Prepared devotional source text changed; operator review required")
    snapshot = chosen["reading_snapshot"]
    snapshot = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
    if snapshot and chosen.get('reading_version',1) == 2:
        for frozen in snapshot:
            native = await connection.fetchrow(
                "SELECT text,verse_end FROM verses WHERE translation_id=$1 AND book_code=$2 AND chapter=$3 AND verse=$4",
                edition["id"],
                frozen["book_code"],
                frozen["chapter"],
                frozen["verse"],
            )
            if (
                not native
                or native["text"] != frozen["text"]
                or (native["verse_end"] or frozen["verse"])
                != (frozen.get("verse_end") or frozen["verse"])
            ):
                raise ValueError("Prepared reading source changed; operator review required")
        frozen_anchor = next(
            (r for r in snapshot if coordinates(r) == coordinates(row)), snapshot[0]
        )
        if readings.curated(edition):
            return readings.approved_unit(frozen_anchor, snapshot, snapshot[0]['verse'], snapshot[-1].get('verse_end') or snapshot[-1]['verse']), chosen
        return readings.attach(frozen_anchor, snapshot), chosen
    reading = await readings.contextual(connection, edition, row)
    if not reading:
        # Old plans can contain a roster fragment. A stable replacement is
        # shared by prefetch and delivery; historic anchor records remain intact.
        reading = await readings.choose(
            connection, edition, seed=f"legacy-reading:{chat_id}:{day}:{slot}"
        )
    if not reading:
        raise ValueError("No complete devotional reading available")
    await connection.execute(
        "UPDATE daily_verse_selections SET reading_snapshot=$2::jsonb,reading_version=2 WHERE id=$1 AND reading_version=1",
        chosen["id"],
        json.dumps(reading["reading_rows"], ensure_ascii=False),
    )
    return reading, chosen
