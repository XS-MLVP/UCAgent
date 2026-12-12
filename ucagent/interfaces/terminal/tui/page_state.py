"""Session-private disk storage for detached page state, with no retained widget objects."""
import pickle
import sqlite3
import weakref


class PageStateStore:
    """Keep drafts and bounded rendered tails while old screens are unmounted."""

    def __init__(self):
        """Use an anonymous temporary database owned exclusively by this UI session."""
        # Page access stays on the UI thread; finalization can run on any GC thread.
        self.connection = sqlite3.connect("", check_same_thread=False)
        self.connection.execute("PRAGMA cache_size=-512")
        self.connection.execute("CREATE TABLE pages(identity TEXT PRIMARY KEY, state BLOB NOT NULL)")
        self._cleanup = weakref.finalize(self, self.connection.close)

    def save(self, identity, state):
        """Serialize only application-created state; never import external pickle files."""
        with self.connection:
            self.connection.execute("INSERT OR REPLACE INTO pages VALUES(?,?)", (identity, pickle.dumps(state)))

    def load(self, identity):
        """Read exactly one execution page without retaining the other visited pages."""
        row = self.connection.execute("SELECT state FROM pages WHERE identity=?", (identity,)).fetchone()
        return pickle.loads(row[0]) if row else None
