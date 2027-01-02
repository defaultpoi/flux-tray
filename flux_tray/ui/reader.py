"""The window beside the popup for a news row. A pointer resting on the row shows its picture (the feed's, else the
one its page names; fetched ahead for the rows the popup lists), author, the feed's text and categories; a middle click (or Left, in a popup opened by the key) keeps the window, which then scrolls, loads
the article of the item's page (`article.py`) and has a button that opens it in the browser. For a void-packages commit
it also says what is new in the package since the installed version, or what the package is (`pkgnews.py`)."""

import threading

from ..article import (ArticleError, better_article, download_bytes, fetch_article, page_picture, wants_article_page,
                       without_headline)
from ..gi_env import GLib, Gdk, GdkPixbuf, Gtk, Pango
from ..links import is_web_url, open_link
from ..log import _log
from ..pkgnews import click_page, package_commit, package_note, package_of
from ..rules import item_detail_text, item_summary
from .popup import MAX_LIST_ITEMS, MAX_TITLE_LEN
from .rows import place_beside, screen_geometry

NEWS_LOOKUP_DELAY_MS = 200  # a hover opens at once; a pointer only passing a row fetches and runs nothing
NEWS_HEIGHT_SHARE = 0.7  # of the screen, at most: room for a hover's picture, title and text
NEWS_HOVER_TEXT_CHARS = 4000  # more than a hover can show; laying out a whole article takes seconds
NEWS_PICTURE_HEIGHT_PX = 220
NEWS_PICTURE_MAX_BYTES = 2_000_000
NEWS_PICTURE_WORKERS = 2  # threads at most that fetch the pictures ahead
NEWS_MARGIN_PX = 8


def news_picture(url, max_width):
    """The picture at `url`, no larger than `max_width` by NEWS_PICTURE_HEIGHT_PX. For a worker thread; raises when
    it cannot be had."""
    def fit(loader, width, height):
        scale = min(1, max_width / width, NEWS_PICTURE_HEIGHT_PX / height)
        loader.set_size(max(1, int(width * scale)), max(1, int(height * scale)))

    loader = GdkPixbuf.PixbufLoader()
    loader.connect('size-prepared', fit)
    try:
        loader.write(download_bytes(url, NEWS_PICTURE_MAX_BYTES))
    finally:
        loader.close()
    return loader.get_pixbuf()


def _packed(pixbuf):
    """`pixbuf` as a JPEG (a PNG when it has transparency): a tenth of what its pixels take, for keeping."""
    kind, keys, values = ('png', [], []) if pixbuf.get_has_alpha() else ('jpeg', ['quality'], ['90'])
    return pixbuf.save_to_bufferv(kind, keys, values)[1]


def _unpacked(data):
    loader = GdkPixbuf.PixbufLoader()
    loader.write(data)
    loader.close()
    return loader.get_pixbuf()


def _news_label(text='', markup=''):
    label = Gtk.Label()
    label.set_xalign(0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_width_chars(30)  # or GTK measures a long text at one character a line: five times slower
    label.set_max_width_chars(40)  # the window's width decides, not the longest line
    label.get_style_context().add_class('menu-text')  # black on the window's white, whatever the theme
    if markup:
        label.set_markup(markup)
    else:
        label.set_text(text)
    return label


def _body_text(text):
    return f'<span size="large">{GLib.markup_escape_text(text)}</span>'


def _package_text(note):
    heading = f'<span size="large" weight="bold">{GLib.markup_escape_text(note["heading"])}</span>'
    return heading + ('\n' + _body_text(note['text']) if note['text'] else '')


def _row_item(row):
    """What the window would show for a row: a news item or an entry of Updates available, else None."""
    return getattr(row, 'news_item', None) or getattr(row, 'package_item', None)


def _quiet_text(text):
    """Author, categories and what the window says of itself: the list's own size, in grey."""
    return f'<span foreground="#555555">{GLib.markup_escape_text(text)}</span>'


class ReaderMixin:
    _reader = None  # the window, while one shows
    _reader_item = None  # the id of the item it shows
    _reader_pinned = False
    _reader_timer = 0  # the wait before a resting pointer opens it
    _hover_row = None

    def _connect_reader(self, listbox):
        """The news list asks for the window: by the pointer's motion, and by a middle click."""
        listbox.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        listbox.connect('motion-notify-event', self._on_news_motion)
        listbox.connect('leave-notify-event', self._on_news_leave)
        listbox.connect('button-press-event', self._on_news_button)  # ahead of the list's own handler
        listbox.connect('remove', lambda *_: self._drop_news_hover())  # the row under the pointer may be gone
        listbox.connect('unmap', lambda *_: self.close_reader())  # the popup was closed

    @staticmethod
    def _news_row_at(listbox, event):
        """The row under the pointer that has a window, else None. Over the button of a row the event's position is the
        button's."""
        widget = Gtk.get_event_widget(event)
        where = widget.translate_coordinates(listbox, int(event.x), int(event.y)) if widget else None
        row = listbox.get_row_at_y(where[1] if where else int(event.y))
        return row if _row_item(row) else None

    def _on_news_motion(self, listbox, event):
        row = self._news_row_at(listbox, event)
        if row is not self._hover_row:
            self._drop_news_hover()
            self._hover_row = row
            if row is not None and not self._reader_pinned:
                self.show_reader(_row_item(row), pinned=False)
        return False

    def _on_news_leave(self, _listbox, event):
        if event.detail != Gdk.NotifyType.INFERIOR:  # not into a button of a row
            self._drop_news_hover()
        return False

    def _on_news_button(self, listbox, event):
        row = self._news_row_at(listbox, event) if event.button == 2 else None
        if row is None:
            self._drop_news_hover()  # a click acts on the row: what the pointer opened goes
            return False
        if event.type == Gdk.EventType.BUTTON_PRESS:  # not the extra event of a double click
            self.toggle_pinned_reader(_row_item(row))
        return True

    def toggle_pinned_reader(self, item):
        """The window for `item`, kept; taken away when it is the one already kept."""
        same = self._reader_pinned and self._reader_item == item.get('id')
        self._drop_news_hover()
        if same:
            self.close_reader()
        else:
            self.show_reader(item, pinned=True)

    def _drop_news_hover(self):
        """Forgets the row under the pointer and takes away the window it opened; a pinned one stays."""
        self._hover_row = None
        if self._reader_timer:
            GLib.source_remove(self._reader_timer)
            self._reader_timer = 0
        if not self._reader_pinned:
            self._destroy_reader()

    def close_reader(self):
        self._destroy_reader()
        self._drop_news_hover()

    def _destroy_reader(self):
        window, self._reader = self._reader, None
        self._reader_item, self._reader_pinned = None, False
        if window is not None:
            window.destroy()

    def show_reader(self, item, pinned):
        """The window for `item`. The pointer opens none for a row that has nothing more to show."""
        if self.popup is None or not self.popup.get_visible():
            return
        text = item_summary(self.item_summaries, item)
        picture = item_summary(self.item_images, item)  # the same shape: {feed url: {item id: address}}
        held = self.item_pictures.get(item.get('id'))  # fetched already
        author = str(item.get('author') or '')
        details = '\n'.join(filter(None, ('Updated since last check' if item.get('live') else '',
                                          item_detail_text(item))))
        title = item.get('title') or ''
        link = item.get('link')
        look_in_page = not picture and self.online and wants_article_page(link)
        commit = package_commit(item)
        package = package_of(item) if self.online else None
        update = 'pkgname' in item  # a row of Updates available: no page of its own, nothing but the package
        body = text
        if commit:  # a commit's message begins with its subject, which the heading says already
            first, _, rest = text.partition('\n')
            if first.strip() == title.strip():
                body = rest.strip()
        if not pinned and not (text or held or picture or look_in_page or package or author or details
                               or len(title) > MAX_TITLE_LEN):
            return
        self._destroy_reader()

        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        window.set_decorated(False)
        window.set_skip_taskbar_hint(True)
        window.set_skip_pager_hint(True)
        window.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
        window.set_keep_above(True)
        window.get_style_context().add_class('popup-content')  # white, as the list
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        frame.set_border_width(NEWS_MARGIN_PX)
        window.add(frame)
        window.bar = None
        if pinned:
            window.bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            close = Gtk.Button(label='\u2715')
            close.set_tooltip_text('Close')
            close.connect('clicked', lambda *_: self.close_reader())
            if not update:
                browser = Gtk.Button(label='Open in browser')
                browser.set_sensitive(self.online and is_web_url(link))
                browser.connect('clicked', lambda *_: self._reader_to_browser(item))
                window.bar.pack_start(browser, False, False, 0)
            window.bar.pack_end(close, False, False, 0)
            frame.pack_start(window.bar, False, False, 0)

        window.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        window.picture = Gtk.Image()
        window.picture.set_no_show_all(True)  # it takes no room until there is a picture
        if held:
            window.picture.set_from_pixbuf(_unpacked(held))
            window.picture.show()
        window.status = _news_label()
        window.status.set_no_show_all(True)  # shown only when there is something to say
        window.text = _news_label(markup=_body_text(body if pinned else body[:NEWS_HOVER_TEXT_CHARS]))
        window.text.set_no_show_all(True)
        window.text.set_visible(bool(body))
        window.package = _news_label(markup=_quiet_text('Looking up the package\u2026'))
        window.package.set_no_show_all(True)
        window.package.set_visible(bool(package))
        heading = _news_label(markup=f'<span size="x-large" weight="bold">{GLib.markup_escape_text(title)}</span>')
        byline = [_news_label(markup=_quiet_text(author))] if author else []
        for widget in (window.picture, heading, *byline, window.status, window.text, window.package):
            window.body.pack_start(widget, False, False, 0)
        if details:
            window.body.pack_start(_news_label(markup=_quiet_text(details)), False, False, 0)
        window.scroller = Gtk.ScrolledWindow()
        window.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        window.scroller.add(window.body)
        frame.pack_start(window.scroller, True, True, 0)

        window.limit = int(screen_geometry().height * NEWS_HEIGHT_SHARE)
        window.width = place_beside(self.popup, window, window.limit + (50 if pinned else 2 * NEWS_MARGIN_PX))
        self._reader, self._reader_item, self._reader_pinned = window, item.get('id'), pinned
        frame.show_all()
        if pinned and not update:
            self._start_article(window, link, title, text)
        self._fit_reader()
        window.show()

        def look_up():
            self._reader_timer = 0
            if not held and (look_in_page or (picture and self.online)):
                threading.Thread(target=self._load_news_picture, args=(window, item.get('id'), picture, link),
                                 daemon=True).start()
            if package:
                threading.Thread(target=self._load_package, args=(window, package), daemon=True).start()
            return False

        if pinned:
            look_up()
        else:  # removed with the window, by _drop_news_hover
            self._reader_timer = GLib.timeout_add(NEWS_LOOKUP_DELAY_MS, look_up)

    def _fit_reader(self):
        """The window as tall as what it holds, up to its limit; what is longer scrolls."""
        window = self._reader
        wanted = window.body.get_preferred_height_for_width(window.width - 2 * NEWS_MARGIN_PX)[1]
        window.scroller.set_min_content_height(min(wanted, window.limit))
        window.resize(window.width, 1)

    def _say_in_reader(self, window, words):
        window.status.set_markup(_quiet_text(words))
        window.status.set_visible(bool(words))

    def _start_article(self, window, link, title, feed_text):
        if not wants_article_page(link):
            self._say_in_reader(window, '' if feed_text else 'The feed sends no text for this item.')
        elif not self.online:
            self._say_in_reader(window, 'Offline: only what the feed sent.')
        else:
            self._say_in_reader(window, 'Loading the article\u2026')
            threading.Thread(target=self._load_article, args=(window, link, title, feed_text), daemon=True).start()

    def _load_article(self, window, link, title, feed_text):
        """In a thread of its own."""
        try:
            article = better_article(feed_text, without_headline(fetch_article(link), title))
            problem = '' if article else ('The page gave no more text than the feed.' if feed_text
                                          else 'The page gave no article text.')
        except ArticleError as error:
            article, problem = '', str(error)
        GLib.idle_add(self._article_loaded, window, article, problem)

    def _article_loaded(self, window, article, problem):
        if window is self._reader:  # else it was closed, or shows another item by now
            if article:
                window.text.set_markup(_body_text(article))
                window.text.show()
            self._say_in_reader(window, problem)
            self._fit_reader()
        return False

    def _load_package(self, window, package):
        """In a thread of its own."""
        try:
            note = package_note(*package)
        except Exception as error:
            _log(f'a package could not be looked up: {type(error).__name__}')
            note = None
        GLib.idle_add(self._package_loaded, window, note)

    def _package_loaded(self, window, note):
        if window is not self._reader:
            return False
        if note:
            window.package.set_markup(_package_text(note))
            if window.bar is not None and note['link']:
                button = Gtk.Button(label=note['button'])
                button.set_sensitive(is_web_url(note['link']))
                button.connect('clicked', lambda *_: self._reader_open(note['link']))
                window.bar.pack_start(button, False, False, 0)
                button.show()
        else:
            window.package.hide()
        self._fit_reader()
        return False

    def open_package_page(self, item):
        """A left click on a void-packages commit: the homepage of a package that is not installed, else the commit."""
        threading.Thread(target=self._find_click_page, args=(item,), daemon=True).start()

    def _find_click_page(self, item):
        """In a thread of its own."""
        try:
            page = click_page(item)
        except Exception as error:
            _log(f'a package could not be looked up: {type(error).__name__}')
            page = item['link']
        GLib.idle_add(lambda: open_link(page) and False)  # False: once

    def _reader_open(self, link):
        """A changelog or homepage: the item stays unread."""
        self.close_reader()
        open_link(link)

    def load_pictures_ahead(self):
        """Fetches, in the background, the pictures of the news rows the popup lists that were not asked for yet,
        and forgets those of items that are gone."""
        with self.lock:
            held = self.state.get('unread', []) + self.state.get('read_later', [])
            for gone in self.item_pictures.keys() - {item.get('id') for item in held}:
                del self.item_pictures[gone]
            wanted = {item.get('id') for item in self._listed_news()} - self.item_pictures.keys()
            start = min(len(wanted), NEWS_PICTURE_WORKERS - self.picture_workers)
            self.picture_workers += start
        for _ in range(start):
            threading.Thread(target=self._load_pictures, daemon=True).start()

    def _listed_news(self):
        """The first unread items, then the first saved ones: the rows that can be hovered. The caller holds the lock."""
        return self.state.get('unread', [])[:MAX_LIST_ITEMS] + self.state.get('read_later', [])[:MAX_LIST_ITEMS]

    def _load_pictures(self):
        """In a thread of its own: one item at a time until each listed one has been asked for, or offline."""
        while True:
            with self.lock:
                item = next((i for i in self._listed_news() if i.get('id') not in self.item_pictures), None)
                if item is None or not self.online:
                    self.picture_workers -= 1
                    return
                self.item_pictures[item.get('id')] = b''  # taken: the other thread leaves it
            self._fetch_picture(item.get('id'), item_summary(self.item_images, item), item.get('link'))

    def _fetch_picture(self, item_id, url, link):
        """The item's picture, packed and put in item_pictures; b'' when none can be had. Without one from the feed
        (`url` is ''), the one the page at `link` names. For a worker thread."""
        data = b''
        try:
            url = url or (page_picture(link) if wants_article_page(link) else '')
            if url:
                data = _packed(news_picture(url, self.popup_width - 2 * NEWS_MARGIN_PX))
        except Exception as error:
            _log(f'a news picture could not be had: {type(error).__name__}')
        self.item_pictures[item_id] = data
        return data

    def _load_news_picture(self, window, item_id, url, link):
        """In a thread of its own: for a window whose picture is not there yet."""
        data = self._fetch_picture(item_id, url, link)
        if data:
            GLib.idle_add(self._news_picture_loaded, window, data)

    def _news_picture_loaded(self, window, data):
        if window is self._reader:
            window.picture.set_from_pixbuf(_unpacked(data))
            window.picture.show()
            self._fit_reader()
        return False

    def _reader_to_browser(self, item):
        """As a left click on the row: the page is opened and the item leaves the list it is in."""
        self.close_reader()
        with self.lock:
            saved = any(held.get('id') == item.get('id') for held in self.state.get('read_later', []))
        if saved:
            self.open_read_later(item.get('id'), item.get('link'))
        else:
            self._remove_unread(item.get('id'))
            open_link(item.get('link'))
            self.update_icon()
            self.refresh_list()
