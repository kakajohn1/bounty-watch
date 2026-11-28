"""Base Watcher class.

Every watcher follows the same contract:

* ``fetch(config, trace) -> list[Item]`` is the only entry point.
* First thing it does is ``KillSwitch(config.kill_file).check()`` —
  when STOP exists, ``KillSwitchEngaged`` propagates (never caught).
* It NEVER raises anything else: any other exception is traced as an
  ``error`` event and ``fetch`` returns ``[]``.
* Read-only: no POST anywhere except to Keenable (via KeenableClient).
* Results are cut to ``config.max_items_per_source``.
* Items carry the correct ``source``, a stable ``id``, ``program``,
  ``title``, ``url``, ``status`` and ``raw`` (the untouched payload).
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..config import Config
from ..items import Item
from ..killswitch import KillSwitch, KillSwitchEngaged
from ..trace import Trace


class Watcher(ABC):
    """Base class for all Bounty Watch source watchers."""

    name: str = "base"

    def fetch(self, config: Config, trace: Trace) -> list[Item]:
        # (a) Kill switch FIRST — KillSwitchEngaged must propagate.
        KillSwitch(config.kill_file).check()
        try:
            items = self._fetch_impl(config, trace)
        except KillSwitchEngaged:
            raise
        except Exception as e:  # (b) never raise anything else
            trace.event("error", {"where": self.name, "message": str(e)})
            return []
        return list(items)[: config.max_items_per_source]

    @abstractmethod
    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        """Do the real work. May raise; ``fetch`` converts it to []."""
        raise NotImplementedError
