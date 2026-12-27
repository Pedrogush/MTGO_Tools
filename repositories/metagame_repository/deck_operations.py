"""Deck-list resolution, cached-deck aggregation, and deck-text download."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from loguru import logger

import repositories.metagame_repository as _pkg
from repositories.metagame_repository.date_utils import _parse_deck_date
from repositories.metagame_snapshot import DeckUnavailableError
from utils.atomic_io import locked_path

if TYPE_CHECKING:
    from repositories.metagame_repository.protocol import MetagameRepositoryProto

    _Base = MetagameRepositoryProto
else:
    _Base = object


class DeckOperationsMixin(_Base):
    """Per-archetype deck fetching, aggregated listings, and deck-text download."""

    def get_decks_for_archetype(
        self,
        archetype: dict[str, Any],
        force_refresh: bool = False,
        source_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return *archetype*'s decks from the bundle-hydrated deck cache.

        The bundle is the only thing that writes these lists, so the cache is
        read whatever its age; ``force_refresh`` is accepted for callers that
        used to force a live scrape and changes nothing. A refresh is a new
        bundle (see :mod:`services.bundle_snapshot_client`).
        """
        del force_refresh
        # Support both 'href' (from get_archetypes) and 'url' for compatibility
        archetype_href = archetype.get("href") or archetype.get("url", "")
        cached = self._load_cached_decks(archetype_href, max_age=None)
        return self._sort_decks_by_date(self._filter_decks_by_source(cached or [], source_filter))

    def get_all_cached_decks(
        self,
        source_filter: str | None = None,
        mtg_format: str | None = None,
    ) -> list[dict[str, Any]]:
        if not self.archetype_decks_cache_file.exists():
            return []
        try:
            with locked_path(self.archetype_decks_cache_file):
                with self.archetype_decks_cache_file.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
        except json.JSONDecodeError as exc:
            logger.warning(f"Cached deck list invalid: {exc}")
            return []
        format_key = mtg_format.lower() if mtg_format else None
        # Archetype hrefs (used as cache keys) are prefixed with the format
        # slug, e.g. "modern-izzet-cauldron". Match the format as a whole word
        # anywhere in the event string too ("Modern Challenge 32", "Legacy
        # League"), so a deck filed under an unprefixed key is still classified.
        event_format_re = (
            re.compile(rf"\b{re.escape(format_key)}\b", re.IGNORECASE) if format_key else None
        )
        all_decks: list[dict[str, Any]] = []
        for slug, entry in data.items():
            items = entry.get("items", [])
            if format_key:
                slug_matches = slug.startswith(f"{format_key}-") or slug == format_key
                items = [
                    deck
                    for deck in items
                    if slug_matches
                    or (event_format_re and event_format_re.search(deck.get("event", "")))
                ]
            filtered = self._filter_decks_by_source(items, source_filter)
            all_decks.extend(filtered)
        # Deduplicate by deck number
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for deck in all_decks:
            key = deck.get("number") or deck.get("href", "")
            if key and key not in seen:
                seen.add(key)
                unique.append(deck)
            elif not key:
                unique.append(deck)
        unique.sort(key=lambda d: _parse_deck_date(d.get("date", "")), reverse=True)
        return unique

    def download_deck_content(self, deck: dict[str, Any], source_filter: str | None = None) -> str:
        deck_name = deck.get("name", "Unknown")
        deck_number = deck.get("number", "")

        if not deck_number:
            raise ValueError(f"Deck {deck_name} has no 'number' field")

        logger.info(f"Downloading deck: {deck_name}")
        try:
            # fetch_deck_text handles caching and returns the text directly,
            # avoiding a write-to-file / read-from-file roundtrip.
            deck_content = _pkg.fetch_deck_text(deck_number, source_filter=source_filter)
            return deck_content
        except DeckUnavailableError as exc:
            # The bundle listed the deck but did not carry its text. Nothing is
            # broken here, so it does not belong in the log at ERROR next to
            # real failures.
            logger.info(f"Deck {deck_name} unavailable: {exc}")
            raise
        except Exception as exc:
            logger.error(f"Failed to download deck {deck_name}: {exc}")
            raise
