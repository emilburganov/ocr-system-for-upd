"""A per-document limit shared by page scheduling and API requests."""

from contextlib import contextmanager
from threading import Condition

MAX_PAGE_WORKERS = 16


class PageConcurrency:
    def __init__(self, workers, on_change=None):
        self._limit = workers
        self._active = 0
        self._condition = Condition()
        self._on_change = on_change

    @property
    def limit(self):
        with self._condition:
            return self._limit

    def reduce(self):
        with self._condition:
            if self._limit > 1:
                self._limit = max(1, self._limit // 2)
                if self._on_change:
                    self._on_change(self._limit)

    @contextmanager
    def request_slot(self):
        with self._condition:
            self._condition.wait_for(lambda: self._active < self._limit)
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()
