"""Pure-data helpers, legacy-path constants, and i18n helper for the opponent tracker.

Module-level constants ``LEGACY_DECK_MONITOR_CONFIG``, ``LEGACY_DECK_MONITOR_CACHE``,
and ``LEGACY_DECK_MONITOR_CACHE_CONFIG`` live here because they are read-only
filesystem paths consumed by the cache/config loaders.  They are re-exported from
the package's ``__init__.py`` so external callers (notably the UI test harness in
``tests/ui/conftest.py``) can continue to
``monkeypatch.setattr(identify_opponent, "LEGACY_DECK_MONITOR_CONFIG", ...)``.

``get_latest_deck`` is a read-only lookup over the cached MTGO decklists;
it is kept at module scope (not on the frame class) because it has no instance
state and is invoked from the background poll worker.
"""

from __future__ import annotations

from pathlib import Path

from loguru import logger

from repositories.metagame_snapshot import find_latest_archetype_for_player
from utils.constants import CONFIG_DIR
from utils.i18n import translate

#: What :func:`get_latest_deck` answers when the player has no result in that
#: format. It is a sentinel, not a deck name, so callers must filter it out
#: rather than treat it as a match.
UNKNOWN_DECK_RESULT = "Unknown"

LEGACY_DECK_MONITOR_CONFIG = Path("deck_monitor_config.json")
LEGACY_DECK_MONITOR_CACHE = Path("deck_monitor_cache.json")
LEGACY_DECK_MONITOR_CACHE_CONFIG = CONFIG_DIR / "deck_monitor_cache.json"


def get_latest_deck(player: str, option: str) -> str:
    """Return the archetype *player* was last seen on in format *option*.

    Looks the player up in the MTGO league and challenge decklists the data
    bundle hydrated (see
    :func:`repositories.metagame_snapshot.find_latest_archetype_for_player`), so
    it never touches the network. Answers :data:`UNKNOWN_DECK_RESULT` when
    the player has no deck in that format.
    """
    if not player:
        return "No player name"
    try:
        archetype = find_latest_archetype_for_player(player, option)
    except Exception as exc:  # noqa: BLE001 - a lookup must never break the poll
        logger.error(f"Failed to look up {player}'s recent decks: {exc}")
        return UNKNOWN_DECK_RESULT
    if archetype is None:
        logger.debug(f"No {option} decks found for player {player}")
        return UNKNOWN_DECK_RESULT
    logger.debug(f"{player} last seen playing {archetype} in {option}")
    return archetype


class MTGOpponentDeckSpyPropertiesMixin:
    """Translation helper and pure predicates for :class:`MTGOpponentDeckSpy`.

    Kept as a mixin (no ``__init__``) so the main class remains the single
    source of truth for instance-state initialization.
    """

    _locale: str | None

    def _t(self, key: str, **kwargs: object) -> str:
        return translate(self._locale, key, **kwargs)

    def _is_widget_ok(self, widget) -> bool:
        if widget is None:
            return False
        try:
            # Try to access a basic property to verify widget is still valid
            _ = widget.GetId()
            return True
        except (RuntimeError, AttributeError):
            return False
