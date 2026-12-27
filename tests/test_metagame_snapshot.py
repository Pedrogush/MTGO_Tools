"""Tests for repositories/metagame_snapshot.py, the read side of the data bundle."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from repositories import metagame_snapshot
from repositories.deck_text_cache import DeckTextCache
from repositories.metagame_snapshot import (
    DeckUnavailableError,
    MetagameDataUnavailableError,
    compute_archetype_stats,
    fetch_deck_text,
    find_latest_archetype_for_player,
    get_archetype_decks,
    get_archetypes,
)

ARCHETYPES = [
    {"name": "Boros Energy", "href": "modern-boros-energy", "source": "mtgo"},
    {"name": "Dimir Frog", "href": "modern-dimir-frog", "source": "mtgo"},
]
DECKS = {
    "modern-boros-energy": {
        "timestamp": 0,
        "items": [
            {"date": "2026-11-08", "number": "1", "player": "Alice", "source": "mtgo"},
            {"date": "2026-11-02", "number": "2", "player": "0scar", "source": "mtgo"},
        ],
    },
    "modern-dimir-frog": {
        "timestamp": 0,
        "items": [
            {"date": "2026-11-09", "number": "3", "player": "alice", "source": "mtgo"},
            {"date": "2026-11-01", "number": "4", "player": "Oscar", "source": "mtgo"},
        ],
    },
}


@pytest.fixture
def caches(tmp_path: Path):
    """Point the module at hydrated archetype-list and deck caches in tmp_path."""
    list_file = tmp_path / "archetype_list.json"
    decks_file = tmp_path / "archetype_decks.json"
    # An old timestamp: the bundle is the only refresher, so age never matters.
    list_file.write_text(json.dumps({"modern": {"timestamp": 0, "items": ARCHETYPES}}))
    decks_file.write_text(json.dumps(DECKS))
    with (
        patch.object(metagame_snapshot, "ARCHETYPE_LIST_CACHE_FILE", list_file),
        patch.object(metagame_snapshot, "ARCHETYPE_DECKS_CACHE_FILE", decks_file),
    ):
        yield list_file, decks_file


def test_get_archetypes_serves_the_hydrated_list_regardless_of_age(caches):
    assert get_archetypes("Modern") == ARCHETYPES


def test_get_archetypes_without_a_hydrated_list_raises(caches):
    with pytest.raises(MetagameDataUnavailableError):
        get_archetypes("Pauper")


def test_get_archetype_decks_reads_the_cache_or_returns_empty(caches):
    assert [d["number"] for d in get_archetype_decks("modern-dimir-frog")] == ["3", "4"]
    assert get_archetype_decks("modern-nonexistent") == []


def test_stats_window_ends_on_the_newest_deck():
    decks = {
        "a": [{"date": "2026-11-09"}, {"date": "2026-11-03"}, {"date": "2026-11-02"}],
        "b": [{"date": "2026-11-05"}],
    }
    stats = compute_archetype_stats(
        "Modern",
        [{"name": "A", "href": "a"}, {"name": "B", "href": "b"}],
        lambda archetype: decks[archetype["href"]],
    )

    a_results = stats["modern"]["A"]["results"]
    assert sorted(a_results) == [f"2026-11-0{d}" for d in range(3, 10)]
    assert a_results["2026-11-09"] == 1
    assert a_results["2026-11-03"] == 1
    assert "2026-11-02" not in a_results
    assert stats["modern"]["B"]["results"]["2026-11-05"] == 1


def test_find_latest_archetype_matches_case_insensitively_and_takes_the_newest(caches):
    assert find_latest_archetype_for_player("ALICE", "Modern") == "Dimir Frog"


def test_find_latest_archetype_retries_a_leading_zero_as_o(caches):
    # "0scar" exists literally (Boros, 11-02) and "Oscar" (Frog, 11-01): newest wins.
    assert find_latest_archetype_for_player("0scar", "Modern") == "Boros Energy"


def test_find_latest_archetype_unknown_player_or_format(caches):
    assert find_latest_archetype_for_player("nobody", "Modern") is None
    assert find_latest_archetype_for_player("Alice", "Pauper") is None
    assert find_latest_archetype_for_player("", "Modern") is None


def test_fetch_deck_text_serves_the_cache_and_raises_on_a_miss(tmp_path: Path):
    cache = DeckTextCache(db_path=tmp_path / "deck_cache.db")
    cache.set("42", "4 Lightning Bolt\n", source="mtgo")
    with (
        patch("repositories.deck_text_cache.get_deck_cache", return_value=cache),
        patch.object(metagame_snapshot, "_migration_attempted", True),
    ):
        assert fetch_deck_text("42") == "4 Lightning Bolt\n"
        assert fetch_deck_text("42", source_filter="both") == "4 Lightning Bolt\n"
        assert fetch_deck_text("42", source_filter="mtgo") == "4 Lightning Bolt\n"
        with pytest.raises(DeckUnavailableError):
            fetch_deck_text("43")
