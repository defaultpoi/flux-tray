"""hotkey.py: the global Right Shift + /, with a real X server, real key presses (xdotool under Xvfb) and a real window that
is being typed in."""
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from facade import rt

REAL = unittest.skipUnless(not isinstance(rt.Gtk, mock.Mock) and shutil.which('xdotool') and os.environ.get('DISPLAY'),
                           'needs real GTK, xdotool and a display')


def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while rt.Gtk.events_pending():
            rt.Gtk.main_iteration_do(False)
        time.sleep(0.005)


def xdotool(*args):
    subprocess.run(['xdotool', *args], check=True, timeout=10)


@REAL
class TestRightShiftSlash(unittest.TestCase):
    def setUp(self):
        self.window = rt.Gtk.Window(title='flux-typed-in')
        self.entry = rt.Gtk.Entry()
        self.window.add(self.entry)
        self.window.show_all()
        self.addCleanup(pump, 0.05)
        self.addCleanup(self.window.destroy)
        pump()
        xdotool('search', '--name', '^flux-typed-in$', 'windowfocus', '--sync')
        pump()
        self.pressed = []
        self.addCleanup(xdotool, 'keyup', 'slash', 'keyup', 'Shift_L', 'keyup', 'Shift_R')
        self.hotkey = self.made(lambda: self.pressed.append(True))
        self.assertTrue(self.hotkey.start())

    def made(self, pressed):
        hotkey = rt.RightShiftSlash(pressed)
        self.addCleanup(hotkey.close)
        return hotkey

    def chord(self, shift, *, held=0.0):
        xdotool('keydown', shift, 'keydown', 'slash')
        pump(held or 0.05)
        xdotool('keyup', 'slash', 'keyup', shift)
        pump()

    def typed(self):
        pump()
        return self.entry.get_text()

    def test_with_the_right_shift_it_is_ours_and_nothing_is_typed(self):
        self.chord('Shift_R')
        self.chord('Shift_R')
        self.assertEqual((len(self.pressed), self.typed()), (2, ''))

    def test_with_the_left_shift_it_is_typed_as_ever(self):
        self.chord('Shift_L')
        self.chord('Shift_L')
        self.assertEqual((self.pressed, self.typed()), ([], '??'))

    def test_a_plain_slash_and_the_right_shift_with_another_key_are_left_alone(self):
        xdotool('key', 'slash')
        xdotool('keydown', 'Shift_R', 'key', 'a', 'keyup', 'Shift_R')
        self.assertEqual((self.pressed, self.typed()), ([], '/A'))

    def test_with_caps_lock_and_num_lock_on(self):
        for lock in ('Caps_Lock', 'Num_Lock'):
            with self.subTest(lock=lock):
                self.pressed.clear()
                self.entry.set_text('')
                xdotool('key', lock)
                try:
                    self.chord('Shift_R')
                    self.chord('Shift_L')
                finally:
                    xdotool('key', lock)
                self.assertEqual((len(self.pressed), self.typed()), (1, '?'))

    def test_it_is_called_when_the_key_is_let_go_and_once_however_long_it_was_held(self):
        xdotool('keydown', 'Shift_R', 'keydown', 'slash')
        pump(1.2)  # past the delay after which a held key repeats
        self.assertEqual(self.pressed, [])
        xdotool('keyup', 'slash', 'keyup', 'Shift_R')
        self.assertEqual((self.typed(), len(self.pressed)), ('', 1))

    def test_let_go_before_the_program_has_looked_it_is_still_the_right_shift(self):
        xdotool('keydown', 'Shift_R', 'key', 'slash', 'keyup', 'Shift_R')  # all of it at once
        self.assertEqual((self.typed(), len(self.pressed)), ('', 1))

    def test_a_second_one_is_refused_and_says_so(self):
        with mock.patch.object(rt, '_log') as log:
            self.assertFalse(self.made(lambda: None).start())
        self.assertIn('another program holds Shift+/', log.call_args[0][0])
        self.chord('Shift_R')  # the first one still has it
        self.assertEqual(len(self.pressed), 1)

    def test_closing_gives_the_key_back(self):
        self.hotkey.close()
        self.chord('Shift_R')
        self.assertEqual((self.pressed, self.typed()), ([], '?'))

    def test_a_failing_call_does_not_leave_the_keyboard_frozen(self):
        self.hotkey.close()
        broken = self.made(mock.Mock(side_effect=RuntimeError('boom')))
        with mock.patch.object(rt, '_log') as log:
            self.assertTrue(broken.start())
            self.chord('Shift_R')
        self.assertIn('boom', log.call_args[0][0])
        xdotool('type', 'ok')
        self.assertEqual(self.typed(), 'ok')
        self.chord('Shift_R')  # the key went back with the grab
        self.assertEqual(self.typed(), 'ok?')


@REAL
class TestDownKey(unittest.TestCase):
    """↓ alone, for a popup that opened by itself: the window typed in gets every other key."""

    def setUp(self):
        self.window = rt.Gtk.Window(title='flux-typed-in')
        self.got = []
        self.window.connect('key-press-event', lambda _w, event: self.got.append(rt.Gdk.keyval_name(event.keyval)))
        self.window.show_all()
        self.addCleanup(pump, 0.05)
        self.addCleanup(self.window.destroy)
        pump()
        xdotool('search', '--name', '^flux-typed-in$', 'windowfocus', '--sync')
        pump()
        self.addCleanup(xdotool, 'keyup', 'Down', 'keyup', 'Shift_L')
        self.key = self.made()
        self.assertTrue(self.key.take())

    def made(self):
        key = rt.DownKey()
        self.addCleanup(key.close)
        return key

    def received(self, *keys):
        self.got.clear()
        xdotool('key', *keys)
        pump()
        return self.got

    def test_down_is_ours_and_every_other_key_goes_on(self):
        self.assertEqual(self.received('a', 'Up', 'Down', 'Return'), ['a', 'Up', 'Return'])
        self.assertTrue(self.key.let_go())
        self.assertIn('Down', self.received('shift+Down'))

    def test_it_counts_when_it_is_let_go(self):
        xdotool('keydown', 'Down')
        pump(1.2)  # past the delay after which a held key repeats
        self.assertFalse(self.key.let_go())
        xdotool('keyup', 'Down')
        pump()
        self.assertTrue(self.key.let_go())
        self.assertNotIn('Down', self.got)

    def test_with_caps_lock_and_num_lock_on(self):
        for lock in ('Caps_Lock', 'Num_Lock'):
            with self.subTest(lock=lock):
                xdotool('key', lock)
                try:
                    self.assertNotIn('Down', self.received('Down'))
                    self.assertTrue(self.key.let_go())
                finally:
                    xdotool('key', lock)

    def test_closing_gives_it_back(self):
        self.key.close()
        self.assertEqual(self.received('Down'), ['Down'])

    def test_a_second_one_is_refused_and_says_so(self):
        with mock.patch.object(rt, '_log') as log:
            self.assertFalse(self.made().take())
        self.assertIn('another program holds it', log.call_args[0][0])


if __name__ == '__main__':
    unittest.main()
