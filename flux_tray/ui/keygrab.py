"""Typing into a box of the popup.

The popup is a window of type POPUP, which no window manager gives the keyboard (that is why it never takes the focus of the
window you are working in), so a text box in it hears nothing. A box takes the keyboard for itself while it is clicked into
and gives it back when you press Enter or Escape, when the pointer leaves the popup, and when the popup is hidden: the
keyboard is held only while you are plainly typing in the popup, and never for good.

A popup opened by Right Shift + / holds the keyboard the same way for its rows (`keys.py`). One holds it at a time.
"""

from ..gi_env import Gdk, Gtk


class KeyboardGrab:
    """The keyboard of the display, held for `widget` (in the popup) while the person types in it."""

    _holder = None  # the one that holds it now

    def __init__(self, widget, on_release=None):
        self.widget = widget
        self.on_release = on_release
        self.seat = None
        self._window = None  # the popup the handlers below are on
        self._handlers = []

    @property
    def held(self):
        return self.seat is not None

    def take(self):
        """Holds the keyboard. False when it cannot be (the popup is not on screen, another program holds it)."""
        if self.held:
            return True
        top = self.widget.get_toplevel()
        window = top.get_window() if isinstance(top, Gtk.Window) else None
        if window is None or not window.is_viewable():
            return False
        if KeyboardGrab._holder is not None:
            KeyboardGrab._holder.release()  # else its later release would take the keyboard away from this one
        seat = window.get_display().get_default_seat()
        if seat.grab(window, Gdk.SeatCapabilities.KEYBOARD, True, None, None, None, None) != Gdk.GrabStatus.SUCCESS:
            return False
        self.seat, self._window = seat, top
        KeyboardGrab._holder = self
        top.add_events(Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self._handlers = [top.connect('leave-notify-event', self._on_leave), top.connect('hide', self._on_hide)]
        return True

    def release(self):
        """Gives the keyboard back; nothing if it is not held."""
        seat, top, handlers = self.seat, self._window, self._handlers
        if seat is None:
            return
        self.seat, self._window, self._handlers = None, None, []
        for handler in handlers:
            top.disconnect(handler)
        seat.ungrab()
        KeyboardGrab._holder = None
        if self.on_release is not None:
            self.on_release()

    def _on_leave(self, _top, event):
        if event.detail != Gdk.NotifyType.INFERIOR:  # the pointer going into a widget of the popup is not leaving it
            self.release()
        return False

    def _on_hide(self, _top):
        self.release()
