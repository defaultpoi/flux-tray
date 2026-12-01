"""media.db: one SQLite file for what the media code keeps (titles, episodes, podcasts, tracks, caches, counters).

One connection behind one lock, used from any thread, short transactions, WAL, so a change writes the rows
that changed and not a whole file (see docs/MEDIA-PLAN.md section 7 and the rules in docs/ARCHITECTURE.md).
Tables are made by `MIGRATIONS`, applied in order and counted in `PRAGMA user_version`. This module knows no
table but `meta`, and nothing of GTK or of the rest of the app.
"""

import contextlib
import json
import os
import sqlite3
import threading

from .log import _log


# SQL scripts, in order. Never edit one that has been released: add the next. Each runs in one transaction with
# the bump of user_version, so it is applied whole or not at all. A script must not contain BEGIN or COMMIT.
MIGRATIONS = (
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
    """,
)


class DbTooNew(Exception):
    """The file was made by a later version of the app than this one (it knows fewer migrations than the file counts)."""


class Db:
    """One open database. `path` is a file, or ':memory:'. `migrations` default to MIGRATIONS (tests give their own).
    Every method takes the lock for the length of the call only; `transaction()` holds it for the whole block."""

    def __init__(self, path, migrations=MIGRATIONS, timeout=10):
        """`timeout`: seconds to wait for another connection's write before an OperationalError ('database is locked')."""
        self.path = path
        self._migrations = tuple(migrations)
        self._lock = threading.RLock()
        self._depth = 0
        self._cx = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=timeout)
        try:
            self._cx.row_factory = sqlite3.Row
            self._cx.execute('PRAGMA journal_mode=WAL')  # (a memory database answers 'memory', which is fine)
            self._cx.execute('PRAGMA synchronous=NORMAL')
            self._cx.execute('PRAGMA foreign_keys=ON')
            rows = self._cx.execute('PRAGMA quick_check').fetchall()
            if rows[0][0] != 'ok':
                raise sqlite3.DatabaseError('quick_check: ' + '; '.join(str(r[0]) for r in rows[:3]))
            self._migrate()
        except BaseException:
            self._cx.close()
            raise

    def _migrate(self):
        version = self._cx.execute('PRAGMA user_version').fetchone()[0]
        if version > len(self._migrations):
            raise DbTooNew(f'{self.path} has {version} migrations applied; this version of the app knows {len(self._migrations)}')
        for number in range(version + 1, len(self._migrations) + 1):
            # a script that fails leaves its transaction open; the connection is closed by `__init__`, which undoes it
            self._cx.executescript(f'BEGIN IMMEDIATE;\n{self._migrations[number - 1]}\nPRAGMA user_version={number};\nCOMMIT;')

    @contextlib.contextmanager
    def transaction(self):
        """`with db.transaction():` takes the write lock at once (BEGIN IMMEDIATE), commits at the end and rolls back
        on an exception. One inside another is a savepoint of the outer: its exception undoes what it did, and
        only the outermost commits."""
        with self._lock:
            if self._depth:
                name = f'nested{self._depth}'
                self._cx.execute(f'SAVEPOINT {name}')
                self._depth += 1
                try:
                    yield self
                except BaseException:
                    self._cx.execute(f'ROLLBACK TO {name}')
                    self._cx.execute(f'RELEASE {name}')
                    raise
                else:
                    self._cx.execute(f'RELEASE {name}')
                finally:
                    self._depth -= 1
                return
            self._cx.execute('BEGIN IMMEDIATE')
            self._depth = 1
            try:
                yield self
                self._cx.execute('COMMIT')
            except BaseException:
                if self._cx.in_transaction:  # (a COMMIT that failed leaves it open)
                    self._cx.execute('ROLLBACK')
                raise
            finally:
                self._depth = 0

    def run(self, sql, params=()):
        """Runs one statement (on its own transaction unless inside `transaction()`); returns the rows it changed."""
        with self._lock:
            return self._cx.execute(sql, params).rowcount

    def many(self, sql, rows):
        """Runs `sql` for every one of `rows` in one transaction: all of them or none."""
        with self.transaction():
            return self._cx.executemany(sql, rows).rowcount

    def all(self, sql, params=()):
        """Every row of a query, as sqlite3.Row (by name or by position)."""
        with self._lock:
            return self._cx.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        """The first row of a query, or None."""
        with self._lock:
            return self._cx.execute(sql, params).fetchone()

    def value(self, sql, params=(), default=None):
        """The first column of the first row, or `default` when there is no row."""
        row = self.one(sql, params)
        return default if row is None else row[0]

    def get(self, key, default=None):
        """A value kept in `meta` (counters, last-run times and the like), as it was `put`."""
        raw = self.value('SELECT value FROM meta WHERE key = ?', (key,))
        return default if raw is None else json.loads(raw)

    def put(self, key, value):
        """Keeps any JSON value under `key` in `meta`, replacing what was there."""
        self.run('INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
                 (key, json.dumps(value)))

    def forget(self, key):
        self.run('DELETE FROM meta WHERE key = ?', (key,))

    def close(self):
        with self._lock:
            self._cx.close()


def _set_db_aside(path, why):
    """Moves a database the app cannot use to `path`.corrupt (one copy: a later one replaces it) and drops the
    -wal and -shm files that belonged to it, so the fresh one does not take them over."""
    name = os.path.basename(path)
    try:
        os.replace(path, path + '.corrupt')
    except OSError as error:
        _log(f'{name} is {why} and could not be moved aside ({error})')
        raise
    for suffix in ('-wal', '-shm'):
        with contextlib.suppress(FileNotFoundError):
            os.remove(path + suffix)
    _log(f'{name} is {why}; moved to {name}.corrupt and started afresh')


def open_db(path, migrations=MIGRATIONS):
    """A `Db` for `path`. A file that is not a database, or is damaged, is set aside (see `_set_db_aside`) and a new one
    is made, as state.json is; a database that is merely locked or cannot be opened is an error, never a reason to
    move it, and so is one made by a later version (`DbTooNew`)."""
    try:
        return Db(path, migrations)
    except sqlite3.DatabaseError as error:
        if type(error) is not sqlite3.DatabaseError:  # not a damaged file: OperationalError is locked, no permission, no disk
            raise
        _set_db_aside(path, f'not usable ({error})')
        return Db(path, migrations)
