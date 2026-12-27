# MTGO Metagame Tools

A desktop application for Magic: The Gathering Online (MTGO) players providing metagame analysis, deck research, opponent tracking, and collection management.

![Python](https://img.shields.io/badge/python-3.11+-green)
![Platform](https://img.shields.io/badge/platform-Windows-lightgrey)
![License](https://img.shields.io/badge/license-MIT-orange)

[English](README.md) · [Português (Brasil)](README.pt-BR.md)

![MTGO Tools main window: the Modern archetype Boros Energy selected on the left with its recent tournament results, a 5-0 league decklist rendered as card images in the centre, and the Card Inspector on the right showing Ocelot Pride's art, printings and oracle text](docs/images/deck-research.png)

## Features

- **Metagame Analysis**: Browse top archetypes from MTGO leagues and challenges with win rates, popularity, and per-day deck counts. Radar view shows card inclusion rates across recent tournament decks.
- **Deck Research**: Browse archetype deck lists from recent MTGO results or paste directly, view average decklists from recent results.
- **Deck Builder**: Full card search with color, type, mana cost, oracle text, and format legality filters. Mana curve stats and collection ownership overlay.
- **Opponent Tracking**: Automatically detect opponents and fetch their recent decklists during a match. Fold away the sections you don't need, or shrink the tracker to a small floating icon that shows everything on hover.
- **Match History**: Parse MTGO game logs for comprehensive match history and win rate stats.
- **Sideboard Guides**: Create and manage matchup-specific sideboarding plans, stored per deck configuration.
- **Collection Management**: Import your MTGO collection via the .NET Bridge and see what cards you own or are missing for any deck.
- **Challenge Timer**: Alerts when MTGO challenge events are about to start.
- **Deck Version History**: Every save of a deck is recorded as a version. A rail beside the cards lists them, and a History tab shows the graph, the diff between any two, and puts an older version back on screen.
- **Archetype Baseline**: A Baseline tab for the deck on screen, splitting its archetype into the cards every list runs, the counts that move, and the slots that are actually yours, with the flex candidates ranked by play rate.
- **Goldfish**: Deal an opening hand off the mainboard, mulligan, draw, and play the cards out on a table.
- **Collection Diff**: Save what a deck needs and your collection does not have as a decklist file, ready to paste wherever you buy, trade, or rent cards.
- **Update Check**: File ▸ Check for updates looks for a newer release, verifies the installer against the checksum published with it, and installs it.

![Metagame Analysis window: a horizontal bar chart of Modern metagame share over the last 5 days, led by Goryo's Vengeance at 8.7%, beside a Metagame Changes panel listing archetypes that gained or lost share against the previous period](docs/images/metagame-analysis.png)

*Metagame share for the selected format and time window, with the period-over-period movers.*

![Archetype Radar window for Goryo's Vengeance in Modern: two tables listing every mainboard and sideboard card played across 17 analysed decks, each with its inclusion percentage and expected number of copies](docs/images/archetype-radar.png)

*Radar: inclusion rate and expected copies for every card an archetype played, mainboard and sideboard.*

![Top Cards window: a table aggregated from 761 Modern decks, ranking cards by total copies with mainboard and sideboard deck counts, all-decks and when-played averages, archetype counts and format legality](docs/images/top-cards.png)

*Format-wide card counts, with both "all decks" and Karsten-style "when played" averages.*

![Deck Builder panel: a card search filtered by the mana cost 1R with advanced filters expanded for type line, oracle text, mana value, colour identity and format, showing nine matching cards with their mana costs rendered as symbols, next to the loaded decklist](docs/images/deck-builder.png)

*Card search by name, mana cost, type, oracle text, colour identity and format legality.*

![Deck Stats tab: mana curve, colour share and card type breakdown for a 60-card Boros Energy deck, with a bar chart of the probability of each number of lands in the opening hand](docs/images/deck-stats.png)

*Per-deck mana curve, colour share, type breakdown and opening-hand land probabilities.*

## Installation

**Prerequisites**: Windows 10+, Python 3.11+, .NET 9.0 SDK (for MTGO Bridge).

```bash
git clone https://github.com/Pedrogush/MTGO_Tools.git
cd MTGO_Tools
pip install -r requirements-dev.txt
python main.py
```

## Development

Day-to-day development happens in WSL, while the app runtime target is Windows
(wxPython, MTGOSDK bridge, packaging). Linting, formatting, and most tests run
fine inside WSL; the full pytest suite (including wx-dependent tests) is run
against Windows Python via WSL interop:

```bash
# Format and lint (WSL or Windows)
black .
ruff check --fix .

# Run tests on the Windows-side Python from WSL
/init /mnt/c/Windows/System32/cmd.exe /c "pytest"

# Or, from Windows directly
pytest

# The fast way: non-UI tests across the cores, UI tests alongside them
python scripts/run_tests_fast.py
```

`pytest` on its own still runs everything, serially, as before. The two halves
split the way CI splits them: everything outside `tests/ui/` is independent and
runs under `pytest-xdist` (`pytest -n auto --ignore=tests/ui`), while the wx UI
tests create real top-level windows and run one at a time in one process
(`pytest tests/ui`). `scripts/run_tests_fast.py` runs both at once and prints
each half's result. Don't start the app, or a second UI run, while it is going:
the UI tests need the desktop to themselves, and the real-data guard fails the
run if the app writes to `config/` or `cache/` meanwhile.

CI installs the same pinned `black`, `ruff`, and `mypy` versions used locally
by reading `requirements-dev.txt`, so `pip install -r requirements-dev.txt`
already gives you the exact tool versions CI runs. See
`.github/VALIDATION_QUICKSTART.md` for the pre-commit validation flow that
mirrors CI (lint, format, compile, security).

### Running on Linux / WSLg

The runtime target is Windows, but the UI is plain wxPython and runs unmodified
on GTK3, which is handy for iterating on UI code without a Windows round-trip.
`scripts/run_linux.sh` sets that up: PyPI ships no Linux wheel for wxPython, so
it installs one from the wxPython "extras" index and skips the Windows-only pins
(`pythonnet`, `pyautogui`, `pynput` — they only back the MTGO bridge and screen
automation, which need the Windows MTGO client anyway).

```bash
scripts/run_linux.sh --setup --fetch-libs   # one-time
scripts/run_linux.sh                        # launch
```

`--fetch-libs` unpacks the system libraries the wx wheel links against into the
venv, for when you don't have root; with root, `apt-get install libsdl2-2.0-0
libsm6 libnotify4 libpcre2-32-0` covers it. MTGO integration is inert here — the
bridge needs the Windows client — so this is for UI and data work, not for
anything touching a live game.

### Versioning

Versions follow [semver](https://semver.org) and are computed **after the merge
lands on `main`**, never on a PR branch. The release workflow takes the newest
`vX.Y.Z` tag as its base, reads the commits since that tag, writes the resulting
number into the repo-root `VERSION` file — the single source of truth — and then
tags and publishes a GitHub Release with the built installer.

Inference on its own never proposes more than a patch, so anything bigger is
something you ask for: a `Version-Bump: minor` (or `Release-As: 2.4.0`) git
trailer on any commit in the range, including the merge commit. Writing
[Conventional Commit](https://www.conventionalcommits.org) subjects is still
what makes a release happen at all — `feat:`, `fix:` and `perf:` release, the
rest do not. [`docs/VERSIONING.md`](docs/VERSIONING.md) has the full rules and
the published-history bugs that shaped them.

### Automation CLI

The `automation` package can launch and control the wxPython app for manual UI
checks and E2E scripts:

```bash
python -m automation.cli open-app --wait
python -m automation.cli ping
python -m automation.cli screenshot --path screenshots/current.png
python -m automation.cli screenshot --headless --path screenshots/background.png
python -m automation.cli close-app
```

`screenshot --headless` is self-contained once the app is running with
automation enabled. It temporarily restores a minimized or hidden window for the
capture and returns it to the previous state afterward; no extra `cmd.exe` or
manual window-management step is required by the screenshot command itself.

See `automation/README.md` for port options, WSL interop notes, and close-app
behavior.

### GameLog / Match History Tests

`tests/test_gamelog_parser.py` parses local MTGO GameLog files and requires the `MTGO_USERNAME` environment variable. The venv activation scripts set this automatically. Tests are skipped when no GameLog directory is found.

### Code Quality

- **Black**: formatting (line length 100) — required, CI fails on diff
- **Ruff**: linting — required, CI fails on errors
- **mypy**: type checking (permissive mode) — **advisory only**; CI reports
  findings but does not block merges while typing coverage is incrementally
  improved
- **Bandit**: security linting — required, CI fails on issues
- **pip-audit**: dependency vulnerability scanning — advisory; audits
  `requirements.txt` and `requirements-dev.txt` explicitly

Tool versions are pinned in `requirements-dev.txt`; tool configuration lives
in `pyproject.toml`.

### Repo Reports

Two reports are generated from the whole source tree:

```bash
python scripts/generate_loc_report.py            # writes LOC_REPORT.md
python scripts/generate_dependency_diagrams.py   # writes docs/diagrams/graph.json + dependencies_level_*.svg
```

Neither is tracked on `main` or `develop`. Committing them meant every branch
conflicted on them and failed a freshness check, so they live on a branch of
their own instead: the `Refresh Generated Reports` workflow
(`.github/workflows/refresh-reports.yml`) rebuilds `automated/reports` from the
current default branch, regenerates both reports on top of it, and force-pushes
it — daily, and on demand from the Actions tab. Nothing is merged back, so
`automated/reports` is where you read them: it is always `main` plus the reports
as of the last run.

Run the scripts locally whenever you want (both support `--check` for drift
detection), but leave the output uncommitted — the workflow owns those files.

## Project Structure

```
├── main.py                            # Entry point (MetagameWxApp)
├── controllers/                       # Application coordination
│   ├── app_controller/                # AppController package (mixins: lifecycle,
│   │                                  # archetypes, decks, collection, bulk_data,
│   │                                  # card_data, settings, ui_callbacks)
│   └── session_manager.py
├── widgets/                           # wxPython UI
│   ├── frames/                        # Main window + standalone frames
│   │   ├── app_frame/                 # Main window
│   │   ├── match_history/             # Match history viewer
│   │   ├── metagame_analysis/         # Metagame analysis frame
│   │   ├── radar/                     # Radar analysis frame
│   │   ├── identify_opponent/         # Opponent identification
│   │   └── ...                        # splash, rules_browser, top_cards, etc.
│   ├── panels/                        # DeckResearchPanel, DeckBuilderPanel, etc.
│   ├── dialogs/                       # Modal dialogs (feedback, help, tutorial, ...)
│   ├── buttons/                       # Custom button widgets
│   ├── lists/                         # List/grid widgets
│   ├── mana_icon_factory/             # Mana symbol bitmap/SVG renderer + cache
│   └── stylize.py                     # wx styling helpers
├── services/                          # Business logic
│   ├── deck_service/                  # Parsing, averaging, text building
│   ├── collection_service/            # Cache, parsing, ownership, stats, exporter
│   ├── search_service/                # Basic/builder/deck search, filtering, mana
│   ├── image_service/                 # Bulk data, metadata, cache, download queue
│   ├── radar_service/                 # Radar aggregation + precomputed snapshots
│   ├── gamelog_service/               # MTGO game log discovery + parsing
│   ├── mtgo_bridge_service/           # Python facade + transport for the .NET bridge
│   ├── bundle_snapshot_client/        # Remote bundle snapshot HTTP client
│   ├── archetype_baseline_service/    # Archetype staples, partial staples, flex slots
│   ├── format_card_pool_service.py    # Format card pool cache
│   ├── archetype_resolver.py          # Archetype name normalization
│   ├── card_service.py                # Card lookup facade
│   ├── deck_workflow_service.py       # Deck save/load workflow
│   ├── deck_vcs_service.py            # Deck version history: what a save records
│   ├── deck_name.py                   # The deck's name, and the history it keys
│   ├── metagame_service.py            # Metagame queries
│   ├── comp_rules_service.py          # Comprehensive rules text
│   └── store_service.py               # App state persistence
├── repositories/                      # Data access
│   ├── card_repository/               # MTGJSON atomic-cards + collection files
│   ├── deck_repository/               # Deck DB + filesystem + UI state
│   ├── deck_vcs_repository/           # Git-backed deck versions, branches, diffs
│   ├── metagame_repository/           # Archetype/deck cache (JSON)
│   ├── radar_repository/              # Radar snapshots (SQLite)
│   ├── format_card_pool_repository/   # Format pools (SQLite)
│   ├── remote_snapshot_client/        # Remote bundle snapshot fetcher
│   ├── metagame_snapshot.py           # Reads archetypes/decks from the data bundle
│   └── deck_text_cache.py             # Deck text SQLite cache
├── utils/                             # Cross-cutting helpers
│   ├── atomic_io.py                   # Atomic file writes
│   ├── deck.py                        # Deck text parsing helpers
│   ├── background_worker.py           # Thread-pool helpers
│   ├── image_effects.py               # PIL image effects
│   ├── json_io.py                     # JSON read/write helpers
│   ├── logging_config.py              # Logging setup
│   ├── math_utils.py                  # Numeric helpers
│   ├── perf.py                        # Perf timers
│   ├── runtime_flags.py               # Runtime feature flags
│   ├── diagnostics.py                 # Diagnostic dumps
│   ├── find_opponent_names.py         # Opponent-name OCR helper
│   ├── constants/                     # Shared constants
│   └── i18n/                          # Translation helpers
├── dotnet/MTGOBridge/                 # .NET bridge (MTGOSDK)
├── automation/                        # Automation CLI, server, and E2E helpers
├── scripts/                           # Maintenance scripts (LOC + dep-graph reports, etc.)
└── tests/                             # pytest test suite
```

## MTGO Bridge

A .NET 9.0 component that reads collection and match data from the running MTGO client using MTGOSDK.

```bash
cd dotnet/MTGOBridge && dotnet build
```

MTGO must be running when using collection import features.

The app keeps one bridge process alive for the session and sends it commands
over stdin, instead of starting one per command: attaching to the MTGO client
costs several seconds every time, and several bridges attached at once slow one
another down. Setting `MTGO_BRIDGE_NO_SESSION=1` forces the old one-process-per-
command path. `dotnet/MTGOBridge/README.md` documents the protocol.

## Data Sources

- **Metagame data**: MTGO decklists from the [Videre Project](https://github.com/videre-project) API, published by [MTGO_Tools_Data](https://github.com/Pedrogush/MTGO_Tools_Data)
- **Card data**: [MTGJson](https://mtgjson.com/) atomic-cards database
- **Card images**: Scryfall bulk data + CDN
- **MTGO integration**: [MTGOSDK](https://github.com/videre-project/MTGOSDK)

## License

MIT — see LICENSE file.
