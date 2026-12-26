"""Monotonic, rate-limited diagnostics for storage and service latency."""
import logging
import threading
import time


_last = {}
_guard = threading.Lock()


def slow(operation, elapsed, *, threshold=.1, severe=1., **fields):
    """Use static operation names and non-secret counters only. Limit each severity separately."""
    if elapsed < threshold:
        return
    level = logging.ERROR if elapsed >= severe else logging.WARNING
    now = time.monotonic()
    key = operation, level
    with _guard:
        if now - _last.get(key, -float("inf")) < 10:
            return
        _last[key] = now
    logging.getLogger(__name__).log(level, "Slow %s elapsed_ms=%.1f %s", operation, elapsed * 1000,
        " ".join(f"{name}={value}" for name, value in fields.items()))


class TimedLock:
    """Time outermost ownership only. Emit diagnostics after releasing the underlying lock."""

    def __init__(self, name, *, reentrant=False):
        self.name = name
        self._lock = threading.RLock() if reentrant else threading.Lock()
        self._local = threading.local()

    def acquire(self, blocking=True, timeout=-1):
        started = time.monotonic()
        if not self._lock.acquire(blocking, timeout):
            return False
        depth = getattr(self._local, "depth", 0)
        if not depth:
            self._local.acquired = time.monotonic()
            self._local.wait = self._local.acquired - started
        self._local.depth = depth + 1
        return True

    def release(self):
        self._lock.release()
        self._local.depth -= 1
        if not self._local.depth:
            held = time.monotonic() - self._local.acquired
            slow(self.name + ".wait", self._local.wait, thread=threading.current_thread().name)
            slow(self.name + ".hold", held, thread=threading.current_thread().name)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
