"""Tests for MetagameRepository data access layer."""

import json
import time
from unittest.mock import patch

import pytest

from repositories.metagame_repository import MetagameRepository, _parse_deck_date


def _write_cache(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def archetype_cache_file(tmp_path):
    """Create a temporary archetype cache file."""
    return tmp_path / "archetype_cache.json"


@pytest.fixture
def archetype_deck_cache_file(tmp_path):
    """Create a temporary archetype deck cache file."""
    return tmp_path / "archetype_decks_cache.json"


@pytest.fixture
def metagame_repo(archetype_cache_file, archetype_deck_cache_file):
    """MetagameRepository instance for testing."""
    return MetagameRepository(
        cache_ttl=3600,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )


# ============= Cache Loading Tests =============


def test_load_cached_archetypes_no_file(metagame_repo):
    """Test loading archetypes when cache file doesn't exist."""
    result = metagame_repo._load_cached_archetypes("Modern")
    assert result is None


def test_load_cached_archetypes_success(metagame_repo, archetype_cache_file):
    """Test loading archetypes from cache successfully."""
    cache_data = {
        "Modern": {
            "timestamp": time.time(),
            "items": [
                {"name": "Archetype 1", "url": "url1"},
                {"name": "Archetype 2", "url": "url2"},
            ],
        }
    }
    archetype_cache_file.write_text(json.dumps(cache_data), encoding="utf-8")

    result = metagame_repo._load_cached_archetypes("Modern")

    assert result is not None
    assert len(result) == 2
    assert result[0]["name"] == "Archetype 1"


def test_load_cached_archetypes_expired(metagame_repo, archetype_cache_file):
    """Test loading expired archetypes returns None."""
    cache_data = {
        "Modern": {
            "timestamp": time.time() - 7200,  # 2 hours ago
            "items": [{"name": "Archetype 1"}],
        }
    }
    archetype_cache_file.write_text(json.dumps(cache_data), encoding="utf-8")

    result = metagame_repo._load_cached_archetypes("Modern", max_age=3600)

    assert result is None


def test_load_cached_archetypes_ignore_age(metagame_repo, archetype_cache_file):
    """Test loading expired archetypes with max_age=None."""
    cache_data = {
        "Modern": {
            "timestamp": time.time() - 7200,  # 2 hours ago
            "items": [{"name": "Archetype 1"}],
        }
    }
    archetype_cache_file.write_text(json.dumps(cache_data), encoding="utf-8")

    result = metagame_repo._load_cached_archetypes("Modern", max_age=None)

    assert result is not None
    assert len(result) == 1


def test_load_cached_archetypes_invalid_json(metagame_repo, archetype_cache_file):
    """Test loading archetypes with invalid JSON."""
    archetype_cache_file.write_text("invalid json", encoding="utf-8")

    result = metagame_repo._load_cached_archetypes("Modern")

    assert result is None


def test_load_cached_archetypes_missing_format(metagame_repo, archetype_cache_file):
    """Test loading archetypes for format not in cache."""
    cache_data = {
        "Modern": {
            "timestamp": time.time(),
            "items": [{"name": "Archetype 1"}],
        }
    }
    archetype_cache_file.write_text(json.dumps(cache_data), encoding="utf-8")

    result = metagame_repo._load_cached_archetypes("Standard")

    assert result is None


def test_load_cached_archetypes_max_age_negative_one_uses_default_ttl(
    metagame_repo, archetype_cache_file
):
    """max_age=-1 is a sentinel meaning 'use the default TTL', not 'ignore age'.

    Distinguishes the -1 branch from max_age=None: an entry older than the
    default TTL must be treated as a miss, whereas None would return it.
    """
    fresh = {
        "Modern": {"timestamp": time.time(), "items": [{"name": "Fresh"}]},
    }
    archetype_cache_file.write_text(json.dumps(fresh), encoding="utf-8")
    # Fresh entry is returned (default TTL is 3600s from the fixture).
    assert metagame_repo._load_cached_archetypes("Modern", max_age=-1) == [{"name": "Fresh"}]

    stale = {
        "Modern": {"timestamp": time.time() - 7200, "items": [{"name": "Stale"}]},
    }
    archetype_cache_file.write_text(json.dumps(stale), encoding="utf-8")
    # Past the default TTL -> miss (unlike max_age=None, which would return it).
    assert metagame_repo._load_cached_archetypes("Modern", max_age=-1) is None
    assert metagame_repo._load_cached_archetypes("Modern", max_age=None) == [{"name": "Stale"}]


def test_load_cached_decks_max_age_negative_one_uses_default_ttl(
    metagame_repo, archetype_deck_cache_file
):
    """max_age=-1 on the deck cache also resolves to the default TTL, not 'ignore age'."""
    fresh = {"url": {"timestamp": time.time(), "items": [{"name": "Fresh"}]}}
    _write_cache(archetype_deck_cache_file, fresh)
    assert metagame_repo._load_cached_decks("url", max_age=-1) == [{"name": "Fresh"}]

    stale = {"url": {"timestamp": time.time() - 7200, "items": [{"name": "Stale"}]}}
    _write_cache(archetype_deck_cache_file, stale)
    assert metagame_repo._load_cached_decks("url", max_age=-1) is None
    assert metagame_repo._load_cached_decks("url", max_age=None) == [{"name": "Stale"}]


# ============= Cache Saving Tests =============


def test_save_cached_archetypes_new_file(metagame_repo, archetype_cache_file):
    """Test saving archetypes to new cache file."""
    archetypes = [
        {"name": "Archetype 1", "url": "url1"},
        {"name": "Archetype 2", "url": "url2"},
    ]

    metagame_repo._save_cached_archetypes("Modern", archetypes)

    assert archetype_cache_file.exists()
    with archetype_cache_file.open("r", encoding="utf-8") as f:
        data = json.load(f)
    # Keys are canonicalised to lower case so every layer sharing this file
    # looks the entry up under the same name.
    assert "modern" in data
    assert len(data["modern"]["items"]) == 2


def test_save_cached_archetypes_existing_file(metagame_repo, archetype_cache_file):
    """Test saving archetypes to existing cache file."""
    # Create existing cache
    existing_data = {
        "Standard": {
            "timestamp": time.time(),
            "items": [{"name": "Standard Archetype"}],
        }
    }
    archetype_cache_file.write_text(json.dumps(existing_data), encoding="utf-8")

    # Save new format
    archetypes = [{"name": "Modern Archetype"}]
    metagame_repo._save_cached_archetypes("Modern", archetypes)

    # Both formats should exist
    with archetype_cache_file.open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert "standard" in data
    assert "modern" in data


def test_save_cached_archetypes_update_existing_format(metagame_repo, archetype_cache_file):
    """Test updating archetypes for existing format."""
    # Create existing cache
    existing_data = {
        "Modern": {
            "timestamp": time.time() - 3600,
            "items": [{"name": "Old Archetype"}],
        }
    }
    archetype_cache_file.write_text(json.dumps(existing_data), encoding="utf-8")

    # Update same format
    archetypes = [{"name": "New Archetype"}]
    metagame_repo._save_cached_archetypes("Modern", archetypes)

    # Should have new data
    with archetype_cache_file.open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert len(data["modern"]["items"]) == 1
    assert data["modern"]["items"][0]["name"] == "New Archetype"


# ============= Deck Cache Tests =============


def test_load_cached_decks_expired(metagame_repo, archetype_deck_cache_file):
    """Deck cache past max_age should be treated as a miss."""
    _write_cache(
        archetype_deck_cache_file,
        {"url": {"timestamp": time.time() - 7200, "items": [{"name": "Old Deck"}]}},
    )

    result = metagame_repo._load_cached_decks("url", max_age=3600)

    assert result is None


def test_load_cached_decks_invalid_json(metagame_repo, archetype_deck_cache_file):
    """Corrupt deck cache should be ignored."""
    archetype_deck_cache_file.write_text("{not json", encoding="utf-8")

    assert metagame_repo._load_cached_decks("url") is None


def test_get_all_cached_decks_without_format_returns_every_entry(
    metagame_repo, archetype_deck_cache_file
):
    """Omitting mtg_format preserves the legacy 'aggregate everything' behavior."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-izzet-cauldron": {
                "timestamp": time.time(),
                "items": [{"name": "Izzet Cauldron", "number": "m1", "date": "2026-04-01"}],
            },
            "legacy-beseech-storm": {
                "timestamp": time.time(),
                "items": [{"name": "Beseech Storm", "number": "l1", "date": "2026-04-03"}],
            },
        },
    )

    decks = metagame_repo.get_all_cached_decks()

    assert {d["number"] for d in decks} == {"m1", "l1"}


# ============= Stale-While-Revalidate Tests =============


def test_stale_while_revalidate_returns_stale_immediately(
    archetype_cache_file, archetype_deck_cache_file
):
    """When cache is stale, get_archetypes_for_format returns it right away."""
    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    result = repo.get_archetypes_for_format("Modern")

    assert result == stale_items


def test_stale_while_revalidate_triggers_background_refresh(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """Background refresh callback is invoked with fresh data when cache is stale."""
    import threading

    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    fresh_items = [{"name": "UR Murktide"}, {"name": "Amulet Titan"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: fresh_items,
    )

    refresh_received: list[list] = []
    done = threading.Event()

    def on_refresh(items):
        refresh_received.append(items)
        done.set()

    result = repo.get_archetypes_for_format("Modern", on_background_refresh=on_refresh)

    assert result == stale_items
    assert done.wait(timeout=5), "background refresh did not complete in time"
    assert refresh_received == [fresh_items]


def test_stale_while_revalidate_no_callback_no_background_thread(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """No background re-fetch happens when on_background_refresh is not provided."""
    import threading

    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    # Spy on the actual network seam the background thread would use.
    fetched = threading.Event()
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: fetched.set() or [{"name": "Fresh"}],
    )

    result = repo.get_archetypes_for_format("Modern")

    assert result == stale_items
    # Without a callback, the stale path returns immediately and never scrapes.
    assert not fetched.wait(timeout=0.5), "no background scrape should run without a callback"


def test_stale_while_revalidate_updates_cache_on_refresh(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """Background refresh persists fresh data to the cache."""
    import threading

    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    fresh_items = [{"name": "UR Murktide"}, {"name": "Amulet Titan"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: fresh_items,
    )

    done = threading.Event()
    repo.get_archetypes_for_format("Modern", on_background_refresh=lambda _: done.set())
    done.wait(timeout=5)

    # After background refresh the cache should be fresh
    cached = repo._load_cached_archetypes("Modern")
    assert cached == fresh_items


def test_stale_while_revalidate_background_failure_is_silent(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """A failed background refresh does not invoke the callback and does not raise."""
    import threading

    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: (_ for _ in ()).throw(RuntimeError("network down")),
    )

    callback_called = threading.Event()
    repo.get_archetypes_for_format("Modern", on_background_refresh=lambda _: callback_called.set())

    # Give thread a moment to fail
    callback_called.wait(timeout=1)
    assert not callback_called.is_set(), "callback must not be called on refresh failure"


def test_fresh_cache_does_not_trigger_background_refresh(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """When cache is fresh, no background re-fetch runs and the callback never fires."""
    import threading

    repo = MetagameRepository(
        cache_ttl=3600,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    fresh_items = [{"name": "Cascade Crasher"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time(), "items": fresh_items}},
    )

    # Spy on the network seam a background refresh would hit.
    fetched = threading.Event()
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: fetched.set() or [{"name": "Other"}],
    )

    callback_fired = threading.Event()
    result = repo.get_archetypes_for_format(
        "Modern", on_background_refresh=lambda _: callback_fired.set()
    )

    assert result == fresh_items
    assert not fetched.wait(timeout=0.5), "fresh cache hit must not scrape in the background"
    assert not callback_fired.is_set(), "callback must not fire on a fresh cache hit"


# ============= Stale Fallback Tests =============


def test_get_archetypes_returns_stale_cache_when_fetch_fails(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """Ensure stale archetype cache is returned when MTGGoldfish fetch fails."""
    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    stale_items = [{"name": "UR Murktide"}]
    _write_cache(
        archetype_cache_file,
        {"Modern": {"timestamp": time.time() - 3600, "items": stale_items}},
    )

    def fake_get_archetypes(_format):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        fake_get_archetypes,
    )

    assert repo.get_archetypes_for_format("Modern") == stale_items


def test_get_archetypes_recovers_from_corrupt_cache(
    archetype_cache_file, archetype_deck_cache_file, monkeypatch
):
    """Corrupt archetype cache should be overwritten after a successful fetch."""
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    archetype_cache_file.write_text("{bad json", encoding="utf-8")
    fresh_archetypes = [{"name": "Living End", "url": "/archetype/living-end"}]
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes", lambda _format: fresh_archetypes
    )

    result = repo.get_archetypes_for_format("Modern")

    assert result == fresh_archetypes
    cached = json.loads(archetype_cache_file.read_text(encoding="utf-8"))
    assert cached["modern"]["items"] == fresh_archetypes


# ============= Deck Date Parsing and Sorting Tests =============


def test_parse_deck_date_supports_common_formats():
    """Date parser should handle MTGGoldfish and MTGO formats."""
    assert _parse_deck_date("2024-03-09") == (2024, 3, 9)
    assert _parse_deck_date("03/09/2024") == (2024, 3, 9)
    assert _parse_deck_date("not a date") == (0, 0, 0)


def test_parse_deck_date_handles_yyyy_dd_mm_fallback():
    """YYYY-DD-MM rows should sort by their true date, not collapse to (0, 0, 0).

    Regression test for #475: misformatted upstream dates caused decks to
    appear as the oldest in the list, instead of being placed correctly.
    """
    # day > 12 → unambiguously YYYY-DD-MM
    assert _parse_deck_date("2024-25-03") == (2024, 3, 25)
    # Invalid in both YYYY-MM-DD and YYYY-DD-MM → safe fallback
    assert _parse_deck_date("2024-32-13") == (0, 0, 0)
    # YYYY-MM-DD remains canonical when both interpretations are valid
    assert _parse_deck_date("2024-03-09") == (2024, 3, 9)


def test_sort_decks_by_date_is_deterministic(metagame_repo):
    """Sorted decks should order by date while remaining stable for ties."""
    decks = [
        {"name": "GF Latest", "date": "2024-03-04", "source": "mtggoldfish"},
        {"name": "GF Old", "date": "03/02/2024", "source": "mtggoldfish"},
        {"name": "MTGO Top", "date": "03/05/2024", "source": "mtgo"},
        {"name": "MTGO Tie", "date": "2024-03-04", "source": "mtgo"},
    ]

    result = metagame_repo._sort_decks_by_date(decks)

    assert [deck["name"] for deck in result] == [
        "MTGO Top",
        "GF Latest",
        "MTGO Tie",
        "GF Old",
    ]


# ============= Bundle MTGO Preservation Tests =============


def test_cached_path_returns_bundle_mtgo_decks(archetype_cache_file, archetype_deck_cache_file):
    """Bundle MTGO decks in the archetype cache are returned on the cache hit path."""
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    bundle_mtgo = {"name": "Bundle MTGO", "date": "2026-03-25", "source": "mtgo", "number": "m1"}
    gf_deck = {"name": "GF Deck", "date": "2026-03-24", "source": "mtggoldfish", "number": "g1"}
    archetype = {"href": "test-arch", "name": "Test"}

    _write_cache(
        archetype_deck_cache_file,
        {"test-arch": {"timestamp": time.time(), "items": [gf_deck, bundle_mtgo]}},
    )

    result = repo.get_decks_for_archetype(archetype)

    names = [d["name"] for d in result]
    assert "Bundle MTGO" in names
    assert "GF Deck" in names


def test_cached_path_applies_source_filter_and_date_sort(
    archetype_cache_file, archetype_deck_cache_file
):
    """On a cache hit (no force_refresh), source_filter and date-descending sort apply."""
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    archetype = {"href": "test-arch", "name": "Test"}
    cached = [
        {"name": "GF Old", "date": "2026-03-20", "source": "mtggoldfish", "number": "g1"},
        {"name": "MTGO New", "date": "2026-03-26", "source": "mtgo", "number": "m1"},
        {"name": "GF New", "date": "2026-03-25", "source": "mtggoldfish", "number": "g2"},
        {"name": "MTGO Old", "date": "2026-03-18", "source": "mtgo", "number": "m2"},
    ]
    _write_cache(
        archetype_deck_cache_file,
        {"test-arch": {"timestamp": time.time(), "items": cached}},
    )

    # No filter: every source, sorted newest-first.
    combined = repo.get_decks_for_archetype(archetype)
    assert [d["name"] for d in combined] == ["MTGO New", "GF New", "GF Old", "MTGO Old"]

    # MTGGoldfish only, still date-descending.
    goldfish_only = repo.get_decks_for_archetype(archetype, source_filter="mtggoldfish")
    assert [d["name"] for d in goldfish_only] == ["GF New", "GF Old"]
    assert all(d["source"] == "mtggoldfish" for d in goldfish_only)


# ============= Clear Cache Tests =============


def test_clear_cache(metagame_repo, archetype_cache_file):
    """Test clearing all caches."""
    # Create cache files
    archetype_cache_file.write_text("{}", encoding="utf-8")

    metagame_repo.clear_cache()

    assert not archetype_cache_file.exists()


def test_clear_cache_nonexistent_files(metagame_repo):
    """Test clearing cache when files don't exist."""
    # Should not raise exception
    metagame_repo.clear_cache()


# ============= Repository Initialization Tests =============


def test_repository_initialization():
    """Test repository initializes with default TTL."""
    repo = MetagameRepository()
    assert repo.cache_ttl == 3600


def test_repository_custom_ttl():
    """Test repository with custom TTL."""
    repo = MetagameRepository(cache_ttl=7200)
    assert repo.cache_ttl == 7200


# ============= Remote-First Resolution Tests =============


class _FakeRemoteClient:
    """Minimal stub for RemoteSnapshotClient."""

    def __init__(self, archetypes=None, stats=None):
        self._archetypes = archetypes
        self._stats = stats
        self.archetypes_calls: list[str] = []
        self.stats_calls: list[str] = []

    def get_archetypes_for_format(self, fmt):
        self.archetypes_calls.append(fmt)
        return self._archetypes

    def get_metagame_stats_for_format(self, fmt):
        self.stats_calls.append(fmt)
        return self._stats


def _make_repo(tmp_path, remote_client=None):
    return MetagameRepository(
        cache_ttl=3600,
        archetype_list_cache_file=tmp_path / "archetypes.json",
        archetype_decks_cache_file=tmp_path / "decks.json",
        remote_snapshot_client=remote_client,
    )


def test_archetypes_prefer_remote_snapshot_over_live_scrape(tmp_path, monkeypatch):
    """Remote snapshot data should be returned without calling the live scraper."""
    remote_archetypes = [{"name": "UR Murktide", "href": "/archetype/modern-ur-murktide"}]
    remote = _FakeRemoteClient(archetypes=remote_archetypes)
    repo = _make_repo(tmp_path, remote_client=remote)

    live_calls = []
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_calls.append(1) or [],
    )

    result = repo.get_archetypes_for_format("modern")

    assert result == remote_archetypes
    assert live_calls == [], "live scraper should not be called when remote snapshot succeeds"
    assert remote.archetypes_calls == ["modern"]


def test_archetypes_fall_through_to_live_when_remote_returns_none(tmp_path, monkeypatch):
    """When the remote client returns None the live scraper should be tried."""
    remote = _FakeRemoteClient(archetypes=None)
    repo = _make_repo(tmp_path, remote_client=remote)

    live_archetypes = [{"name": "Amulet Titan"}]
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_archetypes,
    )

    result = repo.get_archetypes_for_format("modern")

    assert result == live_archetypes


def test_archetypes_fall_through_to_live_when_remote_raises(tmp_path, monkeypatch):
    """A remote client exception should be swallowed and live scrape used."""

    class _BoomClient:
        def get_archetypes_for_format(self, _fmt):
            raise RuntimeError("network error")

    repo = _make_repo(tmp_path, remote_client=_BoomClient())

    live_archetypes = [{"name": "Living End"}]
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_archetypes,
    )

    result = repo.get_archetypes_for_format("modern")
    assert result == live_archetypes


def test_archetypes_local_cache_preferred_over_remote(tmp_path, monkeypatch):
    """A fresh local cache entry should be returned without consulting remote."""
    import time

    cache_file = tmp_path / "archetypes.json"
    cached_archetypes = [{"name": "Cascade Crasher"}]
    cache_file.write_text(
        json.dumps({"modern": {"timestamp": time.time(), "items": cached_archetypes}}),
        encoding="utf-8",
    )

    remote = _FakeRemoteClient(archetypes=[{"name": "Something Else"}])
    repo = _make_repo(tmp_path, remote_client=remote)

    result = repo.get_archetypes_for_format("modern")

    assert result == cached_archetypes
    assert remote.archetypes_calls == [], "remote client should not be called for fresh cache"


def test_get_stats_returns_remote_snapshot_data(tmp_path):
    """get_stats_for_format should return remote snapshot data when available."""
    remote_stats = {
        "modern": {
            "timestamp": 1711234567.0,
            "UR Murktide": {"results": {"2025-03-24": 5}},
        }
    }
    remote = _FakeRemoteClient(stats=remote_stats)
    repo = _make_repo(tmp_path, remote_client=remote)

    result = repo.get_stats_for_format("modern")

    assert result == remote_stats
    assert remote.stats_calls == ["modern"]


def test_remote_client_not_used_when_disabled(tmp_path, monkeypatch):
    """Without an injected client and REMOTE_SNAPSHOTS_ENABLED=False, no remote calls."""
    monkeypatch.setattr("repositories.metagame_repository.REMOTE_SNAPSHOTS_ENABLED", False)
    repo = _make_repo(tmp_path, remote_client=None)

    live_archetypes = [{"name": "Cascade Crasher"}]
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_archetypes,
    )

    result = repo.get_archetypes_for_format("modern")
    assert result == live_archetypes


def test_remote_client_constructed_by_default_when_enabled(tmp_path, monkeypatch):
    """With no injected client and REMOTE_SNAPSHOTS_ENABLED=True, the default
    snapshot client is constructed and consulted."""
    monkeypatch.setattr("repositories.metagame_repository.REMOTE_SNAPSHOTS_ENABLED", True)

    remote_archetypes = [{"name": "UR Murktide"}]
    default_client = _FakeRemoteClient(archetypes=remote_archetypes)
    monkeypatch.setattr(
        "repositories.metagame_repository.archetype_resolution.get_remote_snapshot_client",
        lambda: default_client,
    )

    live_calls = []
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_calls.append(1) or [],
    )

    repo = _make_repo(tmp_path, remote_client=None)
    result = repo.get_archetypes_for_format("modern")

    assert result == remote_archetypes
    assert default_client.archetypes_calls == ["modern"]
    assert live_calls == [], "live scraper must not run when the default remote client succeeds"


# ============= get_all_cached_decks format filter =============


def test_get_all_cached_decks_no_format_filter_returns_all(
    metagame_repo, archetype_deck_cache_file
):
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {"items": [{"event": "Modern Challenge", "number": "m1"}]},
            "legacy-burn": {"items": [{"event": "Legacy Challenge", "number": "l1"}]},
            "pioneer-boros": {"items": [{"event": "Pioneer Challenge", "number": "p1"}]},
        },
    )
    result = metagame_repo.get_all_cached_decks()
    numbers = sorted(d["number"] for d in result)
    assert numbers == ["l1", "m1", "p1"]


def test_get_all_cached_decks_format_filter_matches_slug_prefix(
    metagame_repo, archetype_deck_cache_file
):
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {"items": [{"event": "Modern Challenge", "number": "m1"}]},
            "legacy-burn": {"items": [{"event": "Legacy Challenge", "number": "l1"}]},
            "pioneer-boros": {"items": [{"event": "Pioneer Challenge", "number": "p1"}]},
        },
    )
    result = metagame_repo.get_all_cached_decks(mtg_format="Modern")
    assert [d["number"] for d in result] == ["m1"]


def test_get_all_cached_decks_format_filter_matches_event_for_unprefixed_slug(
    metagame_repo, archetype_deck_cache_file
):
    # Older cache entries (pre-format-prefixed slugs) carry the format only in
    # the event string — the filter must still classify these correctly.
    _write_cache(
        archetype_deck_cache_file,
        {
            "amulet-titan": {"items": [{"event": "Modern League 2026-04-22", "number": "m1"}]},
            "tron": {"items": [{"event": "Legacy League 2026-04-22", "number": "l1"}]},
        },
    )
    modern = metagame_repo.get_all_cached_decks(mtg_format="Modern")
    legacy = metagame_repo.get_all_cached_decks(mtg_format="Legacy")
    assert [d["number"] for d in modern] == ["m1"]
    assert [d["number"] for d in legacy] == ["l1"]


def test_get_all_cached_decks_format_filter_is_case_insensitive(
    metagame_repo, archetype_deck_cache_file
):
    _write_cache(
        archetype_deck_cache_file,
        {"modern-tron": {"items": [{"event": "Modern Challenge", "number": "m1"}]}},
    )
    assert [d["number"] for d in metagame_repo.get_all_cached_decks(mtg_format="modern")] == ["m1"]
    assert [d["number"] for d in metagame_repo.get_all_cached_decks(mtg_format="MODERN")] == ["m1"]


# ============= get_all_cached_decks source filter and dedup =============


def test_get_all_cached_decks_source_filter_restricts_to_source(
    metagame_repo, archetype_deck_cache_file
):
    """source_filter='mtgo' must drop entries from other sources across all slugs."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {
                "items": [
                    {"name": "Tron MTGO", "number": "m1", "source": "mtgo"},
                    {"name": "Tron GF", "number": "g1", "source": "mtggoldfish"},
                ]
            },
            "legacy-burn": {"items": [{"name": "Burn MTGO", "number": "m2", "source": "mtgo"}]},
        },
    )

    result = metagame_repo.get_all_cached_decks(source_filter="mtgo")

    assert sorted(d["number"] for d in result) == ["m1", "m2"]
    assert all(d["source"] == "mtgo" for d in result)


def test_get_all_cached_decks_source_filter_both_returns_all_sources(
    metagame_repo, archetype_deck_cache_file
):
    """The 'both' sentinel must return every source, unlike a concrete filter."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {
                "items": [
                    {"name": "Tron MTGO", "number": "m1", "source": "mtgo"},
                    {"name": "Tron GF", "number": "g1", "source": "mtggoldfish"},
                ]
            },
        },
    )

    result = metagame_repo.get_all_cached_decks(source_filter="both")

    assert sorted(d["number"] for d in result) == ["g1", "m1"]


def test_get_all_cached_decks_dedupes_by_number_across_slugs(
    metagame_repo, archetype_deck_cache_file
):
    """A deck appearing under two slugs with the same 'number' must appear once."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {"items": [{"name": "Shared", "number": "dup", "date": "2026-04-01"}]},
            "modern-amulet": {
                "items": [{"name": "Shared Again", "number": "dup", "date": "2026-04-01"}]
            },
        },
    )

    result = metagame_repo.get_all_cached_decks()

    assert [d["number"] for d in result] == ["dup"]


def test_get_all_cached_decks_keeps_entries_without_number_or_href(
    metagame_repo, archetype_deck_cache_file
):
    """Entries lacking both 'number' and 'href' are kept (never dropped as duplicates)."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {
                "items": [
                    {"name": "Keyless A", "date": "2026-04-01"},
                    {"name": "Keyless B", "date": "2026-04-02"},
                ]
            },
        },
    )

    result = metagame_repo.get_all_cached_decks()

    names = {d["name"] for d in result}
    assert names == {"Keyless A", "Keyless B"}


def test_get_all_cached_decks_dedupes_by_href_when_number_absent(
    metagame_repo, archetype_deck_cache_file
):
    """When 'number' is absent, dedup falls back to the 'href' key."""
    _write_cache(
        archetype_deck_cache_file,
        {
            "modern-tron": {"items": [{"name": "By Href", "href": "/d/1", "date": "2026-04-01"}]},
            "modern-amulet": {
                "items": [{"name": "By Href Dup", "href": "/d/1", "date": "2026-04-01"}]
            },
        },
    )

    result = metagame_repo.get_all_cached_decks()

    assert [d["href"] for d in result] == ["/d/1"]


# ============= download_deck_content =============


def test_download_deck_content_requires_number(metagame_repo):
    """A deck without a 'number' field must raise ValueError."""
    with pytest.raises(ValueError):
        metagame_repo.download_deck_content({"name": "No Number"})


def test_download_deck_content_forwards_number_and_source_filter(metagame_repo, monkeypatch):
    """download_deck_content must return fetch_deck_text's output and forward args."""
    calls = []

    def fake_fetch(deck_number, source_filter=None):
        calls.append((deck_number, source_filter))
        return "deck text"

    monkeypatch.setattr("repositories.metagame_repository.fetch_deck_text", fake_fetch)

    result = metagame_repo.download_deck_content(
        {"name": "UR Murktide", "number": "42"}, source_filter="mtgo"
    )

    assert result == "deck text"
    assert calls == [("42", "mtgo")]


def test_download_deck_content_propagates_fetch_errors(metagame_repo, monkeypatch):
    """Exceptions from fetch_deck_text must propagate to the caller."""

    def boom(_number, source_filter=None):
        raise RuntimeError("network down")

    monkeypatch.setattr("repositories.metagame_repository.fetch_deck_text", boom)

    with pytest.raises(RuntimeError, match="network down"):
        metagame_repo.download_deck_content({"name": "UR Murktide", "number": "42"})


# ============= Background refresh remote-snapshot branch =============


def test_background_refresh_prefers_remote_snapshot(tmp_path, monkeypatch):
    """When a remote client returns fresh data, the callback gets it and no live scrape runs."""
    import threading

    remote_archetypes = [{"name": "UR Murktide"}, {"name": "Amulet Titan"}]
    remote = _FakeRemoteClient(archetypes=remote_archetypes)
    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=tmp_path / "archetypes.json",
        archetype_decks_cache_file=tmp_path / "decks.json",
        remote_snapshot_client=remote,
    )
    _write_cache(
        tmp_path / "archetypes.json",
        {"modern": {"timestamp": time.time() - 3600, "items": [{"name": "Stale"}]}},
    )

    live_calls = []
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_calls.append(1) or [],
    )

    received: list[list] = []
    done = threading.Event()

    def on_refresh(items):
        received.append(items)
        done.set()

    repo.get_archetypes_for_format("modern", on_background_refresh=on_refresh)

    assert done.wait(timeout=5), "background refresh did not complete in time"
    assert received == [remote_archetypes]
    assert live_calls == [], "live scrape must not run when the remote snapshot succeeds"


def test_background_refresh_falls_through_to_live_when_remote_raises(tmp_path, monkeypatch):
    """A remote-client exception inside the thread falls through to the live scrape."""
    import threading

    class _BoomClient:
        def get_archetypes_for_format(self, _fmt):
            raise RuntimeError("network error")

    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=tmp_path / "archetypes.json",
        archetype_decks_cache_file=tmp_path / "decks.json",
        remote_snapshot_client=_BoomClient(),
    )
    _write_cache(
        tmp_path / "archetypes.json",
        {"modern": {"timestamp": time.time() - 3600, "items": [{"name": "Stale"}]}},
    )

    live_archetypes = [{"name": "Living End"}]
    monkeypatch.setattr(
        "repositories.metagame_repository.get_archetypes",
        lambda _fmt: live_archetypes,
    )

    received: list[list] = []
    done = threading.Event()

    def on_refresh(items):
        received.append(items)
        done.set()

    repo.get_archetypes_for_format("modern", on_background_refresh=on_refresh)

    assert done.wait(timeout=5), "background refresh did not complete in time"
    assert received == [live_archetypes]


# ============= Deck lists come only from the bundle-hydrated cache =============
#
# MTGGoldfish is gone: the deck cache is written by the bundle client alone and
# read whatever its age. Nothing here may reach for a scraper.


def test_expired_deck_cache_is_still_served(archetype_cache_file, archetype_deck_cache_file):
    repo = MetagameRepository(
        cache_ttl=1,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    decks = [
        {"name": "Dimir Frog", "date": "2026-03-25", "source": "mtgo", "number": "m1"},
        {"name": "Dimir Frog", "date": "2026-03-26", "source": "mtgo", "number": "m2"},
    ]
    _write_cache(
        archetype_deck_cache_file,
        {"modern-dimir-frog": {"timestamp": time.time() - 7200, "items": decks}},
    )

    result = repo.get_decks_for_archetype(
        {"name": "Dimir Frog", "href": "modern-dimir-frog", "source": "mtgo"}
    )

    assert [deck["number"] for deck in result] == ["m2", "m1"]


def test_force_refresh_serves_the_same_cache(archetype_cache_file, archetype_deck_cache_file):
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    deck = {"name": "Burn", "date": "2026-03-25", "source": "mtgo", "number": "m1"}
    _write_cache(archetype_deck_cache_file, {"modern-burn": {"timestamp": 0, "items": [deck]}})

    assert repo.get_decks_for_archetype({"href": "modern-burn"}, force_refresh=True) == [deck]


def test_missing_or_corrupt_deck_cache_yields_no_decks_and_writes_nothing(
    archetype_cache_file, archetype_deck_cache_file
):
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    assert repo.get_decks_for_archetype({"href": "modern-burn", "name": "Burn"}) == []
    assert not archetype_deck_cache_file.exists()

    archetype_deck_cache_file.write_text("{bad json", encoding="utf-8")
    assert repo.get_decks_for_archetype({"href": "modern-burn", "name": "Burn"}) == []
    assert archetype_deck_cache_file.read_text(encoding="utf-8") == "{bad json"


def test_get_decks_respects_source_filters_and_sorting(
    archetype_cache_file, archetype_deck_cache_file
):
    repo = MetagameRepository(
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    items = [
        {"name": "Old cache", "date": "2024-03-04", "source": "legacy", "number": "1"},
        {"name": "MTGO New", "date": "03/05/2024", "source": "mtgo", "number": "3"},
        {"name": "MTGO Old", "date": "2024-03-01", "source": "mtgo", "number": "4"},
    ]
    _write_cache(archetype_deck_cache_file, {"test-decks": {"timestamp": 0, "items": items}})
    archetype = {"href": "test-decks", "name": "Test"}

    combined = repo.get_decks_for_archetype(archetype)
    assert [d["name"] for d in combined] == ["MTGO New", "Old cache", "MTGO Old"]
    assert repo.get_decks_for_archetype(archetype, source_filter="both") == combined

    mtgo_only = repo.get_decks_for_archetype(archetype, source_filter="mtgo")
    assert [d["name"] for d in mtgo_only] == ["MTGO New", "MTGO Old"]


def test_get_stats_counts_decks_from_the_bundle_when_remote_unavailable(tmp_path):
    """Without a remote snapshot the stats are counted from the hydrated caches.

    The window ends on the newest deck, not today, so an older bundle still
    describes its metagame.
    """
    repo = _make_repo(tmp_path, remote_client=_FakeRemoteClient(stats=None))
    _write_cache(
        tmp_path / "archetypes.json",
        {
            "modern": {
                "timestamp": 0,
                "items": [
                    {"name": "Boros Energy", "href": "modern-boros-energy", "source": "mtgo"},
                    {"name": "BR", "href": "modern-br", "source": "mtgo"},
                ],
            }
        },
    )
    _write_cache(
        tmp_path / "decks.json",
        {
            "modern-boros-energy": {
                "timestamp": 0,
                "items": [
                    {"date": "2026-11-09", "number": "1", "source": "mtgo"},
                    {"date": "2026-11-09", "number": "2", "source": "mtgo"},
                    {"date": "2026-11-08", "number": "3", "source": "mtgo"},
                    {"date": "2026-10-01", "number": "4", "source": "mtgo"},
                ],
            },
            "modern-br": {
                "timestamp": 0,
                "items": [{"date": "2026-11-07", "number": "5", "source": "mtgo"}],
            },
        },
    )

    stats = repo.get_stats_for_format("Modern")

    boros = stats["modern"]["Boros Energy"]["results"]
    assert len(boros) == 7
    assert max(boros) == "2026-11-09"
    assert boros["2026-11-09"] == 2
    assert boros["2026-11-08"] == 1
    assert sum(boros.values()) == 3, "a deck outside the window is not counted"
    assert stats["modern"]["BR"]["results"]["2026-11-07"] == 1
    assert len(stats["modern"]["Boros Energy"]["decks"]) == 4


def test_get_stats_force_refresh_skips_remote(tmp_path):
    remote = _FakeRemoteClient(stats={"modern": {"timestamp": 1.0}})
    repo = _make_repo(tmp_path, remote_client=remote)
    _write_cache(
        tmp_path / "archetypes.json",
        {"modern": {"timestamp": time.time(), "items": [{"name": "Burn", "href": "modern-burn"}]}},
    )

    stats = repo.get_stats_for_format("modern", force_refresh=True)

    assert remote.stats_calls == [], "remote client must not be consulted on force_refresh"
    assert set(stats["modern"]) == {"timestamp", "Burn"}


def test_get_stats_falls_back_to_bundle_when_remote_raises(tmp_path):
    class _BoomClient(_FakeRemoteClient):
        def get_metagame_stats_for_format(self, _fmt):
            raise RuntimeError("network error")

    repo = _make_repo(tmp_path, remote_client=_BoomClient(archetypes=None))
    _write_cache(
        tmp_path / "archetypes.json",
        {"modern": {"timestamp": time.time(), "items": [{"name": "Burn", "href": "modern-burn"}]}},
    )

    assert "Burn" in repo.get_stats_for_format("modern")["modern"]


# ============= Archetype-list cache key casing =============
#
# The repository keyed cache/archetype_list.json by the format string verbatim
# while the other writers lowercased it, so the file carried
# both "Modern" and "modern" with different contents and neither writer ever
# saw the other's work.


def test_archetype_list_cache_round_trips_across_key_casing(metagame_repo):
    metagame_repo._save_cached_archetypes("Modern", [{"name": "Boros Energy", "href": "boros"}])

    assert metagame_repo._load_cached_archetypes("modern") == [
        {"name": "Boros Energy", "href": "boros"}
    ]
    assert metagame_repo._load_cached_archetypes("  MODERN ") == [
        {"name": "Boros Energy", "href": "boros"}
    ]


def test_archetype_list_cache_written_by_the_repository_is_read_by_the_snapshot(
    archetype_cache_file, archetype_deck_cache_file
):
    """The two layers share one file; they must also share one key."""
    from repositories import metagame_snapshot

    repo = MetagameRepository(
        cache_ttl=3600,
        archetype_list_cache_file=archetype_cache_file,
        archetype_decks_cache_file=archetype_deck_cache_file,
    )
    repo._save_cached_archetypes("Modern", [{"name": "Boros Energy", "href": "boros"}])

    with patch.object(metagame_snapshot, "ARCHETYPE_LIST_CACHE_FILE", archetype_cache_file):
        assert metagame_snapshot.get_archetypes("modern") == [
            {"name": "Boros Energy", "href": "boros"}
        ]


def test_dual_case_archetype_list_file_is_migrated_without_losing_data(
    metagame_repo, archetype_cache_file
):
    """A file written by both spellings keeps every archetype it already had."""
    now = time.time()
    _write_cache(
        archetype_cache_file,
        {
            "Modern": {
                "timestamp": now,
                "items": [{"name": "Boros Energy", "href": "modern-boros-energy"}],
            },
            "modern": {
                "timestamp": now - 60,
                "items": [
                    {"name": "Boros Energy", "href": "modern-boros-energy"},
                    {"name": "Dimir Frog", "href": "modern-dimir-frog", "source": "mtgo"},
                ],
            },
            "Legacy": {"timestamp": now, "items": [{"name": "ANT", "href": "legacy-ant"}]},
        },
    )

    merged = metagame_repo._load_cached_archetypes("modern")
    assert [item["name"] for item in merged] == ["Boros Energy", "Dimir Frog"]

    # Writing any format collapses the file to canonical keys, leaving the
    # formats it did not touch intact.
    metagame_repo._save_cached_archetypes("Modern", [{"name": "Fresh", "href": "fresh"}])
    stored = json.loads(archetype_cache_file.read_text(encoding="utf-8"))
    assert sorted(stored) == ["legacy", "modern"]
    assert stored["modern"]["items"] == [{"name": "Fresh", "href": "fresh"}]
    assert metagame_repo._load_cached_archetypes("LEGACY") == [
        {"name": "ANT", "href": "legacy-ant"}
    ]
