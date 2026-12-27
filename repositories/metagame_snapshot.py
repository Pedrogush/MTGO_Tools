"""Metagame data read from the published MTGO_Tools_Data client bundle.

Every archetype list, deck list and deck text the app shows comes from the
Videre-sourced MTGO data that MTGO_Tools_Data publishes as
``data/latest/client-bundle.tar.gz``. :mod:`services.bundle_snapshot_client`
downloads that bundle and hydrates the local caches; this module is the read
side of those caches. It never touches the network: a refresh is a new bundle,
not a scrape.

What used to be live scrapes of MTGGoldfish are now cache reads:

- :func:`get_archetypes` reads the hydrated archetype list, however old it is.
  The bundle is the only thing that refreshes it, so an age limit here would
  only turn a stale list into no list.
- :func:`get_archetype_decks` reads an archetype's hydrated deck list.
- :func:`get_archetype_stats` counts decks per archetype per day from those
  lists, the same shape the metagame analysis and sideboard guide read.
- :func:`fetch_deck_text` serves a deck's text from the SQLite deck-text cache
  and raises :class:`DeckUnavailableError` when the bundle did not carry it.
- :func:`find_latest_archetype_for_player` answers the opponent tracker's
  "what was this player last seen on" from the hydrated MTGO decklists.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from loguru import logger

from utils.atomic_io import atomic_write_text
from utils.constants import (
    ARCHETYPE_DECKS_CACHE_FILE,
    ARCHETYPE_LIST_CACHE_FILE,
    CURR_DECK_FILE,
    DECK_TEXT_CACHE_FILE,
    METAGAME_STATS_LOOKBACK_DAYS,
)
from utils.format_keys import normalize_archetype_list_cache, normalize_format_key
from utils.json_io import fast_load


class DeckUnavailableError(LookupError):
    """A deck's text is not in the local cache.

    Every deck text arrives with the bundle, so a miss means the bundle that
    listed the deck did not carry its text (or a newer bundle dropped it).
    There is nowhere else to fetch it from, and nothing on our side is broken.
    """


class MetagameDataUnavailableError(RuntimeError):
    """No archetype list for the format has been hydrated from the bundle yet."""


def _load_json(path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = fast_load(path)
    except Exception as exc:
        logger.warning(f"Cached metagame file {path} is unreadable: {exc}")
        return {}
    return data if isinstance(data, dict) else {}


def get_archetypes(mtg_format: str, allow_stale: bool = True) -> list[dict[str, Any]]:
    """Return *mtg_format*'s archetype list as the bundle last hydrated it.

    ``allow_stale`` is accepted for callers written against the old scraper;
    every bundle list is served regardless of age.

    Raises :class:`MetagameDataUnavailableError` when no list has been
    hydrated for the format yet (first run before the bundle lands, or a
    format the bundle does not publish).
    """
    del allow_stale
    entry = normalize_archetype_list_cache(_load_json(ARCHETYPE_LIST_CACHE_FILE)).get(
        normalize_format_key(mtg_format)
    )
    items = entry.get("items") if isinstance(entry, dict) else None
    if not isinstance(items, list):
        raise MetagameDataUnavailableError(
            f"No archetype list for {mtg_format} yet; it arrives with the data bundle"
        )
    return items


def get_archetype_decks(archetype_href: str) -> list[dict[str, Any]]:
    """Return the hydrated deck list for *archetype_href*, or ``[]``."""
    entry = _load_json(ARCHETYPE_DECKS_CACHE_FILE).get(archetype_href)
    items = entry.get("items") if isinstance(entry, dict) else None
    return items if isinstance(items, list) else []


def get_archetype_stats(mtg_format: str) -> dict[str, Any]:
    """Per-archetype daily deck counts for *mtg_format*, from the hydrated caches."""
    return compute_archetype_stats(
        mtg_format,
        get_archetypes(mtg_format),
        lambda archetype: get_archetype_decks(archetype.get("href", "")),
    )


def compute_archetype_stats(
    mtg_format: str,
    archetypes: list[dict[str, Any]],
    decks_for: Callable[[dict[str, Any]], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Count each archetype's decks per day.

    The window is the :data:`METAGAME_STATS_LOOKBACK_DAYS` days ending on the
    newest deck in the format, not on today: a bundle that is a day or two old
    still describes the metagame it covers instead of reading as empty.

    Shape (what ``MetagameRepository.get_stats_for_format`` returns)::

        {"<format>": {"timestamp": <float>,
                      "<archetype name>": {"decks": [...], "results": {"YYYY-MM-DD": n}}}}
    """
    fmt = mtg_format.lower()
    decks_by_name: dict[str, list[dict[str, Any]]] = {}
    newest: datetime | None = None
    for archetype in archetypes:
        name = archetype.get("name", "")
        if not name:
            continue
        decks = decks_for(archetype) or []
        decks_by_name[name] = decks
        for deck in decks:
            day = _deck_day(deck)
            if day is not None and (newest is None or day > newest):
                newest = day

    anchor = newest or datetime.now()
    days = [
        (anchor - timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(METAGAME_STATS_LOOKBACK_DAYS)
    ]
    stats: dict[str, Any] = {fmt: {"timestamp": time.time()}}
    for name, decks in decks_by_name.items():
        results = dict.fromkeys(days, 0)
        for deck in decks:
            day = str(deck.get("date", ""))[:10]
            if day in results:
                results[day] += 1
        stats[fmt][name] = {"decks": decks, "results": results}
    return stats


def _deck_day(deck: dict[str, Any]) -> datetime | None:
    try:
        return datetime.strptime(str(deck.get("date", ""))[:10], "%Y-%m-%d")
    except ValueError:
        return None


def find_latest_archetype_for_player(player: str, mtg_format: str) -> str | None:
    """Return the archetype *player* most recently played in *mtg_format*.

    Matches the player name case-insensitively against the hydrated MTGO
    decklists (league 5-0s and challenge results). OCR reads a leading capital
    O as a zero often enough that a name starting with ``0`` is retried with
    ``O``. Returns ``None`` when the player has no deck in the format.
    """
    player = (player or "").strip()
    if not player:
        return None
    try:
        archetypes = get_archetypes(mtg_format)
    except MetagameDataUnavailableError:
        return None
    candidates = {player.casefold()}
    if player.startswith("0"):
        candidates.add(("O" + player[1:]).casefold())

    decks_cache = _load_json(ARCHETYPE_DECKS_CACHE_FILE)
    best: tuple[str, str] | None = None  # (date, archetype name)
    for archetype in archetypes:
        entry = decks_cache.get(archetype.get("href", ""))
        items = entry.get("items") if isinstance(entry, dict) else None
        for deck in items or ():
            if str(deck.get("player", "")).strip().casefold() not in candidates:
                continue
            date = str(deck.get("date", ""))[:10]
            if best is None or date > best[0]:
                best = (date, archetype.get("name", ""))
    return best[1] if best and best[1] else None


# Flag to track if migration has been attempted
_migration_attempted = False


def _ensure_cache_migration() -> None:
    """Migrate the pre-SQLite JSON deck-text cache on first use."""
    global _migration_attempted
    if _migration_attempted:
        return

    _migration_attempted = True
    from repositories.deck_text_cache import get_deck_cache

    cache = get_deck_cache()
    if DECK_TEXT_CACHE_FILE.exists():
        logger.info("Found existing JSON deck cache, migrating to SQLite...")
        migrated = cache.migrate_from_json(DECK_TEXT_CACHE_FILE)
        if migrated > 0:
            backup_path = DECK_TEXT_CACHE_FILE.with_suffix(".json.backup")
            try:
                DECK_TEXT_CACHE_FILE.rename(backup_path)
                logger.info(f"Migrated {migrated} decks, backed up JSON cache to {backup_path}")
            except OSError as exc:
                logger.warning(f"Could not backup old JSON cache: {exc}")


def fetch_deck_text(deck_num: str, source_filter: str | None = None) -> str:
    """Return a deck's text from the SQLite deck-text cache.

    ``source_filter`` is the user's deck-source preference (``"mtgo"`` or
    ``"both"``); ``"both"`` and ``None`` accept any cached source.

    Raises :class:`DeckUnavailableError` on a miss.
    """
    _ensure_cache_migration()
    from repositories.deck_text_cache import get_deck_cache

    cache_source = None if source_filter in (None, "both") else source_filter
    cached_text = get_deck_cache().get(deck_num, source=cache_source)
    if cached_text is not None:
        logger.debug(f"Deck {deck_num} served from cache")
        return cached_text
    raise DeckUnavailableError(f"Deck {deck_num} is not in the local deck cache")


def download_deck(deck_num: str, source_filter: str | None = None) -> None:
    """Write a deck's cached text to ``CURR_DECK_FILE``."""
    deck_text = fetch_deck_text(deck_num, source_filter=source_filter)
    CURR_DECK_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(CURR_DECK_FILE, deck_text)


__all__ = [
    "DeckUnavailableError",
    "MetagameDataUnavailableError",
    "download_deck",
    "compute_archetype_stats",
    "fetch_deck_text",
    "find_latest_archetype_for_player",
    "get_archetype_decks",
    "get_archetype_stats",
    "get_archetypes",
]
