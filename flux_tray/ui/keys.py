"""The popup driven from the keyboard. Right Shift + / (`hotkey.py`) opens it holding the keyboard: Up and Down move a
highlight through the news rows (Down also dismisses the unread row it leaves), and the highlighted row has its preview
(the window a resting pointer shows, `reader.py`) beside the popup. Left opens the whole article instead, Right saves an
unread row to Read later and takes a saved one off it, Backspace undoes, Enter opens in the browser.
A popup that opens by itself takes nothing that is being typed but ↓, while it lists unread news: the first press gives it
the keyboard and marks the first row."""

from ..gi_env import GLib, Gdk, Gtk
from ..hotkey import DownKey, RightShiftSlash
from ..log import _log
from .keygrab import KeyboardGrab
from .popup import LIST_BOTTOM_SPACE_PX

KEY_ROW_CLASS = 'key-row'
KEY_SCROLL_SHARE = 0.9  # of the article window's height, per Space or Page key


class KeysMixin:
    _popup_keys = None  # the popup's hold on the keyboard, when the key opened it
    _key_id = None  # the news item highlighted
    _key_at = 0  # its place among the news rows: where the highlight goes when the item is gone
    _key_closing = False  # Shift+/ went down in the popup: letting go of it closes the popup
    _key_preview = 0  # the idle that will show the marked row's preview, while one waits
    _popup_self_opened = False  # the popup opened by itself and has not had the keyboard yet
    _down_key = None  # ↓ held for such a popup (hotkey.DownKey), and the watch on it
    _down_watch = 0

    def start_hotkey(self):
        self._hotkey = RightShiftSlash(lambda: GLib.idle_add(self.toggle_popup_by_key))
        self._hotkey.start()
        return False

    def toggle_popup_by_key(self):
        if self.popup and self.popup.get_visible():
            self.popup.hide()
        else:
            self.show_popup()
            self._take_popup_keys()
        return False

    def _connect_popup_keys(self, window):
        window.connect('key-press-event', self._on_row_key)
        window.connect('key-release-event', self._on_row_key_release)
        window.connect('hide', self._stop_listening_for_down)

    def _has_popup_keys(self):
        return self._popup_keys is not None and self._popup_keys.held

    def _listen_for_down(self):
        """↓ alone is taken while a popup that opened by itself shows unread news. Called when either may have changed."""
        if not (self._popup_self_opened and self.popup and self.popup.get_visible()
                and any(hasattr(row, 'entry_id') for row in self._news_rows())):
            self._stop_listening_for_down()
            return
        if self._down_key is not None:
            return
        key = DownKey()
        if key.take():
            self._down_key = key
            self._down_watch = GLib.io_add_watch(key.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN,
                                                 self._on_down_key)

    def _stop_listening_for_down(self, *_):
        if self._down_watch:
            GLib.source_remove(self._down_watch)
        if self._down_key is not None:
            self._down_key.close()
        self._down_key, self._down_watch = None, 0

    def _on_down_key(self, *_):
        if not self._down_key.let_go():
            return True
        self._down_watch = 0  # this watch ends by returning False
        self._stop_listening_for_down()
        if self.popup and self.popup.get_visible():
            self._take_popup_keys()  # the first row is marked; nothing is dismissed by this press
        return False

    def _take_popup_keys(self):
        self._popup_self_opened = False
        self._popup_keys = KeyboardGrab(self.popup, on_release=self._popup_keys_gone)
        self._key_id, self._key_at, self._key_closing = None, 0, False
        if not self._popup_keys.take():
            _log('the popup could not take the keyboard: another program holds it')
        self.mark_key_row()

    def _popup_keys_gone(self):
        for row in self._news_rows():
            row.get_style_context().remove_class(KEY_ROW_CLASS)
        self._drop_news_hover()  # no mark, no preview

    def _news_rows(self):
        return [row for row in self.listbox.get_children() if getattr(row, 'news_item', None)]

    def _highlighted_row(self):
        return next((row for row in self._news_rows() if row.news_item.get('id') == self._key_id), None)

    def mark_key_row(self):
        """The highlight, after the list was made or changed: on its item, else on the row now in that place."""
        if not self._has_popup_keys():
            return
        rows = self._news_rows()
        if rows:
            at = next((i for i, row in enumerate(rows) if row.news_item.get('id') == self._key_id),
                      min(self._key_at, len(rows) - 1))
            self._highlight(rows, at)

    def _highlight(self, rows, at):
        for row in rows:
            row.get_style_context().remove_class(KEY_ROW_CLASS)
        rows[at].get_style_context().add_class(KEY_ROW_CLASS)
        self._key_id, self._key_at = rows[at].news_item.get('id'), at
        if not self._key_preview:  # once the list is laid out and scrolled: a scroll takes a preview away
            self._key_preview = GLib.idle_add(self._preview_key_row, priority=GLib.PRIORITY_LOW)

    def _preview_key_row(self):
        """Beside the popup, what a pointer resting on the marked row would show."""
        self._key_preview = 0
        row = self._highlighted_row()
        if (row is not None and self._has_popup_keys() and self._hover_row is None and not self._reader_pinned
                and self._reader_item != row.news_item.get('id')):
            self._drop_news_hover()  # the last one, and its wait before fetching
            self.show_reader(row.news_item, pinned=False)
        return False

    def _move_highlight(self, step):
        rows = self._news_rows()
        if not rows:
            return
        self.close_reader()
        self._highlight(rows, (self._key_at + step) % len(rows))
        self._show_key_row()

    def _show_key_row(self):
        """Scrolls the marked row into view."""
        row = self._highlighted_row()
        if row is not None:
            adjustment = self.scroller.get_vadjustment()
            if self._key_at == 0:
                adjustment.set_value(0)  # with the header over the first row
            else:
                area = row.get_allocation()  # in the list, which is at the top of what scrolls
                covered = LIST_BOTTOM_SPACE_PX if self.timer_visible else 0  # the timer slide lies over the bottom
                adjustment.clamp_page(area.y, area.y + area.height + covered)
        return False

    def _dismiss_and_move_down(self, row):
        """Down from an unread row: it has been looked at, so it is dismissed. The mark goes to the row that takes its
        place, or round to the top when there is none below."""
        if row is self._news_rows()[-1]:
            self._key_at = 0
        self.close_reader()
        self._remove_unread_row(row, row.entry_id)
        GLib.idle_add(self._show_key_row)  # once the list is laid out without it

    def _save_and_move_down(self, item_id):
        """Right on an unread row: saved to Read later, and the mark goes on to the next row."""
        self._key_id = None  # the row now in this place, not after the saved one into Read later
        self.on_save_clicked(None, item_id)
        rows = self._news_rows()
        if rows and self._key_id == item_id:  # the last unread one listed: it is itself what took its place
            self._highlight(rows, (self._key_at + 1) % len(rows))
        GLib.idle_add(self._show_key_row)

    def _bring_back(self):
        """Backspace: the story last dismissed or saved returns, and the mark goes to it."""
        item_id = self.undo_dismissal()
        if item_id is None:
            return
        self.close_reader()
        self._key_id = item_id
        self.update_icon()
        self.refresh_list(keep_open=True)
        GLib.idle_add(self._show_key_row)

    def _on_row_key(self, window, event):
        """A box that is being typed in keeps its keys."""
        if not self._has_popup_keys() or isinstance(window.get_focus(), Gtk.Entry):
            return False
        key, row = event.keyval, self._highlighted_row()
        if key == Gdk.KEY_Down and hasattr(row, 'entry_id'):  # a saved row is only left, never dismissed
            self._dismiss_and_move_down(row)
        elif key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self._move_highlight(-1 if key == Gdk.KEY_Up else 1)
        elif key == Gdk.KEY_Left:
            if row is not None:
                self.toggle_pinned_reader(row.news_item)
        elif key == Gdk.KEY_Right:
            if row is not None:
                self.close_reader()
                if hasattr(row, 'readlater_id'):
                    self.on_read_later_remove_clicked(None, row.readlater_id)
                else:
                    self._save_and_move_down(row.entry_id)
        elif key == Gdk.KEY_BackSpace:
            self._bring_back()
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if row is not None:
                self.close_reader()
                self.on_row_activated(self.listbox, row)  # as a left click
        elif key in (Gdk.KEY_space, Gdk.KEY_Page_Down, Gdk.KEY_Page_Up):
            if self._reader is not None:
                adjustment = self._reader.scroller.get_vadjustment()
                step = KEY_SCROLL_SHARE * adjustment.get_page_size()
                adjustment.set_value(adjustment.get_value() + (-step if key == Gdk.KEY_Page_Up else step))
        elif key == Gdk.KEY_question:
            self._key_closing = True  # on its release: closing now would let a held key open the popup again
        elif key == Gdk.KEY_Escape and self._reader_pinned:
            self.close_reader()
        else:
            return False
        return True  # Enter and Space would otherwise press whichever button GTK gave the focus

    def _on_row_key_release(self, window, event):
        if self._key_closing and event.keyval in (Gdk.KEY_question, Gdk.KEY_slash):  # Shift may be up already
            self._key_closing = False
            window.hide()
            return True
        return False
