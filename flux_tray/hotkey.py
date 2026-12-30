"""Right Shift + / from any window, for the popup. X11 through libX11 with ctypes; no GTK.

X has one Shift modifier for both Shift keys, so Shift+/ is grabbed with the keyboard frozen, and which Shift is down
decides. With the right one the press is ours. Else it is replayed, and reaches the window it was meant for as if there
were no grab. The thread has its own connection to the display, so a busy popup does not hold up typing."""

import ctypes
import os
import select
import threading

from .log import _log

_KEY_PRESS, _KEY_RELEASE = 2, 3
_SHIFT, _CAPS_LOCK, _NUM_LOCK = 1, 2, 16
_GRAB_SYNC, _GRAB_ASYNC = 0, 1
_ASYNC_KEYBOARD, _REPLAY_KEYBOARD = 3, 5
_XK_SLASH, _XK_SHIFT_RIGHT = 0x2f, 0xffe2


class _XKeyEvent(ctypes.Structure):
    _fields_ = [('type', ctypes.c_int), ('serial', ctypes.c_ulong), ('send_event', ctypes.c_int),
                ('display', ctypes.c_void_p), ('window', ctypes.c_ulong), ('root', ctypes.c_ulong),
                ('subwindow', ctypes.c_ulong), ('time', ctypes.c_ulong), ('x', ctypes.c_int), ('y', ctypes.c_int),
                ('x_root', ctypes.c_int), ('y_root', ctypes.c_int), ('state', ctypes.c_uint),
                ('keycode', ctypes.c_uint), ('same_screen', ctypes.c_int)]


class _XEvent(ctypes.Union):
    _fields_ = [('type', ctypes.c_int), ('key', _XKeyEvent), ('pad', ctypes.c_long * 24)]


_X_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _load_xlib():
    xlib = ctypes.CDLL('libX11.so.6')
    display, ulong, cint, cuint = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
    for name, restype, argtypes in (
            ('XOpenDisplay', display, [ctypes.c_char_p]),
            ('XCloseDisplay', cint, [display]),
            ('XDefaultRootWindow', ulong, [display]),
            ('XKeysymToKeycode', ctypes.c_ubyte, [display, ulong]),
            ('XGrabKey', cint, [display, cint, cuint, ulong, cint, cint, cint]),
            ('XkbSetDetectableAutoRepeat', cint, [display, cint, ctypes.c_void_p]),
            ('XSetErrorHandler', ctypes.c_void_p, [ctypes.c_void_p]),
            ('XSync', cint, [display, cint]),
            ('XFlush', cint, [display]),
            ('XPending', cint, [display]),
            ('XNextEvent', cint, [display, ctypes.c_void_p]),
            ('XQueryKeymap', cint, [display, ctypes.c_void_p]),
            ('XAllowEvents', cint, [display, cint, ulong]),
            ('XConnectionNumber', cint, [display])):
        function = getattr(xlib, name)
        function.restype, function.argtypes = restype, argtypes
    return xlib


class RightShiftSlash:
    """Calls `pressed`, on a thread of its own, once for each Right Shift + /, when the / is let go."""

    def __init__(self, pressed):
        self._pressed = pressed
        self._thread = None
        self._wake = None  # a pipe: a byte in it ends the thread
        self._ours = False  # the / of our chord is down

    def start(self):
        """Takes the key. False (and a line in the log) when it cannot."""
        try:
            xlib = _load_xlib()
        except (OSError, AttributeError) as error:
            _log(f'Right Shift+/ is not available: {error}')
            return False
        display = xlib.XOpenDisplay(None)
        if not display:
            _log('Right Shift+/ is not available: no X display')
            return False
        slash = xlib.XKeysymToKeycode(display, _XK_SLASH)
        shift_right = xlib.XKeysymToKeycode(display, _XK_SHIFT_RIGHT)
        refused = []
        # Xlib's handler is one for the whole process and the default one ends it: ours for these requests only
        handler = _X_ERROR_HANDLER(lambda _display, _event: refused.append(True) or 0)
        previous = xlib.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
        root = xlib.XDefaultRootWindow(display)
        for locks in (0, _CAPS_LOCK, _NUM_LOCK, _CAPS_LOCK | _NUM_LOCK):
            xlib.XGrabKey(display, slash, _SHIFT | locks, root, False, _GRAB_ASYNC, _GRAB_SYNC)
        xlib.XkbSetDetectableAutoRepeat(display, True, None)  # a held key repeats its press, with no releases between
        xlib.XSync(display, False)
        xlib.XSetErrorHandler(previous)
        if refused or not slash or not shift_right:
            _log('Right Shift+/ is not available: another program holds Shift+/, or the keyboard has no such keys')
            xlib.XCloseDisplay(display)
            return False
        self._wake = os.pipe()
        self._thread = threading.Thread(target=self._run, args=(xlib, display, slash, shift_right), daemon=True)
        self._thread.start()
        return True

    def close(self):
        if self._thread is None:
            return
        os.write(self._wake[1], b'x')
        self._thread.join(timeout=5)
        for end in self._wake:
            os.close(end)
        self._thread = self._wake = None

    def _run(self, xlib, display, slash, shift_right):
        event, keys = _XEvent(), (ctypes.c_ubyte * 32)()
        try:
            connection = xlib.XConnectionNumber(display)
            while True:
                while xlib.XPending(display):
                    xlib.XNextEvent(display, ctypes.byref(event))
                    if event.type == _KEY_PRESS and event.key.keycode == slash and not self._ours:
                        xlib.XQueryKeymap(display, keys)  # as it was at this press: the keyboard is frozen
                        self._ours = bool(keys[shift_right >> 3] & (1 << (shift_right & 7)))
                        xlib.XAllowEvents(display, _ASYNC_KEYBOARD if self._ours else _REPLAY_KEYBOARD, event.key.time)
                        xlib.XFlush(display)
                    elif event.type == _KEY_RELEASE and event.key.keycode == slash and self._ours:
                        # on the release: the grab has ended, so the popup can take the keyboard, and a held / cannot repeat
                        self._ours = False
                        self._pressed()
                if self._wake[0] in select.select([connection, self._wake[0]], [], [])[0]:
                    return
        except Exception as error:
            _log(f'Right Shift+/ stopped working: {error!r}')
        finally:
            xlib.XCloseDisplay(display)  # also when something broke: a grab left behind would freeze the keyboard
