"""Serialize periodic supervision for a single Master, independently of listeners."""
import logging
import threading
import time


class ManagementMonitor:
    """Run one sequence of probes, preparation publication and task dispatch per root."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.thread = None
        self._progress = None
        self._interval = None

    @property
    def healthy(self):
        """Only a complete successful cycle renews the liveness deadline."""
        with self._lock:
            return bool(self.thread and self.thread.is_alive() and not self._stop.is_set()
                        and time.monotonic() - self._progress <= max(60, 5 * self._interval))

    def start(self, interval, operations):
        """Reject competing loops before either can dispatch the same work."""
        if interval <= 0:
            raise ValueError("Master monitor interval must be positive")
        with self._lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError("Master monitor is already running")
            self._interval = interval
            self._stop.clear()
            self._progress = time.monotonic()
            self.thread = threading.Thread(target=self._run, args=(tuple(operations),),
                                           daemon=True, name="master-monitor")
            self.thread.start()

    def _run(self, operations):
        while not self._stop.wait(self._interval):
            healthy = True
            for operation in operations:
                if self._stop.is_set():
                    return
                try:
                    operation()
                except Exception:
                    healthy = False
                    logging.getLogger(__name__).exception("Master monitor failed during %s", operation.__name__)
            if healthy:
                self._progress = time.monotonic()

    def request_stop(self):
        """Stop scheduling while allowing an in-flight callback to finish."""
        self._stop.set()

    def stop(self, timeout):
        """Release the thread only after it has finished touching shared records."""
        with self._lock:
            self.request_stop()
            thread = self.thread
        if thread and thread.ident is not None and thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            if thread is not self.thread or (thread and thread.is_alive()):
                return False
            self.thread = None
            return True
