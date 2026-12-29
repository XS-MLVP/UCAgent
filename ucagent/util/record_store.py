"""Transactional JSON records with indexed queries and bounded identity-preserving caches."""
from collections import OrderedDict
from collections.abc import MutableMapping
import copy
import json
import heapq
import os
from pathlib import Path
import sqlite3
import threading
import time
import weakref

from ucagent.util.timing import TimedLock, slow


class Record(dict):
    """Track nested edits while allowing callers to retain one live record identity."""

    def __init__(self, data, changed, lock):
        """Wrap JSON containers; callbacks belong to the enclosing root record."""
        self._changed, self._lock = changed, lock
        dict.__init__(self, ((k, self._wrap(v)) for k, v in data.items()))

    def _wrap(self, value):
        """Attach mutations of nested containers to the same pending transaction."""
        if isinstance(value, dict):
            return Record(value, self._changed, self._lock)
        if isinstance(value, list):
            return RecordList(value, self._changed, self._lock)
        return value

    def __deepcopy__(self, memo):
        """Detach exported values from persistence callbacks and synchronization."""
        return {copy.deepcopy(k, memo): copy.deepcopy(v, memo) for k, v in self.items()}

    def __setitem__(self, key, value):
        """Mark actual value changes, including nested JSON containers."""
        with self._lock:
            if key in self and self[key] == value:
                return
            dict.__setitem__(self, key, self._wrap(value))
            self._changed()

    def __delitem__(self, key):
        """Record removal under the store lock."""
        with self._lock:
            dict.__delitem__(self, key)
            self._changed()

    def update(self, *args, **kwargs):
        """Route bulk assignments through change tracking."""
        with self._lock:
            for key, value in dict(*args, **kwargs).items():
                self[key] = value

    def setdefault(self, key, default=None):
        """Return the actual tracked child, never an untracked input container."""
        with self._lock:
            if key not in self:
                self[key] = default
            return self[key]

    def pop(self, key, *default):
        """Remove a key while preserving dictionary missing-key semantics."""
        with self._lock:
            if key not in self:
                if default:
                    return default[0]
                raise KeyError(key)
            value = self[key]
            del self[key]
            return value

    def clear(self):
        """Remove all fields as one tracked mutation."""
        with self._lock:
            if self:
                dict.clear(self)
                self._changed()

    def popitem(self):
        """Remove the last field through the same mutation boundary."""
        key = next(reversed(self))
        return key, self.pop(key)

    def __ior__(self, other):
        """Keep dictionary union assignments tracked."""
        self.update(other)
        return self


class RecordList(list):
    """Track mutable JSON arrays inside a record."""

    def __init__(self, values, changed, lock):
        """Use the same wrapping and mutation owner as enclosing mappings."""
        self._owner = Record({}, changed, lock)
        list.__init__(self, (self._owner._wrap(v) for v in values))

    def __deepcopy__(self, memo):
        """Export ordinary JSON lists."""
        return [copy.deepcopy(value, memo) for value in self]

    def __setitem__(self, key, value):
        """Track scalar and slice replacement."""
        with self._owner._lock:
            value = [self._owner._wrap(v) for v in value] if isinstance(key, slice) else self._owner._wrap(value)
            list.__setitem__(self, key, value)
            self._owner._changed()

    def __delitem__(self, key):
        """Track scalar and slice deletion."""
        with self._owner._lock:
            list.__delitem__(self, key)
            self._owner._changed()

    def append(self, value):
        """Append one tracked value."""
        self[len(self):] = [value]

    def extend(self, values):
        """Append an iterable as one mutation."""
        self[len(self):] = list(values)

    def insert(self, index, value):
        """Insert one value with list index semantics."""
        with self._owner._lock:
            list.insert(self, index, self._owner._wrap(value))
            self._owner._changed()

    def pop(self, index=-1):
        """Remove and return one value."""
        with self._owner._lock:
            value = list.pop(self, index)
            self._owner._changed()
            return value

    def remove(self, value):
        """Remove the first matching value."""
        del self[self.index(value)]

    def clear(self):
        """Clear the array through tracked deletion."""
        del self[:]

    def sort(self, *args, **kwargs):
        """Persist reordered values."""
        with self._owner._lock:
            list.sort(self, *args, **kwargs)
            self._owner._changed()

    def reverse(self):
        """Persist reversed values."""
        with self._owner._lock:
            list.reverse(self)
            self._owner._changed()

    def __iadd__(self, values):
        """Track in-place concatenation."""
        self.extend(values)
        return self

    def __imul__(self, count):
        """Track in-place repetition."""
        self[:] = list(self) * count
        return self


class RecordDatabase:
    """Own one SQLite connection and atomic dirty-record commits across collections."""

    def __init__(self, path, *, concurrent=False):
        """Create private indexed storage without loading history into Python."""
        self.lock = TimedLock("records.state", reentrant=True) if concurrent else threading.RLock()
        # Single-threaded stores also call flush under their own record lock.
        self.commit_lock = TimedLock("records.writer", reentrant=True) if concurrent else self.lock
        self._revision = 0
        self.collections = {}
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        self.connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._cleanup = weakref.finalize(self, self.connection.close)
        try:
            self._closed = False
            version = self.connection.execute('PRAGMA user_version').fetchone()[0]
            populated = self.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
            if (populated and version != 1) or version not in (0, 1):
                raise ValueError("Unsupported record database version. Preserve this directory and use a new one.")
            self.connection.execute('PRAGMA cache_size=-2048')
            self.connection.execute('PRAGMA journal_mode=WAL')
            self.connection.execute('PRAGMA synchronous=FULL')
            self.connection.executescript('''
                CREATE TABLE IF NOT EXISTS records (
                    collection TEXT NOT NULL, key TEXT NOT NULL, data TEXT NOT NULL,
                    status TEXT, owner TEXT, client TEXT, business TEXT, submission TEXT,
                    source TEXT, workflow TEXT, dut TEXT, queue REAL, evidence TEXT, workspace TEXT,
                    PRIMARY KEY(collection, key)
                );
                CREATE TABLE IF NOT EXISTS record_counts (
                    collection TEXT NOT NULL, status TEXT NOT NULL, count INTEGER NOT NULL,
                    PRIMARY KEY(collection,status)
                );
                CREATE TRIGGER IF NOT EXISTS records_insert_count AFTER INSERT ON records BEGIN
                    INSERT INTO record_counts VALUES(new.collection,'*',1) ON CONFLICT(collection,status) DO UPDATE SET count=count+1;
                    INSERT INTO record_counts VALUES(new.collection,coalesce(new.status,''),1) ON CONFLICT(collection,status) DO UPDATE SET count=count+1;
                END;
                CREATE TRIGGER IF NOT EXISTS records_delete_count AFTER DELETE ON records BEGIN
                    UPDATE record_counts SET count=count-1 WHERE collection=old.collection AND status IN ('*',coalesce(old.status,''));
                END;
                CREATE TRIGGER IF NOT EXISTS records_update_count AFTER UPDATE OF status ON records WHEN old.status IS NOT new.status BEGIN
                    UPDATE record_counts SET count=count-1 WHERE collection=old.collection AND status=coalesce(old.status,'');
                    INSERT INTO record_counts VALUES(new.collection,coalesce(new.status,''),1) ON CONFLICT(collection,status) DO UPDATE SET count=count+1;
                END;
                CREATE TABLE IF NOT EXISTS changes (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, collection TEXT NOT NULL,
                    key TEXT NOT NULL, deleted INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS changes_collection ON changes(collection, seq);
            ''')
            for field in ('status', 'owner', 'client', 'business', 'submission', 'source', 'workflow', 'dut', 'queue', 'evidence', 'workspace'):
                self.connection.execute(f'CREATE INDEX IF NOT EXISTS records_{field} ON records(collection, {field}, key)')
            self.connection.execute("PRAGMA user_version=1")
            self.connection.commit()
            self.reader = self.connection
            if concurrent:
                self.reader = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro",
                                              uri=True, check_same_thread=False)
                self._close_reader = weakref.finalize(self, self.reader.close)
                self.reader.execute("PRAGMA query_only=ON")
        except BaseException:
            self._cleanup()
            raise

    def collection(self, name, *, encode=None, decode=None, index=None):
        """Bind one owner for a named collection."""
        if name not in self.collections:
            self.collections[name] = RecordCollection(self, name, encode=encode, decode=decode, index=index)
        return self.collections[name]

    def snapshot_pending(self):
        """Detach one cross-collection batch under the state lock, in writer order."""
        with self.lock:
            return [(collection, key, collection.revisions[key], copy.deepcopy(row))
                    for collection in self.collections.values() for key, row in collection.dirty.items()]

    def commit_snapshot(self, batch):
        """Called by the serialized writer. A failed transaction leaves every revision dirty."""
        if not batch:
            return
        start = time.monotonic()
        encoded_rows = []
        for collection, key, revision, value in batch:
            if value is not None:
                indexes = collection.index(value)
                encoded = json.dumps(collection.encode(value), ensure_ascii=False)
                encoded_rows.append((indexes, encoded, len(json.dumps(value).encode("utf-8"))))
            else:
                encoded_rows.append((None, None, 0))
        prepared = time.monotonic()
        with self.connection:
            for (collection, key, _, row), (indexes, encoded, _) in zip(batch, encoded_rows):
                if row is None:
                    self.connection.execute('DELETE FROM records WHERE collection=? AND key=?', (collection.name, key))
                else:
                    self.connection.execute('''INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(collection,key) DO UPDATE SET data=excluded.data,
                        status=excluded.status, owner=excluded.owner, client=excluded.client,
                        business=excluded.business, submission=excluded.submission, source=excluded.source,
                        workflow=excluded.workflow, dut=excluded.dut, queue=excluded.queue,
                        evidence=excluded.evidence, workspace=excluded.workspace''',
                        (collection.name, key, encoded, *(indexes.get(field) for field in
                          ('status','owner','client','business','submission','source','workflow','dut','queue','evidence','workspace'))))
                self.connection.execute('INSERT INTO changes(collection,key,deleted) VALUES(?,?,?)',
                                        (collection.name, key, int(row is None)))
            committing = time.monotonic()
        committed = time.monotonic()
        with self.lock:
            touched = {}
            for (collection, key, revision, row), (_, _, size) in zip(batch, encoded_rows):
                if collection.revisions.get(key) == revision:
                    del collection.dirty[key]
                    del collection.revisions[key]
                    if row is not None and key in collection.cache:
                        collection.sizes[key] = size
                    touched[collection.name] = collection
            for collection in touched.values():
                collection.trim()
        slow("SQLite transaction", committed - start, records=len(batch),
             encode_ms=round((prepared-start)*1000, 1), sql_ms=round((committing-prepared)*1000, 1),
             commit_ms=round((committed-committing)*1000, 1))

    def flush(self):
        """Commit only changed records, publishing changes in the same transaction."""
        with self.commit_lock:
            self.commit_snapshot(self.snapshot_pending())

    def close(self):
        """Flush before releasing the database connection."""
        with self.commit_lock, self.lock:
            if not self._closed:
                self.flush()
                if self.reader is not self.connection:
                    self._close_reader()
                self._cleanup()
                self._closed = True


class RecordCollection(MutableMapping):
    """Lazy mutable records; clean caches are bounded and externally held identities stay valid."""

    CACHE_RECORDS = 64
    CACHE_BYTES = 2 * 1024 * 1024

    def __init__(self, database, name, *, encode=None, decode=None, index=None):
        """Attach codecs and SQL index extraction to the storage owner."""
        self.database, self.name = database, name
        self.encode = encode or dict
        self.decode = decode or dict
        self.index = index or (lambda row: {})
        self.cache = OrderedDict()
        self.identities = weakref.WeakValueDictionary()
        self.dirty = {}
        self.revisions = {}
        self.sizes = {}

    def _stage(self, key, value):
        """A newer revision always wins, including delete, replace and nested edits."""
        self.database._revision += 1
        self.revisions[key] = self.database._revision
        self.dirty[key] = value

    def trim(self):
        """Evict clean cache entries by both count and serialized byte charge."""
        for key in list(self.cache):
            if len(self.cache) <= self.CACHE_RECORDS and sum(self.sizes.values()) <= self.CACHE_BYTES:
                break
            if key not in self.dirty:
                self.cache.pop(key)
                self.sizes.pop(key, None)

    def _attach(self, key, data):
        """Register weak identity so eviction cannot fork an externally retained record."""
        owner = weakref.ref(self)
        holder = []
        def changed():
            """Pin this root until its next successful transaction."""
            collection = owner()
            root = holder[0]
            if collection is not None and root is not None:
                if collection.identities.get(key) is not root:
                    raise RuntimeError('Cannot mutate a replaced or deleted record')
                collection._stage(key, root)
        row = Record(data, changed, self.database.lock)
        # A retained nested value must keep its owning root writable after cache eviction.
        # The collector releases this cycle when neither root nor children have callers.
        holder.append(row)
        self.identities[key] = row
        self.cache[key] = row
        self.sizes[key] = len(json.dumps(data).encode('utf-8'))
        self.trim()
        return row

    def __getitem__(self, key):
        """Read one record, reusing an existing mutable identity when held by a caller."""
        with self.database.lock:
            if key in self.dirty and self.dirty[key] is None:
                raise KeyError(key)
            row = self.identities.get(key)
            if row is not None:
                return row
            saved = self.database.reader.execute('SELECT data FROM records WHERE collection=? AND key=?',
                                                       (self.name, key)).fetchone()
            if saved is None:
                raise KeyError(key)
            return self._attach(key, self.decode(json.loads(saved[0])))

    def __setitem__(self, key, value):
        """Stage replacement in the next atomic database commit."""
        with self.database.lock:
            row = self._attach(key, copy.deepcopy(value))
            self._stage(key, row)

    def setdefault(self, key, default=None):
        """Return the tracked root after insertion, rather than the caller's input dict."""
        with self.database.lock:
            try:
                return self[key]
            except KeyError:
                self[key] = default
                return self[key]

    def __delitem__(self, key):
        """Stage deletion and invalidate the old mutable identity."""
        with self.database.lock:
            self[key]
            self._stage(key, None)
            self.identities.pop(key, None)
            self.cache.pop(key, None)
            self.sizes.pop(key, None)

    def __iter__(self):
        """Stream keys in bounded batches; callers should prefer indexed selection."""
        yield from self.keys_where()

    def __len__(self):
        """Count committed and pending keys without committing another owner's changes."""
        with self.database.lock:
            saved = self.database.reader.execute(
                "SELECT count FROM record_counts WHERE collection=? AND status='*'", (self.name,)).fetchone()
            count = saved[0] if saved else 0
            for key, value in self.dirty.items():
                exists = self.database.reader.execute(
                    'SELECT 1 FROM records WHERE collection=? AND key=?', (self.name, key)).fetchone()
                count += int(value is not None) - int(bool(exists))
            return count

    def keys_where(self, *, after='', before='', limit=None, key_length_order=False, **filters):
        """Merge indexed committed keys with pending mutations without an implicit commit."""
        allowed = {'status','owner','client','business','submission','source','workflow','dut','queue','evidence','workspace'}
        if filters.keys() - allowed:
            raise ValueError('Unsupported record query')
        if limit is not None and limit < 0:
            raise ValueError('Negative record query limit')
        if after and before:
            raise ValueError('Use either after or before, not both')
        # Canonical numbered IDs have equal-width padding until their first overflow.
        def order(key):
            return (len(key), key) if key_length_order else (key,)
        expression = 'length(key),key' if key_length_order else 'key'
        comparison = '<' if before else '>'
        placeholders = '(?,?)' if key_length_order else '?'
        boundary = before or after
        with self.database.lock:
            dirty = set(self.dirty)
            pending = []
            for key, row in self.dirty.items():
                if row is None or (order(key) >= order(before) if before else order(key) <= order(after)):
                    continue
                indexes = self.index(row)
                if all(indexes.get(field) in value if isinstance(value, (list, tuple, set, frozenset))
                       else indexes.get(field) == value for field, value in filters.items()):
                    pending.append(key)
        clauses = ['collection=?', f'({expression}){comparison}{placeholders}']
        args = [self.name, *order(boundary)]
        for field, value in filters.items():
            if isinstance(value, (list, tuple, set, frozenset)):
                if not value:
                    return
                clauses.append(field + ' IN (' + ','.join('?' for _ in value) + ')')
                args.extend(value)
            else:
                clauses.append(field + '=?')
                args.append(value)
        def persisted():
            """Fetch keyset batches, excluding keys owned by the pending transaction."""
            parameters = list(args)
            while True:
                with self.database.lock:
                    rows = self.database.reader.execute(
                        'SELECT key FROM records WHERE ' + ' AND '.join(clauses)
                        + ' ORDER BY ' + (expression.replace(',', ' DESC,') + ' DESC' if before else expression)
                        + ' LIMIT 100', parameters).fetchall()
                for (key,) in rows:
                    if key not in dirty:
                        yield key
                if len(rows) < 100:
                    return
                parameters[1:1 + len(order(boundary))] = order(rows[-1][0])
        for number, key in enumerate(heapq.merge(sorted(pending, key=order, reverse=bool(before)), persisted(), key=order, reverse=bool(before))):
            if limit is not None and number >= limit:
                break
            yield key

    def select(self, *, after='', limit=None, **filters):
        """Yield indexed records without allocating an all-history list."""
        for key in self.keys_where(after=after, limit=limit, **filters):
            yield self[key]
