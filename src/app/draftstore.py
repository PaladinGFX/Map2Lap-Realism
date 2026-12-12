"""One SQLite transaction per Editor revision, including its undo stacks and response to a retried patch."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile


TABLES = ("draft", "entries", "items", "blobs", "meta")


class Conflict(Exception):
    """The database advanced after the caller read the draft."""


def database(path):
    """SQLite file beside the old draft JSON at path. Pure."""
    return Path(path).with_suffix(".sqlite3")


def active(path):
    """The authoritative file backing the draft at path."""
    db = database(path)
    return db if db.is_file() else Path(path)


def _json(value):
    """Compact UTF-8 bytes of one JSON value. Pure."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def request_key(body):
    """Digest for identifying a retry of the same request body. Pure."""
    return hashlib.sha256(json.dumps(body, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _get(db, table, key):
    row = db.execute(f"SELECT value FROM {table} WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _read(db, table):
    return {k: json.loads(v) for k, v in db.execute(f"SELECT key,value FROM {table}")}


def read(path):
    """Read the fields of the current draft from an existing database."""
    with closing(_ro(path)) as db:
        return _read(db, "draft")


def _ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def meta(path, key):
    """Read one metadata field in an existing database."""
    with closing(_ro(path)) as db:
        return _get(db, "meta", key)


def history(path, base, revision):
    """Read a consistent history of the requested draft, or None if the revision changed."""
    with closing(_ro(path)) as db:
        db.execute("BEGIN")
        if _get(db, "draft", "revision") != revision or _get(db, "draft", "base") != base:
            return None
        order = _get(db, "meta", "order")
        return {**order, **{k: _read(db, k) for k in ("entries", "items", "blobs")}} if order is not None else None


def _update(db, table, old, new):
    """Only entries added, changed or removed between two dictionaries are written."""
    changes = ((k, _json(v)) for k, v in new.items() if k not in old or old[k] != v)
    db.executemany(f"INSERT OR REPLACE INTO {table}(key,value) VALUES (?,?)", changes)
    db.executemany(f"DELETE FROM {table} WHERE key=?", ((k,) for k in old.keys() - new.keys()))


@contextmanager
def _transaction(path, fresh):
    """On first use publish a complete database; later revisions use SQLite's rollback journal."""
    temporary = None
    if fresh:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".map2lap_draft_", dir=path.parent)
        os.close(fd)
    try:
        with closing(sqlite3.connect(temporary or path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if fresh:
                for table in TABLES:
                    db.execute(f"CREATE TABLE {table} (key TEXT PRIMARY KEY, value BLOB NOT NULL) WITHOUT ROWID")
            yield db
        if temporary:
            # Saves in this server are serialized by trackedits._saving.
            os.replace(temporary, path)
            temporary = None
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def commit(path, previous, current, history_before, history_after, order, replay, limit):
    """Publish changed draft fields and undo contents together. None/None histories with an order reuse their stored contents."""
    fresh = not path.is_file()
    with _transaction(path, fresh) as db:
        if not fresh and _get(db, "draft", "revision") != previous["revision"]:
            raise Conflict()
        _update(db, "draft", {} if fresh else previous, current)
        # SQLite has the bytes of each BLOB in its header. The limit covers the entire merged JSON object.
        size = db.execute("SELECT 1+sum(length(key)+length(value)+4) FROM draft").fetchone()[0]
        if size > limit:
            raise ValueError("Too many changes")
        for table in ("entries", "items", "blobs"):
            if not fresh and order is None:
                db.execute(f"DELETE FROM {table}")
            elif history_after is not None:
                old = (history_before or {}).get(table, {}) if not fresh else {}
                _update(db, table, old, history_after[table])
        for key, value in (("order", order), ("replay", replay)):
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (key, _json(value)))


def set_history(path, base, revision, steps):
    """Replace the history of the exact target revision when a Save transfers its steps to a copy."""
    with _transaction(path, fresh=False) as db:
        if _get(db, "draft", "base") != base or _get(db, "draft", "revision") != revision:
            raise Conflict()
        for table in ("entries", "items", "blobs"):
            db.execute(f"DELETE FROM {table}")
            _update(db, table, {}, steps[table])
        order = {k: steps[k] for k in ("past", "future")}
        db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES ('order',?)", (_json(order),))
        db.execute("DELETE FROM meta WHERE key='replay'")
