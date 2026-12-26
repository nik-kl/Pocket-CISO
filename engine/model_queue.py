"""Queue in front of the language model. The model works on one call at a time; without a queue the waiting time counts against
the call's own timeout, and with three or more people asking at once answers are lost to it (docs/OPERATIONS.md, section 13)."""
from __future__ import annotations

import itertools
import threading
from contextlib import contextmanager
from typing import Iterator

from .config import LLM_PARALLEL, LLM_QUEUE_WAIT

CHECK, QUESTION, IMPORT = 0, 1, 2  # served in this order: finish a started answer, then the next question, imports in the gaps
MAX_WAITING = 16  # questions; each one holds a server thread (40 in total), /health and stage 1 need the others


class ModelQueue:
    def __init__(self, slots: int = LLM_PARALLEL, max_wait: float = LLM_QUEUE_WAIT, max_waiting: int = MAX_WAITING) -> None:
        self._cond = threading.Condition()
        self._free, self._slots, self._max_wait, self._max_waiting = slots, slots, max_wait, max_waiting
        self._waiting: list[tuple[int, int]] = []  # (rank, order of arrival)
        self._order = itertools.count()
        self._thread = threading.local()

    @contextmanager
    def slot(self, rank: int) -> Iterator[bool]:
        """True = the caller may use the model until the block ends. Only a question gives up; checks and imports wait."""
        got = self._enter(rank)
        if not got:
            self._thread.refused = True
        try:
            yield got
        finally:
            if got:
                with self._cond:
                    self._free += 1
                    self._cond.notify_all()

    def _enter(self, rank: int) -> bool:
        with self._cond:
            if rank == QUESTION and sum(r == QUESTION for r, _ in self._waiting) >= self._max_waiting:
                return False
            me = (rank, next(self._order))
            self._waiting.append(me)
            try:
                got = self._cond.wait_for(lambda: self._free > 0 and min(self._waiting) == me, self._max_wait if rank == QUESTION else None)
                if got:
                    self._free -= 1
                return got
            finally:
                self._waiting.remove(me)
                self._cond.notify_all()

    def take_refused(self) -> bool:
        """Was a question of this thread turned away since the last call? One request runs in one thread."""
        refused, self._thread.refused = getattr(self._thread, "refused", False), False
        return refused

    def status(self) -> dict[str, int]:
        with self._cond:
            return {"running": self._slots - self._free, "waiting": len(self._waiting)}


QUEUE = ModelQueue()
