"""Tests for BundleSnapshotClient."""

from __future__ import annotations

import io
import json
import sqlite3
import tarfile
import time
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest

from repositories.deck_text_cache import DeckTextCache
from repositories.format_card_pool_repository import FormatCardPoolRepository
from repositories.radar_repository import RadarRepository
from services.bundle_snapshot_client import (
    BundleSnapshotClient,
    BundleSnapshotError,
    reset_bundle_snapshot_client,
)
from services.bundle_snapshot_client.http import BundleResponse
from utils.constants import DECK_CACHE_DB_FILE

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FORMAT = "modern"
_SLUG = "boros-energy"


def _make_bundle(
    manifest: dict[str, Any] | None = None,
    archetypes: list[dict[str, Any]] | None = None,
    decks: list[dict[str, Any]] | None = None,
    deck_texts: list[dict[str, Any]] | None = None,
    card_pools: list[dict[str, Any]] | None = None,
    radars: list[dict[str, Any]] | None = None,
    mtgo_decklists: list[dict[str, Any]] | None = None,
) -> bytes:
    """Build an in-memory client-bundle.tar.gz for testing."""
    if manifest is None:
        manifest = {
            "schema_version": "1",
            "kind": "latest_manifest",
            "generated_at": "2026-03-26T12:00:00Z",
        }
    if archetypes is None:
        archetypes = [
            {
                "schema_version": "1",
                "kind": "archetype_list",
                "format": _FORMAT,
                "archetypes": [{"name": "Boros Energy", "href": _SLUG}],
            }
        ]
    if decks is None:
        decks = [
            {
                "schema_version": "1",
                "kind": "archetype_decks",
                "format": _FORMAT,
                "archetype": {"name": "Boros Energy", "href": _SLUG},
                "decks": [
                    {
                        "date": "2026-03-25",
                        "number": "1234",
                        "player": "player1",
                        "event": "Modern League",
                        "result": "5-0",
                        "name": _SLUG,
                        "source": "mtggoldfish",
                    }
                ],
            }
        ]
    if deck_texts is None:
        deck_texts = [
            {
                "schema_version": "1",
                "kind": "deck_text_blob",
                "format": _FORMAT,
                "source": "mtggoldfish",
                "deck_id": "1234",
                "deck_text": "4 Lightning Bolt\n\nSideboard\n2 Smash to Smithereens\n",
            }
        ]
    if card_pools is None:
        card_pools = [
            {
                "schema_version": "1",
                "kind": "format_card_pool",
                "format": _FORMAT,
                "generated_at": "2026-03-26T12:00:00Z",
                "source": "published-deck-texts",
                "total_decks_analyzed": 50,
                "decks_failed": 0,
                "cards": ["Lightning Bolt", "Counterspell"],
                "copy_totals": [
                    {"card_name": "Lightning Bolt", "copies_played": 200},
                    {"card_name": "Counterspell", "copies_played": 75},
                ],
            }
        ]
    if radars is None:
        radars = [
            {
                "schema_version": "1",
                "kind": "archetype_radar",
                "format": _FORMAT,
                "generated_at": "2026-03-26T12:00:00Z",
                "source": "published-deck-texts",
                "archetype": {"name": "Boros Energy", "href": _SLUG},
                "total_decks_analyzed": 50,
                "decks_failed": 0,
                "mainboard_cards": [
                    {
                        "card_name": "Lightning Bolt",
                        "appearances": 50,
                        "total_copies": 200,
                        "max_copies": 4,
                        "avg_copies": 4.0,
                        "inclusion_rate": 100.0,
                        "expected_copies": 4.0,
                        "copy_distribution": {"4": 50},
                    }
                ],
                "sideboard_cards": [
                    {
                        "card_name": "Counterspell",
                        "appearances": 25,
                        "total_copies": 50,
                        "max_copies": 2,
                        "avg_copies": 2.0,
                        "inclusion_rate": 50.0,
                        "expected_copies": 1.0,
                        "copy_distribution": {"2": 25, "0": 25},
                    }
                ],
            }
        ]

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:

        def _add(name: str, data: dict) -> None:
            raw = json.dumps(data).encode("utf-8")
            info = tarfile.TarInfo(name=name)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))

        _add("latest/latest.json", manifest)
        for arch in archetypes:
            fmt = arch.get("format", "modern")
            _add(f"latest/archetypes/{fmt}.json", arch)
        for deck_entry in decks:
            fmt = deck_entry.get("format", "modern")
            href = deck_entry.get("archetype", {}).get("href", "unknown")
            _add(f"latest/decks/{fmt}/{href}.json", deck_entry)
        for dt in deck_texts:
            fmt = dt.get("format", "modern")
            deck_id = dt.get("deck_id", "0")
            _add(f"archive/deck-texts/{fmt}/{deck_id}.json", dt)
        for card_pool in card_pools:
            fmt = card_pool.get("format", "modern")
            _add(f"latest/card-pools/{fmt}.json", card_pool)
        for radar in radars:
            fmt = radar.get("format", "modern")
            href = radar.get("archetype", {}).get("href", "unknown")
            _add(f"latest/radars/{fmt}/{href}.json", radar)
        if mtgo_decklists:
            for mtgo_entry in mtgo_decklists:
                fmt = mtgo_entry.get("format", "modern")
                _add(f"latest/mtgo-decklists/{fmt}.json", mtgo_entry)

    return buf.getvalue()


def _real_deck_cache_state() -> tuple[tuple[int, int] | None, ...]:
    """Existence/mtime/size of the real deck-text database and its WAL sidecar."""
    states: list[tuple[int, int] | None] = []
    for path in (DECK_CACHE_DB_FILE, DECK_CACHE_DB_FILE.with_suffix(".db-wal")):
        try:
            stat = path.stat()
        except OSError:
            states.append(None)
        else:
            states.append((stat.st_mtime_ns, stat.st_size))
    return tuple(states)


@pytest.fixture(autouse=True)
def _guard_real_deck_cache_db():
    """Fail any test in this module that writes to the developer's deck cache.

    Every artifact the client hydrates is addressed by a constructor path — but
    the deck-text writes used to reach past those for the module-level
    singleton, which resolves to the real ``cache/deck_cache.db``. So a test
    that had carefully wired five paths to ``tmp_path`` still wrote deck texts
    into the checkout. Two ``stat`` calls per test keep that from returning.

    It watches the file, not the writer, so running the app against the same
    install while the suite runs can trip it: the app writing a downloaded deck
    is indistinguishable here from a test doing it. A failure that survives a
    re-run with the app closed is a real leak.
    """
    before = _real_deck_cache_state()
    yield
    assert (
        _real_deck_cache_state() == before
    ), f"a test in this module wrote to the real deck cache at {DECK_CACHE_DB_FILE}"


@pytest.fixture
def tmp_client(tmp_path: Path) -> BundleSnapshotClient:
    """Return a BundleSnapshotClient wired to tmp_path files."""
    return BundleSnapshotClient(
        base_url="https://example.com",
        bundle_path="data/latest/client-bundle.tar.gz",
        archetype_list_cache_file=tmp_path / "archetype_list.json",
        archetype_decks_cache_file=tmp_path / "archetype_decks.json",
        format_card_pool_db_file=tmp_path / "format_card_pool.db",
        radar_db_file=tmp_path / "radar_cache.db",
        deck_text_cache_db_file=tmp_path / "deck_cache.db",
        stamp_file=tmp_path / "bundle_stamp.json",
        max_age=3600,
        request_timeout=30,
    )


# ---------------------------------------------------------------------------
# Stamp freshness
# ---------------------------------------------------------------------------


def test_stamp_fresh_skips_download(tmp_client: BundleSnapshotClient) -> None:
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps({"applied_at": time.time(), "generated_at": "2026-03-26T12:00:00Z"}),
        encoding="utf-8",
    )
    with patch.object(tmp_client, "_download_bundle") as mock_dl:
        result = tmp_client.apply()
    mock_dl.assert_not_called()
    updated, archetypes_by_format = result
    assert updated is False
    assert archetypes_by_format is None


def test_stale_stamp_triggers_download(tmp_client: BundleSnapshotClient) -> None:
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps({"applied_at": time.time() - 9999, "generated_at": "old"}),
        encoding="utf-8",
    )
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        result = tmp_client.apply()
    updated, _ = result
    assert updated is True


def test_missing_stamp_triggers_download(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        result = tmp_client.apply()
    updated, _ = result
    assert updated is True


@pytest.mark.parametrize("bad_applied_at", ["not-a-number", None, [1, 2, 3], {"x": 1}])
def test_non_numeric_applied_at_treated_as_stale(
    tmp_client: BundleSnapshotClient, bad_applied_at: Any
) -> None:
    """A non-numeric/None applied_at is treated as stale and forces a re-download.

    Guards the ``except (TypeError, ValueError)`` branch in ``_is_stamp_fresh``:
    a regression that crashed instead of returning ``False`` would fail here.
    """
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps({"applied_at": bad_applied_at, "generated_at": "2026-03-26T12:00:00Z"}),
        encoding="utf-8",
    )
    assert tmp_client._is_stamp_fresh() is False

    bundle = _make_bundle(manifest={"generated_at": "2026-04-01T00:00:00Z"})
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, _ = tmp_client.apply()
    assert updated is True


def test_unreadable_stamp_json_treated_as_missing(tmp_client: BundleSnapshotClient) -> None:
    """Garbage (non-JSON) stamp content is swallowed and triggers a fresh download.

    Exercises the ``except (OSError, ValueError, JSONDecodeError)`` branch in
    ``_read_stamp``: a corrupt stamp must not crash ``apply()``; instead the
    bundle is downloaded and a valid stamp is rewritten.
    """
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text("{ this is not valid json", encoding="utf-8")
    assert tmp_client._read_stamp() == {}

    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, _ = tmp_client.apply()

    assert updated is True
    rewritten = json.loads(tmp_client.stamp_file.read_text())
    assert rewritten["generated_at"] == "2026-03-26T12:00:00Z"
    assert isinstance(rewritten["applied_at"], (int, float))


def test_non_dict_stamp_json_treated_as_missing(tmp_client: BundleSnapshotClient) -> None:
    """A well-formed-but-non-dict stamp (e.g. a JSON list) is treated as missing."""
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
    assert tmp_client._read_stamp() == {}
    assert tmp_client._is_stamp_fresh() is False


# ---------------------------------------------------------------------------
# Conditional request (304) + manifest short-circuit
# ---------------------------------------------------------------------------


def test_stale_stamp_sends_conditional_headers(tmp_client: BundleSnapshotClient) -> None:
    """A stale stamp with stored validators issues a conditional request."""
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps(
            {
                "applied_at": time.time() - 9999,
                "generated_at": "2026-03-26T12:00:00Z",
                "etag": '"abc123"',
                "last_modified": "Thu, 26 Mar 2026 12:00:00 GMT",
            }
        ),
        encoding="utf-8",
    )
    with patch.object(
        tmp_client,
        "_http_get_bytes",
        return_value=BundleResponse(content=None, not_modified=True),
    ) as mock_get:
        tmp_client.apply()

    _, kwargs = mock_get.call_args
    assert kwargs["etag"] == '"abc123"'
    assert kwargs["last_modified"] == "Thu, 26 Mar 2026 12:00:00 GMT"


def test_not_modified_skips_merge_and_refreshes_stamp(tmp_client: BundleSnapshotClient) -> None:
    """A 304 response skips the merge but refreshes applied_at so the TTL resets."""
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    old_applied = time.time() - 9999
    tmp_client.stamp_file.write_text(
        json.dumps(
            {
                "applied_at": old_applied,
                "generated_at": "2026-03-26T12:00:00Z",
                "etag": '"abc123"',
            }
        ),
        encoding="utf-8",
    )
    with patch.object(
        tmp_client,
        "_http_get_bytes",
        return_value=BundleResponse(content=None, not_modified=True),
    ):
        updated, archetypes_by_format = tmp_client.apply()

    # The 304 short-circuit skips the parse + merge entirely: no cache artifacts
    # are written (proven via real on-disk state, not a spy on the parser).
    assert not tmp_client.archetype_list_cache_file.exists()
    assert not tmp_client.archetype_decks_cache_file.exists()
    assert not tmp_client.format_card_pool_db_file.exists()
    assert not tmp_client.radar_db_file.exists()
    assert updated is False
    assert archetypes_by_format is None
    stamp = json.loads(tmp_client.stamp_file.read_text())
    assert stamp["generated_at"] == "2026-03-26T12:00:00Z"
    assert stamp["etag"] == '"abc123"'
    assert stamp["applied_at"] > old_applied  # refreshed -> TTL reset


def test_unchanged_manifest_short_circuits_merge(tmp_client: BundleSnapshotClient) -> None:
    """When the server ignores validators but generated_at is unchanged, skip the merge."""
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps({"applied_at": time.time() - 9999, "generated_at": "2026-03-26T12:00:00Z"}),
        encoding="utf-8",
    )
    bundle = _make_bundle()  # default manifest generated_at == stored value
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply()

    # The merge must be genuinely skipped, not merely producing empty output:
    # none of the cache artifacts that hydration would create exist on disk.
    assert not tmp_client.archetype_list_cache_file.exists()
    assert not tmp_client.archetype_decks_cache_file.exists()
    assert not tmp_client.format_card_pool_db_file.exists()
    assert not tmp_client.radar_db_file.exists()
    assert updated is False
    assert archetypes_by_format is None


def test_apply_persists_validators_in_stamp(tmp_client: BundleSnapshotClient) -> None:
    """ETag / Last-Modified from a full download are persisted for the next request."""
    bundle = _make_bundle()
    response = BundleResponse(
        content=bundle,
        etag='"v2"',
        last_modified="Fri, 27 Mar 2026 12:00:00 GMT",
    )
    with patch.object(tmp_client, "_http_get_bytes", return_value=response):
        tmp_client.apply()

    stamp = json.loads(tmp_client.stamp_file.read_text())
    assert stamp["etag"] == '"v2"'
    assert stamp["last_modified"] == "Fri, 27 Mar 2026 12:00:00 GMT"


# ---------------------------------------------------------------------------
# Apply — cache hydration
# ---------------------------------------------------------------------------


def test_apply_writes_archetype_list_cache(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_list_cache_file.read_text())
    assert _FORMAT in data
    items = data[_FORMAT]["items"]
    assert len(items) == 1
    assert items[0]["href"] == _SLUG


def test_apply_writes_archetype_decks_cache(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_decks_cache_file.read_text())
    assert _SLUG in data
    items = data[_SLUG]["items"]
    assert len(items) == 1
    assert items[0]["number"] == "1234"


def test_apply_writes_stamp_file(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    stamp = json.loads(tmp_client.stamp_file.read_text())
    assert stamp["generated_at"] == "2026-03-26T12:00:00Z"
    assert "applied_at" in stamp


def test_apply_writes_format_card_pool_db(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    repo = FormatCardPoolRepository(tmp_client.format_card_pool_db_file)
    summary = repo.get_summary(_FORMAT)
    assert summary is not None
    assert summary.total_decks_analyzed == 50
    assert "Lightning Bolt" in repo.get_card_names(_FORMAT)
    assert repo.get_top_cards(_FORMAT, limit=1)[0].copies_played == 200


def test_apply_writes_radar_db(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    repo = RadarRepository(tmp_client.radar_db_file)
    radar = repo.get_radar(_FORMAT, _SLUG)
    assert radar is not None
    assert radar.archetype_name == "Boros Energy"
    assert radar.mainboard_cards[0].card_name == "Lightning Bolt"
    assert radar.sideboard_cards[0].card_name == "Counterspell"


def test_apply_merges_with_existing_archetype_list_cache(tmp_client: BundleSnapshotClient) -> None:
    existing = {"legacy": {"timestamp": 1.0, "items": [{"name": "ANT", "href": "ant"}]}}
    tmp_client.archetype_list_cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.archetype_list_cache_file.write_text(json.dumps(existing), encoding="utf-8")

    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_list_cache_file.read_text())
    assert "legacy" in data  # original preserved
    assert _FORMAT in data  # new entry added


def test_apply_migrates_case_variant_archetype_list_keys(tmp_client: BundleSnapshotClient) -> None:
    """Capitalised keys left behind by an older build are folded into the canonical one.

    The repository layer used to write "Modern" while this client wrote
    "modern", so one file ended up holding both with different contents and
    neither writer saw the other's work. Hydrating now migrates the old keys:
    the hydrated format is replaced by the bundle's authoritative list, and a
    format the bundle does not carry survives under its canonical key.
    """
    existing = {
        "Modern": {
            "timestamp": 1.0,
            "items": [{"name": "Amulet Titan", "href": "amulet-titan"}],
        },
        "Legacy": {"timestamp": 1.0, "items": [{"name": "ANT", "href": "ant"}]},
    }
    tmp_client.archetype_list_cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.archetype_list_cache_file.write_text(json.dumps(existing), encoding="utf-8")

    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_list_cache_file.read_text())
    assert sorted(data) == ["legacy", _FORMAT]
    assert [item["href"] for item in data[_FORMAT]["items"]] == [_SLUG]
    assert [item["href"] for item in data["legacy"]["items"]] == ["ant"]


def test_apply_multiple_formats(tmp_client: BundleSnapshotClient) -> None:
    archetypes = [
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "modern",
            "archetypes": [{"name": "X", "href": "x"}],
        },
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "legacy",
            "archetypes": [{"name": "Y", "href": "y"}],
        },
    ]
    bundle = _make_bundle(archetypes=archetypes, decks=[])
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_list_cache_file.read_text())
    assert "modern" in data
    assert "legacy" in data


# ---------------------------------------------------------------------------
# Download failure
# ---------------------------------------------------------------------------


def test_download_failure_raises_bundle_error(tmp_client: BundleSnapshotClient) -> None:
    with patch.object(tmp_client, "_http_get_bytes", return_value=None):
        with pytest.raises(BundleSnapshotError):
            tmp_client.apply()


def test_stamp_not_written_on_download_failure(tmp_client: BundleSnapshotClient) -> None:
    with patch.object(tmp_client, "_http_get_bytes", return_value=None):
        with pytest.raises(BundleSnapshotError):
            tmp_client.apply()
    assert not tmp_client.stamp_file.exists()


# ---------------------------------------------------------------------------
# Malformed bundle entries are skipped gracefully
# ---------------------------------------------------------------------------


def test_malformed_archetype_entry_skipped(tmp_client: BundleSnapshotClient) -> None:
    archetypes = [
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "modern",
            "archetypes": [{"name": "X", "href": "x"}],
        },
        {"schema_version": "1", "kind": "archetype_list"},  # missing format
    ]
    bundle = _make_bundle(archetypes=archetypes, decks=[])
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply()  # should not raise

    data = json.loads(tmp_client.archetype_list_cache_file.read_text())
    assert "modern" in data

    # The malformed (format-less) entry is filtered out of the returned payload too,
    # not just the on-disk cache.
    assert updated is True
    assert archetypes_by_format is not None
    assert set(archetypes_by_format) == {"modern"}
    assert archetypes_by_format["modern"][0]["href"] == "x"


def test_all_malformed_archetypes_return_none(tmp_client: BundleSnapshotClient) -> None:
    """When every archetype entry is malformed, archetypes_by_format is None but updated is True.

    Covers the ``result_archetypes = archetypes_by_format or None`` branch in
    ``apply()`` when the dict ends up empty.
    """
    archetypes = [
        {"schema_version": "1", "kind": "archetype_list"},  # missing format
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "",  # empty format
            "archetypes": [{"name": "X", "href": "x"}],
        },
    ]
    bundle = _make_bundle(archetypes=archetypes, decks=[])
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply()

    assert updated is True
    assert archetypes_by_format is None


def test_deck_entry_missing_href_skipped(tmp_client: BundleSnapshotClient) -> None:
    decks = [
        {
            "schema_version": "1",
            "kind": "archetype_decks",
            "format": "modern",
            "archetype": {},  # missing href
            "decks": [{"number": "1"}],
        }
    ]
    bundle = _make_bundle(decks=decks)
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()  # should not raise


# ---------------------------------------------------------------------------
# Deck text hydration
# ---------------------------------------------------------------------------


def test_apply_hydrates_deck_text_cache(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    result = DeckTextCache(db_path=tmp_client.deck_text_cache_db_file).get("1234")
    assert result is not None
    assert "Lightning Bolt" in result


def test_deck_text_hydration_skips_existing(tmp_client: BundleSnapshotClient) -> None:
    cache = DeckTextCache(db_path=tmp_client.deck_text_cache_db_file)
    cache.set("1234", "4 Existing Card\n", source="mtggoldfish")

    tmp_client._hydrate_deck_texts([("1234", "4 Lightning Bolt\n", "mtggoldfish")])

    # Original entry preserved (INSERT OR IGNORE)
    assert cache.get("1234") == "4 Existing Card\n"


def test_deck_text_entry_missing_deck_id_skipped(tmp_client: BundleSnapshotClient) -> None:
    deck_texts = [
        {
            "schema_version": "1",
            "kind": "deck_text_blob",
            "format": "modern",
            "source": "mtggoldfish",
            "deck_id": "",  # empty
            "deck_text": "4 Lightning Bolt\n",
        }
    ]
    bundle = _make_bundle(deck_texts=deck_texts)
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()  # should not raise


# ---------------------------------------------------------------------------
# apply() return value — archetypes_by_format
# ---------------------------------------------------------------------------


def test_apply_returns_archetypes_by_format(tmp_client: BundleSnapshotClient) -> None:
    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply()

    assert updated is True
    assert archetypes_by_format is not None
    assert _FORMAT in archetypes_by_format
    items = archetypes_by_format[_FORMAT]
    assert len(items) == 1
    assert items[0]["href"] == _SLUG


def test_apply_returns_archetypes_for_all_formats(tmp_client: BundleSnapshotClient) -> None:
    archetypes = [
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "modern",
            "archetypes": [{"name": "X", "href": "x"}],
        },
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": "legacy",
            "archetypes": [{"name": "Y", "href": "y"}],
        },
    ]
    bundle = _make_bundle(archetypes=archetypes, decks=[])
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply()

    assert updated is True
    assert archetypes_by_format is not None
    assert "modern" in archetypes_by_format
    assert "legacy" in archetypes_by_format
    assert archetypes_by_format["modern"][0]["href"] == "x"
    assert archetypes_by_format["legacy"][0]["href"] == "y"


def test_apply_returns_none_archetypes_when_stamp_fresh(tmp_client: BundleSnapshotClient) -> None:
    tmp_client.stamp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.stamp_file.write_text(
        json.dumps({"applied_at": time.time(), "generated_at": "2026-03-26T12:00:00Z"}),
        encoding="utf-8",
    )
    updated, archetypes_by_format = tmp_client.apply()
    assert updated is False
    assert archetypes_by_format is None


# ---------------------------------------------------------------------------
# on_archetypes_ready callback
# ---------------------------------------------------------------------------


def test_on_archetypes_ready_invoked_with_payload_before_phase2(
    tmp_client: BundleSnapshotClient,
) -> None:
    """The callback fires once with archetypes_by_format BEFORE Phase 2 hydration."""
    calls: list[dict[str, Any] | None] = []
    order: list[str] = []

    def _callback(archetypes_by_format: dict[str, list[dict[str, Any]]] | None) -> None:
        calls.append(archetypes_by_format)
        order.append("callback")

    bundle = _make_bundle()
    real_pools = tmp_client._hydrate_format_card_pools
    real_radars = tmp_client._hydrate_radars

    def _spy_pools(*args: Any, **kwargs: Any) -> Any:
        order.append("pools")
        return real_pools(*args, **kwargs)

    def _spy_radars(*args: Any, **kwargs: Any) -> Any:
        order.append("radars")
        return real_radars(*args, **kwargs)

    with (
        patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)),
        patch.object(tmp_client, "_hydrate_format_card_pools", side_effect=_spy_pools),
        patch.object(tmp_client, "_hydrate_radars", side_effect=_spy_radars),
    ):
        updated, archetypes_by_format = tmp_client.apply(on_archetypes_ready=_callback)

    assert updated is True
    assert len(calls) == 1
    assert calls[0] == archetypes_by_format
    assert calls[0] is not None
    assert _FORMAT in calls[0]
    assert calls[0][_FORMAT][0]["href"] == _SLUG
    # The callback must run before the expensive Phase 2 hydration.
    assert order[0] == "callback"
    assert "pools" in order and "radars" in order
    assert order.index("callback") < order.index("pools")
    assert order.index("callback") < order.index("radars")


def test_on_archetypes_ready_exception_does_not_abort_hydration(
    tmp_client: BundleSnapshotClient,
) -> None:
    """A raising callback is swallowed; Phase 2 caches are still written."""

    def _boom(_archetypes_by_format: dict[str, list[dict[str, Any]]] | None) -> None:
        raise RuntimeError("callback failed")

    bundle = _make_bundle()
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply(on_archetypes_ready=_boom)

    # apply() still succeeds despite the callback exception.
    assert updated is True
    assert archetypes_by_format is not None

    # Phase 2 (expensive) caches were still hydrated.
    repo = FormatCardPoolRepository(tmp_client.format_card_pool_db_file)
    assert repo.get_summary(_FORMAT) is not None
    radar_repo = RadarRepository(tmp_client.radar_db_file)
    assert radar_repo.get_radar(_FORMAT, _SLUG) is not None


def test_on_archetypes_ready_invoked_with_none_when_no_archetypes(
    tmp_client: BundleSnapshotClient,
) -> None:
    """With no usable archetypes the callback still fires exactly once, with None."""
    calls: list[dict[str, Any] | None] = []

    bundle = _make_bundle(archetypes=[], decks=[])
    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        updated, archetypes_by_format = tmp_client.apply(on_archetypes_ready=calls.append)

    assert updated is True
    assert archetypes_by_format is None
    assert calls == [None]


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------


def test_singleton_reset() -> None:
    from services.bundle_snapshot_client import get_bundle_snapshot_client

    reset_bundle_snapshot_client()
    c1 = get_bundle_snapshot_client()
    c2 = get_bundle_snapshot_client()
    assert c1 is c2
    reset_bundle_snapshot_client()


# ---------------------------------------------------------------------------
# MTGO decklist hydration
# ---------------------------------------------------------------------------

_MTGO_DECKLIST_ENTRY = {
    "schema_version": 1,
    "kind": "mtgo_decklists",
    "format": _FORMAT,
    "source": "mtgo.com",
    "days": 7,
    "events": [
        {
            "id": "modern-challenge-64-2026-03-31",
            "url": "https://www.mtgo.com/decklist/modern-challenge-64-2026-03-31",
            "title": "Modern Challenge 64",
            "publish_date": "2026-03-31T20:00:00Z",
            "event_type": "challenge",
            "decks_total": 2,
            "decks_cached": 2,
            "path": f"archive/mtgo-decklists/{_FORMAT}/modern-challenge-64-2026-03-31.json",
            "decks": [
                {
                    "number": "9001",
                    "date": "2026-03-31T20:00:00Z",
                    "event": "Modern Challenge 64",
                    "result": "7-0",
                    "player": "heroic_player",
                    "archetype": "Boros Energy",
                    "name": "Boros Energy",
                    "source": "mtgo",
                    "format": _FORMAT,
                    "deck_text": "4 Lightning Bolt\n\nSideboard\n2 Path to Exile\n",
                },
                {
                    "number": "9002",
                    "date": "2026-03-31T20:00:00Z",
                    "event": "Modern Challenge 64",
                    "result": "6-1",
                    "player": "another_player",
                    "archetype": "Unknown Archetype",  # should be skipped
                    "name": "Something Weird",
                    "source": "mtgo",
                    "format": _FORMAT,
                    "deck_text": "4 Dark Ritual\n",
                },
            ],
        }
    ],
}


def test_apply_merges_mtgo_decklists_into_archetype_cache(tmp_client: BundleSnapshotClient) -> None:
    """MTGO decks with matching archetype names are merged into the deck cache."""
    bundle = _make_bundle(mtgo_decklists=[_MTGO_DECKLIST_ENTRY])

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_decks_cache_file.read_text())
    assert _SLUG in data
    items = data[_SLUG]["items"]
    mtgo_items = [d for d in items if d.get("source") == "mtgo"]
    assert len(mtgo_items) == 1
    assert mtgo_items[0]["player"] == "heroic_player"
    assert mtgo_items[0]["result"] == "7-0"
    assert mtgo_items[0]["date"] == "2026-03-31"
    assert mtgo_items[0]["number"] == "9001"


def test_apply_mtgo_deck_text_stored_in_cache(tmp_client: BundleSnapshotClient) -> None:
    """Inline deck_text from MTGO bundle entries is stored in the deck text cache."""
    bundle = _make_bundle(mtgo_decklists=[_MTGO_DECKLIST_ENTRY])

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    # Read back through the database the client was configured with — the
    # second of the two call sites that used to write to the singleton.
    text = DeckTextCache(db_path=tmp_client.deck_text_cache_db_file).get("9001")
    assert text is not None
    assert "Lightning Bolt" in text


def test_apply_mtgo_unmatched_archetype_skipped(tmp_client: BundleSnapshotClient) -> None:
    """MTGO decks whose archetype name has no match in the archetype list are skipped."""
    bundle = _make_bundle(mtgo_decklists=[_MTGO_DECKLIST_ENTRY])

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    # "Unknown Archetype" (deck 9002) should not be stored
    text = DeckTextCache(db_path=tmp_client.deck_text_cache_db_file).get("9002")
    assert text is None


def test_hydrate_mtgo_returns_merged_count_skipping_unmatched(
    tmp_client: BundleSnapshotClient,
) -> None:
    """_hydrate_mtgo_decklists returns the count of matched decks (unmatched excluded).

    The entry has two decks but only one ("Boros Energy") matches a known
    archetype, so the merged total returned must be exactly 1.
    """
    archetype_entries = [
        {
            "schema_version": "1",
            "kind": "archetype_list",
            "format": _FORMAT,
            "archetypes": [{"name": "Boros Energy", "href": _SLUG}],
        }
    ]
    total = tmp_client._hydrate_mtgo_decklists(
        [_MTGO_DECKLIST_ENTRY], archetype_entries, now=time.time()
    )

    assert total == 1


def test_hydrate_mtgo_returns_zero_when_nothing_matches(
    tmp_client: BundleSnapshotClient,
) -> None:
    """With no matching archetypes, _hydrate_mtgo_decklists returns 0."""
    total = tmp_client._hydrate_mtgo_decklists(
        [_MTGO_DECKLIST_ENTRY], archetype_entries=[], now=time.time()
    )
    assert total == 0


def test_apply_mtgo_preserves_goldfish_decks(tmp_client: BundleSnapshotClient) -> None:
    """MTGGoldfish decks in the cache are preserved alongside merged MTGO decks."""
    bundle = _make_bundle(mtgo_decklists=[_MTGO_DECKLIST_ENTRY])

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_decks_cache_file.read_text())
    items = data[_SLUG]["items"]
    goldfish_items = [d for d in items if d.get("source") == "mtggoldfish"]
    mtgo_items = [d for d in items if d.get("source") == "mtgo"]
    assert len(goldfish_items) == 1  # from default _make_bundle decks
    assert len(mtgo_items) == 1


def test_apply_mtgo_deduplicates_on_re_hydration(tmp_client: BundleSnapshotClient) -> None:
    """Re-applying the bundle replaces previous MTGO entries rather than duplicating them."""
    bundle = _make_bundle(mtgo_decklists=[_MTGO_DECKLIST_ENTRY])

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()
        # Force a second apply by clearing the stamp
        tmp_client.stamp_file.unlink()
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_decks_cache_file.read_text())
    mtgo_items = [d for d in data[_SLUG]["items"] if d.get("source") == "mtgo"]
    assert len(mtgo_items) == 1  # not doubled


# ---------------------------------------------------------------------------
# Deck-text database injection
#
# Every artifact the client hydrates is addressed by a constructor path — the
# deck-text cache used to be the exception, reaching for the module-level
# singleton and so always writing to the real cache/deck_cache.db, whatever the
# client was constructed with. Tests that wired five paths to tmp_path were
# writing bundle deck texts into the developer's checkout.
# ---------------------------------------------------------------------------


def _deck_numbers_in_real_cache(deck_number: str) -> int:
    """Count rows for *deck_number* in the real database, without writing to it.

    ``immutable=1`` promises SQLite there are no writers, so it neither creates
    the -shm/-wal sidecars nor touches the file — a plain connection to a WAL
    database would.
    """
    if not DECK_CACHE_DB_FILE.exists():
        return 0
    uri = f"file:{DECK_CACHE_DB_FILE.as_posix()}?immutable=1"
    with sqlite3.connect(uri, uri=True) as conn:
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM deck_cache WHERE deck_number = ?", (deck_number,)
            ).fetchone()
        except sqlite3.DatabaseError:  # not our schema — nothing of ours in it
            return 0
    return int(row[0])


def test_apply_hydrates_deck_texts_into_the_configured_database(
    tmp_client: BundleSnapshotClient,
) -> None:
    """Bundle deck texts land in the client's database and nowhere else."""
    deck_id = f"isolation-probe-{uuid.uuid4().hex}"
    bundle = _make_bundle(
        deck_texts=[
            {
                "schema_version": "1",
                "kind": "deck_text_blob",
                "format": _FORMAT,
                "source": "mtggoldfish",
                "deck_id": deck_id,
                "deck_text": "4 Probe Lightning Bolt\n",
            }
        ]
    )
    before = _real_deck_cache_state()

    with patch.object(tmp_client, "_http_get_bytes", return_value=BundleResponse(content=bundle)):
        tmp_client.apply()

    stored = DeckTextCache(db_path=tmp_client.deck_text_cache_db_file).get(deck_id)
    assert stored is not None
    assert "Probe Lightning Bolt" in stored
    # The real database was neither created, modified, nor written into.
    assert _real_deck_cache_state() == before
    assert _deck_numbers_in_real_cache(deck_id) == 0


def test_deck_text_cache_defaults_to_the_shared_production_cache() -> None:
    """Unconfigured, the client still uses the process-wide singleton."""
    client = BundleSnapshotClient()
    singleton = Mock()

    with patch("repositories.deck_text_cache.get_deck_cache", return_value=singleton) as get_cache:
        assert client._deck_text_cache() is singleton

    assert client.deck_text_cache_db_file == DECK_CACHE_DB_FILE
    assert get_cache.call_count == 1


def test_deck_text_cache_honours_an_explicit_database(tmp_client: BundleSnapshotClient) -> None:
    """A configured database gets its own instance, reused across hydrations."""
    cache = tmp_client._deck_text_cache()

    assert cache.db_path == tmp_client.deck_text_cache_db_file
    assert tmp_client._deck_text_cache() is cache

    # And it is a working cache, not a bare path holder.
    cache.set("4242", "4 Ragavan, Nimble Pilferer\n", source="mtggoldfish")
    assert DeckTextCache(db_path=tmp_client.deck_text_cache_db_file).get("4242") is not None


def test_apply_drops_retired_mtggoldfish_rows_from_the_deck_cache(
    tmp_client: BundleSnapshotClient,
) -> None:
    """Rows scraped from MTGGoldfish by older app versions leave with the next bundle.

    No archetype list reaches their hrefs any more, but format-wide views read
    every entry, so stale paper results would keep mixing in.
    """
    tmp_client.archetype_decks_cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_client.archetype_decks_cache_file.write_text(
        json.dumps(
            {
                "amulet-titan": {
                    "timestamp": 0,
                    "items": [{"number": "g1", "source": "mtggoldfish"}],
                },
                "modern-living-end": {
                    "timestamp": 0,
                    "items": [
                        {"number": "g2", "source": "mtggoldfish"},
                        {"number": "m1", "source": "mtgo"},
                    ],
                },
            }
        )
    )
    with patch.object(
        tmp_client, "_http_get_bytes", return_value=BundleResponse(content=_make_bundle())
    ):
        tmp_client.apply()

    data = json.loads(tmp_client.archetype_decks_cache_file.read_text())
    assert "amulet-titan" not in data
    assert [d["number"] for d in data["modern-living-end"]["items"]] == ["m1"]
    assert _SLUG in data
