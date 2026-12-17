import pathlib
import subprocess
import sys
import tomllib
import unittest
import warnings

from facade import app_deprecations_are_errors

ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestPythonVersion(unittest.TestCase):
    """Flux Tray runs on Python 3.14 and newer, and says so."""

    def import_as(self, version):
        code = ('import sys; sys.version_info = %r; sys.path.insert(0, %r); import flux_tray' % (version, str(ROOT)))
        return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)

    def test_an_older_python_stops_with_a_message_and_nothing_else_is_imported(self):
        for version in ((3, 13, 5, 'final', 0), (3, 12, 9, 'final', 0)):
            done = self.import_as(version)
            self.assertEqual(done.returncode, 1, version)
            self.assertIn('needs Python 3.14 or newer', done.stderr)
            self.assertNotIn('Traceback', done.stderr)

    def test_python_3_14_is_accepted(self):
        self.assertEqual(self.import_as((3, 14, 0, 'final', 0)).returncode, 0)

    def test_the_tests_themselves_run_on_it(self):
        self.assertGreaterEqual(sys.version_info[:2], (3, 14))

    def test_the_project_metadata_says_the_same(self):
        project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
        self.assertEqual((project['name'], project['requires-python']), ('flux-tray', '>=3.14'))


class TestDeprecationsOfTheApp(unittest.TestCase):
    """What a newer Python is about to remove shows up in the suite when flux_tray's own code uses it."""

    def warn_in(self, module):
        """Raises a DeprecationWarning as if code in `module` had called something deprecated."""
        exec(compile('import warnings\nwarnings.warn("old", DeprecationWarning)', module, 'exec'), {'__name__': module})

    def test_one_raised_in_any_module_of_the_app_is_an_error(self):
        with warnings.catch_warnings():
            app_deprecations_are_errors()
            for module in ('flux_tray', 'flux_tray.live', 'flux_tray.ui.feeds'):
                with self.assertRaises(DeprecationWarning, msg=module):
                    self.warn_in(module)

    def test_one_raised_in_a_library_or_a_test_or_a_module_named_alike_is_not(self):
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter('always')
            app_deprecations_are_errors()
            for module in ('gi._ossighelper', 'test_live', 'flux_trayish'):
                self.warn_in(module)
        self.assertEqual(len(seen), 3)

    def test_the_suite_runs_with_the_filter_on(self):
        if not sys.warnoptions:
            self.skipTest('run it with -W default, as tools/check.sh does: without a -W option unittest sets its own filter, which comes first')
        with self.assertRaises(DeprecationWarning):
            self.warn_in('flux_tray.live')


if __name__ == '__main__':
    unittest.main()
