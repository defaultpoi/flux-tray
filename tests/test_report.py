import io
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

from helpers import TmpConfigCase  # before the package: helpers puts it on the path
from flux_tray import report

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'flux-tray')


class TestTheReport(TmpConfigCase):
    def path(self, name, text=None):
        import tempfile
        if not hasattr(self, 'dir'):
            self.dir = tempfile.mkdtemp()
            self.addCleanup(__import__('shutil').rmtree, self.dir, ignore_errors=True)
        full = os.path.join(self.dir, name)
        if text is not None:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'w', encoding='utf-8') as out:
                out.write(text)
        return full

    def test_the_log_is_cut_to_its_last_lines_and_addresses_to_their_site(self):
        lines = [f'line {i}' for i in range(60)] + ['feed https://user:pw@example.com/a/private-token?x=1 failed']
        said = report.log_lines(self.path('log', '\n'.join(lines)))
        self.assertEqual(said[0], 'log (last 50 lines):')
        self.assertEqual(said[1], 'line 11')
        self.assertEqual(said[-1], 'feed https://example.com/… failed')
        self.assertEqual(report.log_lines(self.path('absent')), ['log: none'])

    def test_the_database_is_counted_and_not_changed(self):
        path = self.path('media db#1.db', None)
        database = sqlite3.connect(path)
        database.executescript('CREATE TABLE a (n); INSERT INTO a VALUES (1), (2); CREATE TABLE b (n);')
        database.close()
        before = os.stat(path).st_mtime_ns
        self.assertEqual(report.database_lines(path), ['media.db (rows):', '  a: 2', '  b: 0'])
        self.assertEqual(os.stat(path).st_mtime_ns, before)
        missing = self.path('missing.db')
        self.assertEqual(report.database_lines(missing), ['media.db: not there'])
        self.assertFalse(os.path.exists(missing))

    def test_the_memory_is_that_of_a_running_tray_only(self):
        for pid, words in (('7', ['/usr/bin/python3', '/home/x/.local/bin/flux-tray']), ('8', ['python3', '-m', 'flux_tray']),
                           ('9', ['python3', '/x/flux-tray', '--report']), ('10', ['vim', 'flux-tray'])):
            self.path(f'proc/{pid}/cmdline', '\0'.join(words) + '\0')
            self.path(f'proc/{pid}/status', 'Name:\tpython3\nVmRSS:\t  102400 kB\n')
        self.assertEqual(report.memory_lines(self.path('proc')), ['memory: 100 MB (process 7)', 'memory: 100 MB (process 8)'])

    def test_no_option_starts_the_app(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(report.handled([]))
        self.assertEqual(out.getvalue(), '')


class TestTheCommandLine(unittest.TestCase):
    """The real script, with no display: it prints and ends."""

    def test_version_and_report_end_without_a_screen(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if k not in ('DISPLAY', 'WAYLAND_DISPLAY')} | {'HOME': home}
            for option, expected in (('--version', 'flux-tray '), ('--report', 'media.db: not there')):
                run = subprocess.run([sys.executable, SCRIPT, option], env=env, capture_output=True, encoding='utf-8', timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(expected, run.stdout)
            self.assertEqual(os.listdir(home), [])


if __name__ == '__main__':
    unittest.main()
