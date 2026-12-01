import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from facade import rt


A = 'CREATE TABLE a (x INTEGER);'
B = 'CREATE TABLE b (y INTEGER);'


class DbCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = os.path.join(self.dir, 'media.db')

    def open(self, migrations=rt.MIGRATIONS, path=None):
        db = rt.open_db(path or self.path, migrations)
        self.addCleanup(db.close)
        return db

    def tables(self, db):
        return sorted(r[0] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'table'"))


class TestMigrations(DbCase):
    def test_a_new_file_gets_the_meta_table_and_the_count_of_migrations(self):
        db = self.open()
        self.assertIn('meta', self.tables(db))
        self.assertEqual(db.value('PRAGMA user_version'), len(rt.MIGRATIONS))

    def test_a_new_file_gets_every_migration_in_order(self):
        db = self.open([A, 'INSERT INTO a VALUES (1);', B])
        self.assertEqual(self.tables(db), ['a', 'b'])
        self.assertEqual(db.value('SELECT x FROM a'), 1)  # the second ran after the first made the table
        self.assertEqual(db.value('PRAGMA user_version'), 3)

    def test_a_file_that_is_opened_again_gets_only_the_migrations_it_lacks(self):
        self.open(['CREATE TABLE log (n INTEGER); INSERT INTO log VALUES (1);']).close()
        db = self.open(['CREATE TABLE log (n INTEGER); INSERT INTO log VALUES (1);', 'INSERT INTO log VALUES (2);'])
        self.assertEqual([r[0] for r in db.all('SELECT n FROM log ORDER BY n')], [1, 2])
        self.assertEqual(db.value('PRAGMA user_version'), 2)

    def test_a_migration_that_fails_leaves_nothing_of_itself_and_the_file_where_it_was(self):
        self.open([A]).close()
        with self.assertRaises(sqlite3.OperationalError):
            self.open([A, 'CREATE TABLE b (y INTEGER); INSERT INTO nosuch VALUES (1);'])
        self.assertFalse(os.path.exists(self.path + '.corrupt'))  # a bug in a script is not a damaged file
        db = self.open([A])
        self.assertEqual(self.tables(db), ['a'])
        self.assertEqual(db.value('PRAGMA user_version'), 1)

    def test_a_file_of_a_later_version_is_refused_and_left_alone(self):
        self.open([A, B]).close()
        with self.assertRaises(rt.DbTooNew):
            self.open([A])
        self.assertFalse(os.path.exists(self.path + '.corrupt'))
        self.assertEqual(self.tables(self.open([A, B])), ['a', 'b'])

    def test_a_connection_that_failed_to_open_is_closed(self):
        self.open([A, B]).close()
        garbage = os.path.join(self.dir, 'garbage.db')
        with open(garbage, 'wb') as f:
            f.write(b'not a database ' * 100)
        real = sqlite3.connect
        made = []

        def connect(*args, **kwargs):
            made.append(real(*args, **kwargs))
            return made[-1]
        with mock.patch.object(sqlite3, 'connect', side_effect=connect):
            with self.assertRaises(rt.DbTooNew):
                rt.Db(self.path, [A])
            with self.assertRaises(sqlite3.OperationalError):
                rt.Db(os.path.join(self.dir, 'other.db'), ['CREATE TABLE b (y INTEGER); INSERT INTO nosuch VALUES (1);'])
            with self.assertRaises(sqlite3.DatabaseError):
                rt.Db(garbage, [A])
        self.assertEqual(len(made), 3)
        for cx in made:
            with self.assertRaises(sqlite3.ProgrammingError):
                cx.execute('SELECT 1')

    def test_a_memory_database_is_migrated_too(self):
        db = self.open([A, B], path=':memory:')
        self.assertEqual(self.tables(db), ['a', 'b'])


class TestRunningStatements(DbCase):
    def test_run_says_how_many_rows_it_changed(self):
        db = self.open([A])
        self.assertEqual(db.run('INSERT INTO a VALUES (?)', (1,)), 1)
        db.run('INSERT INTO a VALUES (?)', (2,))
        self.assertEqual(db.run('UPDATE a SET x = x + 10'), 2)
        self.assertEqual(db.run('DELETE FROM a WHERE x = ?', (11,)), 1)

    def test_rows_come_by_name_and_by_position(self):
        db = self.open([A])
        db.run('INSERT INTO a VALUES (5)')
        row = db.one('SELECT x, x * 2 AS twice FROM a')
        self.assertEqual((row['x'], row[0], row['twice']), (5, 5, 10))
        self.assertEqual([tuple(r) for r in db.all('SELECT x FROM a')], [(5,)])

    def test_one_and_value_have_an_answer_for_no_row(self):
        db = self.open([A])
        self.assertIsNone(db.one('SELECT x FROM a'))
        self.assertIsNone(db.value('SELECT x FROM a'))
        self.assertEqual(db.value('SELECT x FROM a', default=-1), -1)
        self.assertEqual(db.all('SELECT x FROM a'), [])

    def test_many_runs_every_row_or_none(self):
        db = self.open(['CREATE TABLE u (k INTEGER PRIMARY KEY);'])
        db.many('INSERT INTO u VALUES (?)', [(1,), (2,)])
        with self.assertRaises(sqlite3.IntegrityError):
            db.many('INSERT INTO u VALUES (?)', [(3,), (4,), (2,), (5,)])
        self.assertEqual([r[0] for r in db.all('SELECT k FROM u ORDER BY k')], [1, 2])

    def test_foreign_keys_are_enforced(self):
        db = self.open(['CREATE TABLE p (id INTEGER PRIMARY KEY); CREATE TABLE c (p INTEGER REFERENCES p(id));'])
        with self.assertRaises(sqlite3.IntegrityError):
            db.run('INSERT INTO c VALUES (1)')

    def test_a_file_is_in_wal_mode(self):
        self.assertEqual(self.open().value('PRAGMA journal_mode'), 'wal')

    def test_a_statement_outside_a_transaction_is_kept_at_once(self):
        db = self.open([A])
        other = self.open([A], path=self.path)
        db.run('INSERT INTO a VALUES (1)')
        self.assertEqual(other.value('SELECT count(*) FROM a'), 1)


class TestTransactions(DbCase):
    def test_a_transaction_is_kept_when_the_block_ends_and_not_before(self):
        db = self.open([A])
        other = self.open([A], path=self.path)
        with db.transaction():
            db.run('INSERT INTO a VALUES (1)')
            self.assertEqual(other.value('SELECT count(*) FROM a'), 0)
        self.assertEqual(other.value('SELECT count(*) FROM a'), 1)

    def test_an_exception_undoes_the_block_and_is_raised(self):
        db = self.open([A])
        with self.assertRaises(ValueError):
            with db.transaction():
                db.run('INSERT INTO a VALUES (1)')
                raise ValueError
        self.assertEqual(db.value('SELECT count(*) FROM a'), 0)
        with db.transaction():  # and the next one can begin
            db.run('INSERT INTO a VALUES (2)')
        self.assertEqual(db.value('SELECT x FROM a'), 2)

    def test_one_inside_another_is_part_of_it(self):
        db = self.open([A])
        with db.transaction():
            db.run('INSERT INTO a VALUES (1)')
            with db.transaction():
                db.run('INSERT INTO a VALUES (2)')
            self.assertEqual(db.value('SELECT count(*) FROM a'), 2)
        self.assertEqual(db.value('SELECT count(*) FROM a'), 2)

    def test_an_inner_one_that_fails_takes_back_only_its_own_work(self):
        db = self.open([A])
        with db.transaction():
            db.run('INSERT INTO a VALUES (1)')
            with self.assertRaises(ValueError):
                with db.transaction():
                    db.run('INSERT INTO a VALUES (2)')
                    raise ValueError
            db.run('INSERT INTO a VALUES (3)')
        self.assertEqual([r[0] for r in db.all('SELECT x FROM a ORDER BY x')], [1, 3])

    def test_an_exception_through_both_takes_everything_back(self):
        db = self.open([A])
        with self.assertRaises(ValueError):
            with db.transaction():
                db.run('INSERT INTO a VALUES (1)')
                with db.transaction():
                    db.run('INSERT INTO a VALUES (2)')
                    raise ValueError
        self.assertEqual(db.value('SELECT count(*) FROM a'), 0)

    def test_a_commit_that_fails_is_rolled_back_and_the_next_transaction_can_begin(self):
        db = self.open(['CREATE TABLE p (id INTEGER PRIMARY KEY);'
                        'CREATE TABLE c (p INTEGER REFERENCES p(id) DEFERRABLE INITIALLY DEFERRED);'])
        with self.assertRaises(sqlite3.IntegrityError):
            with db.transaction():
                db.run('INSERT INTO c VALUES (1)')  # nothing says no until the commit
        self.assertEqual(db.value('SELECT count(*) FROM c'), 0)
        with db.transaction():
            db.run('INSERT INTO p VALUES (1)')
        self.assertEqual(db.value('SELECT count(*) FROM p'), 1)

    def test_a_transaction_waits_for_the_write_lock_before_its_block_begins(self):
        """BEGIN IMMEDIATE: with a deferred BEGIN the block would run (its reads work) and fail at its first write."""
        db = self.open([A])
        other = rt.Db(self.path, [A], timeout=0.1)
        self.addCleanup(other.close)
        ran = []
        start = time.monotonic()
        with db.transaction():
            with self.assertRaises(sqlite3.OperationalError):
                with other.transaction():
                    ran.append('block')
        self.assertEqual(ran, [])
        self.assertLess(time.monotonic() - start, 5)  # it gave up after the timeout it was given, not the default
        with other.transaction():  # and once the first is done it gets in
            other.run('INSERT INTO a VALUES (1)')
        self.assertEqual(db.value('SELECT count(*) FROM a'), 1)

    def test_what_a_reader_sees_while_another_writes_is_the_last_kept_state(self):
        db = self.open([A])
        db.run('INSERT INTO a VALUES (1)')
        other = self.open([A], path=self.path)
        with db.transaction():
            db.run('UPDATE a SET x = 2')
            self.assertEqual(other.value('SELECT x FROM a'), 1)
        self.assertEqual(other.value('SELECT x FROM a'), 2)


class TestKeepingValues(DbCase):
    def test_a_value_comes_back_as_it_was_put(self):
        db = self.open()
        for value in ({'a': [1, 2.5, None, 'é']}, [1, 'two'], 7, 0, 'text', True, None):
            db.put('key', value)
            self.assertEqual(db.get('key'), value, value)

    def test_a_key_that_was_never_put_gives_the_default(self):
        db = self.open()
        self.assertIsNone(db.get('nothing'))
        self.assertEqual(db.get('nothing', 5), 5)

    def test_putting_again_replaces_and_one_key_does_not_touch_another(self):
        db = self.open()
        db.put('a', 1)
        db.put('b', 2)
        db.put('a', 3)
        self.assertEqual((db.get('a'), db.get('b')), (3, 2))
        self.assertEqual(db.value('SELECT count(*) FROM meta'), 2)

    def test_forgetting_a_key_removes_it_and_only_it(self):
        db = self.open()
        db.put('a', 1)
        db.put('b', 2)
        db.forget('a')
        db.forget('never-there')
        self.assertEqual((db.get('a', 'gone'), db.get('b')), ('gone', 2))

    def test_values_are_there_after_the_file_is_opened_again(self):
        self.open().put('omdb', {'day': '2026-12-01', 'count': 40})
        self.assertEqual(self.open().get('omdb'), {'day': '2026-12-01', 'count': 40})


class TestFromSeveralThreads(DbCase):
    def count_up(self, db, times):
        for _ in range(times):
            with db.transaction():
                db.put('n', db.get('n', 0) + 1)  # read, then write: only a transaction keeps every one

    def run_threads(self, targets):
        errors = []

        def guarded(target):
            try:
                target()
            except BaseException as error:  # reported by the test thread
                errors.append(error)
        threads = [threading.Thread(target=guarded, args=(t,)) for t in targets]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        self.assertFalse([t for t in threads if t.is_alive()])

    def test_threads_on_one_connection_lose_no_update(self):
        db = self.open()
        self.run_threads([lambda: self.count_up(db, 60)] * 8)
        self.assertEqual(db.get('n'), 480)

    def test_threads_on_two_connections_to_one_file_lose_no_update(self):
        first, second = self.open(), self.open()
        self.run_threads([lambda: self.count_up(first, 40)] * 4 + [lambda: self.count_up(second, 40)] * 4)
        self.assertEqual(first.get('n'), 320)

    def test_readers_never_fail_while_another_thread_writes(self):
        db = self.open([A])
        seen = []

        def write():
            for i in range(300):
                db.run('INSERT INTO a VALUES (?)', (i,))

        def read():
            last = 0
            for _ in range(300):
                count = db.value('SELECT count(*) FROM a')
                assert count >= last
                last = count
            seen.append(last)
        self.run_threads([write, read, read, read])
        self.assertEqual(len(seen), 3)
        self.assertEqual(db.value('SELECT count(*) FROM a'), 300)

    def test_a_transaction_of_one_thread_holds_back_the_others_until_it_is_done(self):
        db = self.open([A])
        inside, go = threading.Event(), threading.Event()
        order = []

        def long_one():
            with db.transaction():
                db.run('INSERT INTO a VALUES (1)')
                inside.set()
                go.wait(10)
                order.append('first done')

        def other():
            inside.wait(10)
            db.run('INSERT INTO a VALUES (2)')
            order.append('second done')
        threads = [threading.Thread(target=long_one), threading.Thread(target=other)]
        for t in threads:
            t.start()
        inside.wait(10)
        threading.Event().wait(0.2)  # time for the second thread to try
        self.assertEqual(order, [])
        go.set()
        for t in threads:
            t.join(10)
        self.assertEqual(order, ['first done', 'second done'])


class TestOpeningADamagedFile(DbCase):
    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def fill(self):
        """A good file with some pages, closed; returns its bytes."""
        db = rt.Db(self.path, ['CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);'])
        db.many('INSERT INTO t (v) VALUES (?)', [('x' * 200,)] * 2000)
        db.close()
        return self.read(self.path)

    def test_a_file_that_is_not_a_database_is_set_aside_and_a_new_one_made(self):
        garbage = b'this is not a database. ' * 200
        with open(self.path, 'wb') as f:
            f.write(garbage)
        with mock.patch.object(rt, '_log') as log:
            db = self.open()
        self.assertEqual(self.read(self.path + '.corrupt'), garbage)
        db.put('k', 1)
        self.assertEqual(db.get('k'), 1)
        self.assertEqual(db.value('PRAGMA user_version'), len(rt.MIGRATIONS))
        (message,), _ = log.call_args
        self.assertIn('media.db', message)
        self.assertIn('media.db.corrupt', message)

    def test_a_damaged_page_in_a_good_file_is_set_aside_with_the_file_kept_whole(self):
        good = self.fill()
        with open(self.path, 'r+b') as f:
            f.seek(4096 * 5)
            f.write(b'\xff' * 4096)
        damaged = self.read(self.path)
        self.assertNotEqual(damaged, good)
        db = rt.open_db(self.path, ['CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);'])
        self.addCleanup(db.close)
        self.assertEqual(self.read(self.path + '.corrupt'), damaged)
        self.assertEqual(db.value('SELECT count(*) FROM t'), 0)

    def test_a_later_damaged_file_replaces_the_earlier_copy(self):
        for garbage in (b'first' * 500, b'second' * 500):
            with open(self.path, 'wb') as f:
                f.write(garbage)
            self.open().close()
            os.remove(self.path)
        self.assertEqual(self.read(self.path + '.corrupt'), b'second' * 500)

    def test_the_wal_and_shm_files_of_a_file_set_aside_do_not_stay_for_the_new_one(self):
        for suffix in ('', '-wal', '-shm'):
            with open(self.path + suffix, 'wb') as f:
                f.write(b'old' * 100)
        with mock.patch.object(rt, '_log'):
            rt._set_db_aside(self.path, 'testing')
        self.assertEqual(sorted(os.listdir(self.dir)), ['media.db.corrupt'])

    def test_an_empty_file_is_a_new_database_not_a_damaged_one(self):
        open(self.path, 'wb').close()
        db = self.open()
        db.put('k', 1)
        self.assertFalse(os.path.exists(self.path + '.corrupt'))

    def test_a_good_file_is_not_touched_and_keeps_its_data(self):
        self.fill()
        db = rt.open_db(self.path, ['CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);'])
        self.addCleanup(db.close)
        self.assertEqual(db.value('SELECT count(*) FROM t'), 2000)
        self.assertFalse(os.path.exists(self.path + '.corrupt'))

    def test_a_database_that_is_locked_is_not_taken_for_a_damaged_one(self):
        self.fill()
        before = hashlib.sha256(self.read(self.path)).hexdigest()
        with mock.patch.object(sqlite3, 'connect', side_effect=sqlite3.OperationalError('database is locked')):
            with self.assertRaises(sqlite3.OperationalError):
                rt.open_db(self.path)
        self.assertEqual(hashlib.sha256(self.read(self.path)).hexdigest(), before)
        self.assertFalse(os.path.exists(self.path + '.corrupt'))

    def test_a_file_that_cannot_be_opened_is_an_error_and_makes_no_copy(self):
        path = os.path.join(self.dir, 'no', 'such', 'folder', 'media.db')
        with self.assertRaises(sqlite3.OperationalError):
            rt.open_db(path)
        self.assertEqual(os.listdir(self.dir), [])
