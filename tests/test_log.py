"""The log file: what goes wrong is written to it, always; what is only a note is not (log.py)."""

import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from facade import ROOT, rt


class LogCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = os.path.join(self.dir, 'config', 'flux-tray.log')  # the folder is not there yet
        patcher = mock.patch.object(rt, 'LOG_FILE', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        rt._log_seen.clear()
        self.addCleanup(rt._log_seen.clear)

    def lines(self, path=None):
        path = path or self.path
        if not os.path.exists(path):
            return []
        with open(path, encoding='utf-8') as f:
            return f.read().splitlines()

    def say(self, function, message, debug=False):
        """`function(message)` with FLUX_TRAY_DEBUG set or not; what it printed on stderr."""
        with mock.patch.dict(os.environ):
            os.environ.pop('FLUX_TRAY_DEBUG', None)
            if debug:
                os.environ['FLUX_TRAY_DEBUG'] = '1'
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                function(message)
        return err.getvalue()


class TestWhatIsWritten(LogCase):
    def test_a_problem_is_a_line_with_the_time_in_a_file_that_is_made_when_it_is_not_there(self):
        self.say(rt._log, 'library: OMDb: Error getting data.')
        line, = self.lines()
        self.assertRegex(line, r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d library: OMDb: Error getting data\.$')

    def test_a_note_is_not_written_to_the_file_and_a_problem_is_without_the_debug_variable(self):
        self.assertEqual(self.say(rt._note, 'browser window: opened'), '')
        self.assertEqual(self.say(rt._log, 'something failed'), '')  # the terminal is silent as before
        self.assertEqual([re.sub(r'^\S+ \S+ ', '', line) for line in self.lines()], ['something failed'])

    def test_with_the_debug_variable_both_are_on_the_terminal_as_before_and_only_the_problem_is_in_the_file(self):
        self.assertEqual(self.say(rt._note, 'browser window: opened', debug=True), 'flux-tray: browser window: opened\n')
        self.assertEqual(self.say(rt._log, 'something failed', debug=True), 'flux-tray: something failed\n')
        self.assertEqual(len(self.lines()), 1)

    def test_the_lines_of_a_traceback_stay_together_under_one_time(self):
        self.say(rt._log, 'uncaught Traceback:\n  File "x", line 1\nValueError: boom')
        first, *rest = self.lines()
        self.assertTrue(first.endswith('uncaught Traceback:'))
        self.assertEqual(rest, ['      File "x", line 1', '    ValueError: boom'])

    def test_a_log_that_cannot_be_written_raises_nothing(self):
        blocker = os.path.join(self.dir, 'blocker')
        open(blocker, 'w').close()
        with mock.patch.object(rt, 'LOG_FILE', os.path.join(blocker, 'x', 'flux-tray.log')):  # a folder under a file
            self.say(rt._log, 'something failed')
        self.assertEqual(self.lines(), [])


class TestTheLogOfTheSuite(unittest.TestCase):
    def test_the_suite_writes_to_a_folder_of_its_own_and_never_to_the_log_of_the_person_who_runs_it(self):
        self.assertNotEqual(rt.LOG_FILE, os.path.expanduser('~/.config/flux-tray/flux-tray.log'))
        self.assertTrue(os.path.realpath(rt.LOG_FILE).startswith(os.path.realpath(tempfile.gettempdir())))


class TestWhatIsNotWrittenAgain(LogCase):
    def test_the_same_message_is_not_written_again_within_the_hour_and_is_after_it(self):
        for now, written in ((1000.0, 1), (1000.0 + 3599, 1), (1000.0 + 3601, 2)):
            with mock.patch.object(time, 'time', return_value=now):
                self.say(rt._log, 'library: OMDb: Error getting data.')
            self.assertEqual(len(self.lines()), written, now)

    def test_another_message_is_written_at_once(self):
        with mock.patch.object(time, 'time', return_value=1000.0):
            self.say(rt._log, 'one')
            self.say(rt._log, 'two')
        self.assertEqual(len(self.lines()), 2)

    def test_the_file_is_cut_where_it_is_big_and_the_old_one_is_kept(self):
        with mock.patch.object(rt, 'LOG_MAX_BYTES', 200):
            for n in range(12):
                self.say(rt._log, f'message number {n:02d} ' + 'x' * 20)
        old, new = self.lines(self.path + '.1'), self.lines()
        self.assertTrue(old and new)
        self.assertTrue(new[-1].endswith('message number 11 ' + 'x' * 20))
        self.assertTrue(old[0].endswith('message number 00 ' + 'x' * 20) or len(old) < 12)
        self.assertFalse(os.path.exists(self.path + '.2'))
        self.assertLess(os.path.getsize(self.path), 400)


class TestWhatIsNeverKept(LogCase):
    def test_the_query_of_an_address_a_bearer_token_and_a_key_are_hidden(self):
        for message, hidden in (
                ('OMDb: HTTPError for url: https://www.omdbapi.com/?apikey=SECRET123&i=tt1', 'SECRET123'),
                ("urlopen error ('https://api.example/3/x?api_key=SECRET123')", 'SECRET123'),
                ('request sent with Authorization: Bearer SECRET123', 'SECRET123'),
                ('config: apikey=SECRET123 is not valid', 'SECRET123'),
                ('token=SECRET123 refused', 'SECRET123')):
            with self.subTest(message=message):
                self.say(rt._log, message)
                self.assertNotIn(hidden, open(self.path).read())
        self.assertIn('https://www.omdbapi.com/?…', open(self.path).read())
        self.assertIn('Bearer …', open(self.path).read())

    def test_a_message_without_a_secret_is_kept_as_it_is(self):
        self.say(rt._log, 'library: Fight Club (tt0137523): OMDb: HTTP 500 for https://x.example/path/a.m3u8')
        self.assertTrue(self.lines()[0].endswith('library: Fight Club (tt0137523): OMDb: HTTP 500 for https://x.example/path/a.m3u8'))


class TestWhatNobodyCaught(LogCase):
    def setUp(self):
        super().setUp()
        self.seen, self.seen_thread = [], []
        self.addCleanup(setattr, sys, 'excepthook', sys.excepthook)
        self.addCleanup(setattr, threading, 'excepthook', threading.excepthook)
        sys.excepthook = lambda *args: self.seen.append(args[0])
        threading.excepthook = lambda args: self.seen_thread.append(args.exc_type)
        rt.install_excepthooks()

    def caught(self, error):
        try:
            raise error
        except BaseException:
            return sys.exc_info()

    def test_an_uncaught_error_is_written_with_its_traceback_and_goes_on_to_where_it_went(self):
        sys.excepthook(*self.caught(ValueError('boom')))
        text = '\n'.join(self.lines())
        self.assertIn('uncaught Traceback', text)
        self.assertIn('ValueError: boom', text)
        self.assertEqual(self.seen, [ValueError])

    def test_a_keyboard_interrupt_is_no_problem(self):
        sys.excepthook(*self.caught(KeyboardInterrupt()))
        self.assertEqual((self.lines(), self.seen), ([], [KeyboardInterrupt]))

    def test_an_error_that_ends_a_thread_is_written_with_the_name_of_the_thread(self):
        def work():
            raise RuntimeError('thread boom')
        thread = threading.Thread(target=work, name='worker-7')
        thread.start()
        thread.join()
        text = '\n'.join(self.lines())
        self.assertIn('uncaught in thread worker-7', text)
        self.assertIn('RuntimeError: thread boom', text)
        self.assertEqual(self.seen_thread, [RuntimeError])


class TestTheLogIsOnFromTheStart(unittest.TestCase):
    def test_the_hooks_for_uncaught_errors_are_set_before_the_app_is_made(self):
        calls = []
        with mock.patch.object(rt, 'install_excepthooks', side_effect=lambda: calls.append('hooks')), \
                mock.patch.object(rt, 'FluxTray', side_effect=lambda: calls.append('app')), \
                mock.patch.object(rt, '_install_quit_signal_handlers'), mock.patch.object(rt.Gtk, 'main'):
            rt.main()
        self.assertEqual(calls, ['hooks', 'app'])


class TestWhichMessagesAreOnlyNotes(unittest.TestCase):
    def test_what_is_routine_is_a_note_and_not_a_problem(self):
        routine = (('flux_tray/browsercatch.py', 'browser window: opened'),
                   ('flux_tray/browsercatch.py', 'browser window: stream address caught'),
                   ('flux_tray/browsercatch.py', 'browser window: closed'),
                   ('flux_tray/playback.py', 'Live stream playing on exit'),
                   ('flux_tray/state.py', 'the files of the old media code were renamed to *.v1'),
                   ('flux_tray/config.py', 'of config.conf was renamed to [movies]; '))
        for path, text in routine:
            with self.subTest(text=text):
                lines = [line for line in (ROOT / path).read_text().splitlines() if text in line]
                self.assertEqual(len(lines), 1)
                self.assertIn('_note(', lines[0])
                self.assertNotIn('_log(', lines[0])


if __name__ == '__main__':
    unittest.main()
