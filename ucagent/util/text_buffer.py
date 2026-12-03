"""Bounded display text, independent of execution results and durable evidence."""

from collections import deque
import threading


OMITTED = "[Earlier display text omitted]\n"
DISPLAY_CHARS = 64 * 1024
QUEUE_CHARS = 256 * 1024
LINE_CHARS = 4096


def text_tail(text, limit=DISPLAY_CHARS, *, lines=None):
    """Keep recent display text with a visible marker whenever a prefix is removed."""
    shortened = len(text) > limit
    if shortened:
        text = text[-(limit - len(OMITTED)):]
    if lines is not None and text.count("\n") > lines:
        text = text.rsplit("\n", lines)[-lines:]
        text = "\n".join(text)
        shortened = True
    return OMITTED + text[-(limit - len(OMITTED)):] if shortened else text


class TextBuffer:
    """Thread-safe text tail with bounded storage and bounded incremental consumption."""

    def __init__(self, max_chars=QUEUE_CHARS, max_chunks=4000):
        """Set independent text and object-count limits for producer bursts."""
        self.max_chars = max_chars
        self.max_chunks = max_chunks
        self._chunks = deque()
        self._size = 0
        self._omitted = False
        self._lock = threading.RLock()

    def append(self, text):
        """Retain the newest text without blocking a producer on UI rendering."""
        if not text:
            return
        with self._lock:
            if len(text) > self.max_chars:
                text = text[-self.max_chars:]
                self._omitted = True
            self._chunks.append(text)
            self._size += len(text)
            while self._size > self.max_chars or len(self._chunks) > self.max_chunks:
                first = self._chunks.popleft()
                excess = self._size - self.max_chars
                if 0 < excess < len(first) and len(self._chunks) < self.max_chunks:
                    self._chunks.appendleft(first[excess:])
                    self._size -= excess
                else:
                    self._size -= len(first)
                self._omitted = True

    def read(self, max_chars=None, *, max_lines=None):
        """Consume a bounded prefix, leaving unrendered text for subsequent ticks."""
        with self._lock:
            budget = self.max_chars + len(OMITTED) if max_chars is None else max_chars
            parts = []
            if self._omitted:
                # Treat the marker as ordinary queued text so even tiny reads are bounded.
                self._chunks.appendleft(OMITTED)
                self._size += len(OMITTED)
                self._omitted = False
            while self._chunks and budget > 0:
                chunk = self._chunks[0]
                take = min(len(chunk), budget)
                if max_lines is not None:
                    if max_lines <= 0:
                        break
                    candidate = chunk[:take]
                    if candidate.count("\n") >= max_lines:
                        take = len("\n".join(candidate.split("\n", max_lines)[:max_lines])) + 1
                    max_lines -= chunk[:take].count("\n")
                parts.append(chunk[:take])
                if take == len(chunk):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = chunk[take:]
                self._size -= take
                budget -= take
            return "".join(parts)

    def snapshot(self):
        """Copy bounded unread text without consuming it during view detachment."""
        with self._lock:
            return (OMITTED if self._omitted else "") + "".join(self._chunks)

    def clear(self):
        """Discard only this display buffer, including its pending omission marker."""
        with self._lock:
            self._chunks.clear()
            self._size = 0
            self._omitted = False

    def empty(self):
        """Report whether any display text remains queued."""
        with self._lock:
            return not self._chunks and not self._omitted
