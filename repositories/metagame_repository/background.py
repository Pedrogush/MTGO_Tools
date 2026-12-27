"""Background archetype refresh thread for stale-while-revalidate reads."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from loguru import logger

import repositories.metagame_repository as _pkg

if TYPE_CHECKING:
    from repositories.metagame_repository.protocol import MetagameRepositoryProto

    _Base = MetagameRepositoryProto
else:
    _Base = object


class BackgroundRefreshMixin(_Base):
    """Spawn daemon threads that refresh the archetype cache without blocking."""

    def _trigger_background_refresh(
        self, mtg_format: str, callback: Callable[[list[dict[str, Any]]], None]
    ) -> None:
        """Fetch fresh archetypes in a daemon thread and call *callback* on success.

        Resolution order mirrors the main fetch (remote snapshot → bundle snapshot).
        On failure the exception is logged and *callback* is not invoked.
        """

        def _do_refresh() -> None:
            try:
                remote = self._remote_client_or_default()
                if remote is not None:
                    try:
                        fresh = remote.get_archetypes_for_format(mtg_format)
                        if fresh is not None:
                            self._save_cached_archetypes(mtg_format, fresh)
                            callback(fresh)
                            return
                    except Exception:
                        pass
                stale = self._load_cached_archetypes(mtg_format, max_age=None)
                fresh = _pkg.get_archetypes(mtg_format)
                self._save_cached_archetypes(mtg_format, fresh)
                # Without a remote snapshot this reads the same bundle-hydrated
                # list the caller was just served; only a list that actually
                # changed is worth a UI reload.
                if fresh != stale:
                    callback(fresh)
            except Exception as exc:
                logger.warning(f"[background-refresh] archetypes for {mtg_format} failed: {exc}")

        threading.Thread(target=_do_refresh, daemon=True, name=f"archetype-bg-{mtg_format}").start()
