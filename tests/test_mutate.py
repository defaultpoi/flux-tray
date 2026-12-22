"""tools/mutate.py breaks a file on purpose and puts it back: what it must not leave behind."""
import glob
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

MUTATE = pathlib.Path(__file__).resolve().parent.parent / 'tools' / 'mutate.py'


def load_mutate():
    spec = importlib.util.spec_from_file_location('mutate_tool', MUTATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestMutateLeavesNoBytecode(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        os.makedirs(os.path.join(self.dir, 'tests'))
        self.source = os.path.join(self.dir, 'tests', 'probe.py')
        with open(self.source, 'w') as f:
            f.write("VALUE = 'abc'\n")
        with open(os.path.join(self.dir, 'tests', 'test_probe.py'), 'w') as f:
            f.write("import unittest\nimport probe\n\n\nclass TestProbe(unittest.TestCase):\n"
                    "    def test_value(self):\n        self.assertEqual(probe.VALUE, 'abc')\n")

    def unittest_probe(self):
        return subprocess.run([sys.executable, '-W', 'ignore', '-m', 'unittest', 'test_probe'], cwd=os.path.join(self.dir, 'tests'),
                              capture_output=True, text=True)

    def test_the_bytecode_of_the_file_goes_whichever_python_made_it_and_that_of_other_files_stays(self):
        cache = os.path.join(self.dir, 'tests', '__pycache__')
        os.makedirs(cache)
        for name in ('probe.cpython-312.pyc', 'probe.cpython-314.pyc', 'probe_two.cpython-314.pyc', 'other.cpython-314.pyc'):
            open(os.path.join(cache, name), 'wb').close()
        load_mutate().drop_bytecode(self.source)
        self.assertEqual(sorted(os.listdir(cache)), ['other.cpython-314.pyc', 'probe_two.cpython-314.pyc'])

    def test_a_break_of_the_same_length_that_is_put_back_in_the_same_second_leaves_nothing_that_runs_the_break(self):
        env = {**os.environ, 'FLUX_PYTHON': sys.executable}
        env.pop('PYTHONDONTWRITEBYTECODE', None)  # the old script was run with Python free to cache
        result = subprocess.run([sys.executable, str(MUTATE), self.source, '--old', "'abc'", '--new', "'abd'", '--test', 'test_probe'],
                                cwd=self.dir, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)  # the test noticed the break
        # What the old script left: bytecode of the broken file, valid for the restored one when put back in the same second.
        # Make that second the same, as the clock may not have.
        for cached in glob.glob(os.path.join(self.dir, 'tests', '__pycache__', 'probe.*.pyc')):
            with open(cached, 'rb') as f:
                seconds = int.from_bytes(f.read(12)[8:12], 'little')
            os.utime(self.source, (seconds, seconds))
        self.assertEqual(self.unittest_probe().returncode, 0, 'the next run took the broken file for the original')

    def test_a_test_that_does_not_exist_or_fails_already_proves_nothing(self):
        env = {**os.environ, 'FLUX_PYTHON': sys.executable}
        for name, new in (('test_probe.TestNotThere', "'abd'"), ('test_missing', "'abd'")):
            result = subprocess.run([sys.executable, str(MUTATE), self.source, '--old', "'abc'", '--new', new, '--test', name],
                                    cwd=self.dir, capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertNotIn('CAUGHT', result.stdout)
        with open(self.source) as f:
            self.assertEqual(f.read(), "VALUE = 'abc'\n")

    def test_a_break_that_is_not_python_is_refused_and_never_written(self):
        env = {**os.environ, 'FLUX_PYTHON': sys.executable}
        before = os.stat(self.source).st_mtime_ns
        result = subprocess.run([sys.executable, str(MUTATE), self.source, '--old', "'abc'", '--new', "'abc", '--test', 'test_probe'],
                                cwd=self.dir, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('not valid Python', result.stdout)
        self.assertEqual(os.stat(self.source).st_mtime_ns, before)
