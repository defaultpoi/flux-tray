"""ui/keys.py: the popup driven from the keyboard. The tests are in keys_child.py and run in a process of their own with an
empty HOME: they build the real app, and where it keeps its files is fixed when it is imported."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from facade import rt

HERE = pathlib.Path(__file__).resolve().parent


@unittest.skipUnless(not isinstance(rt.Gtk, mock.Mock) and shutil.which('xdotool') and os.environ.get('DISPLAY'),
                     'needs real GTK, xdotool and a display')
class TestTheKeysInTheApp(unittest.TestCase):
    def test_in_a_home_of_its_own(self):
        with tempfile.TemporaryDirectory() as home:
            done = subprocess.run([sys.executable, '-W', 'ignore', '-m', 'unittest', '-v', 'keys_child'], cwd=HERE,
                                  env={**os.environ, 'HOME': home, 'XDG_DATA_HOME': f'{home}/.local/share'},
                                  capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        self.assertNotIn('skipped', done.stderr)


if __name__ == '__main__':
    unittest.main()
