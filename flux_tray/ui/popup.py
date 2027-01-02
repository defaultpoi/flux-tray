"""The popup window and its list."""

import threading

from ..gi_env import GLib, Gdk, Gtk, Pango
from ..config import (
    load_feeds,
    load_highlight_words,
    load_launcher_entries,
    load_network_reset_command,
    load_orphan_nudge,
    load_timer_settings,
)
from ..constants import CONFIG_FILE, OFFLINE_BANNER_TEXT, TIMER_HEIGHT_COUNTDOWN_PX
from ..desktop import edit_file_externally, is_fullscreen_active, run_launcher_command
from ..links import open_link
from ..pkgnews import package_commit
from ..playback import open_twitch_stream, open_youtube_stream
from ..rules import group_unread_by_feed, item_is_highlighted
from ..updates import format_change
from .library import LibraryAccordion
from .timer import TIMER_RESERVED_HEIGHT_PX, format_timer_countdown
from .music import MusicAccordion
from .podcasts import PodcastAccordion


MAX_LIST_ITEMS = 40


MAX_TITLE_LEN = 60


                          # change to ['doas'] if that's what you use; requires
                          # passwordless (NOPASSWD) rules for xbps-install, since
                          # updates run headlessly with no terminal/tty attached
WINDOW_WIDTH = 471  # 380 * 1.2, +15px total


LAUNCHER_MAX_HEIGHT_PX = 300  # the Launch list scrolls beyond this


LIST_BOTTOM_SPACE_PX = 85  # reserved under the last row for the timer slide (countdown mode)
ORPHAN_LIST_MAX_NAMES = 30  # package names listed under an expanded orphaned-packages header
SUMMARY_MAX_NAMES = 60  # package names listed in one line of the update summary
# the icon in front of a news item saves it for later; the first one the icon theme has is used
SAVE_ICONS = ('bookmark-new-symbolic', 'bookmark-new', 'starred-symbolic', 'mail-mark-read-symbolic')
# and in front of a saved item it takes it off the list again
REMOVE_ICONS = ('list-remove-symbolic', 'edit-delete-symbolic', 'window-close-symbolic')


def _available_icon(candidates):
    """The first of the icon names the current theme has, else the last one."""
    theme = Gtk.IconTheme.get_default()
    if theme is None:  # no screen to ask (a headless run): any name will do
        return candidates[0]
    for name in candidates:
        if theme.has_icon(name):
            return name
    return candidates[-1]


POPUP_CSS = """
list row { padding: 1px 3px; min-height: 0px; }
notebook.media-tabs tab { padding: 3px 4px; min-width: 0; }
button.media-accordion-header.media-accordion-open { box-shadow: inset 0 -3px @theme_selected_bg_color; }
button { padding: 1px; }
.list-bar button, .find-filter button { padding: 2px 8px; }
list, viewport, scrolledwindow, overlay, .popup-content { background: #ffffff; }
list, list label { color: #000000; }
.weather-bar { background: #e8eef5; }
row.breaking-on { background: #ffc9c9; }
.offline-banner { background: #b3261e; color: #ffffff; padding: 3px 6px; font-weight: bold; }
.offline-banner label { color: #ffffff; font-weight: bold; }
.offline-banner button label { color: #000000; font-weight: normal; }
.schedule-warning { background: #b3261e; padding: 3px 6px; }
.schedule-warning label { color: #ffffff; font-weight: bold; }
.schedule-warning button label { color: #000000; font-weight: normal; }
.weather-bar label, .timer-bar label { color: #000000; }
.timer-bar { background: #ffffff; }
.menu-text { color: #000000; }
.menu-text:disabled { color: #8a8a8a; }
.timer-status { background: rgba(255, 255, 255, 0.9); border-radius: 4px; padding: 1px 6px; }
.missed-on { background: #ffc9c9; }
.timer-status label.missed-text, label.missed-text { color: #b3261e; font-weight: bold; }
.timer-status label { color: #333333; font-size: 11px; }
.live-badge { color: #b3261e; font-weight: bold; font-size: 10px; padding: 0 4px; }
row.key-row { background: #b9d4f5; }
"""


OPEN_HEADER_CLASS = 'media-accordion-open'


def _mark_header_open(header_button, opened):
    """The header of the accordion that is open looks like the selected tab of a row of tabs; the others do not."""
    context = header_button.get_style_context()
    if opened:
        context.add_class(OPEN_HEADER_CLASS)
    else:
        context.remove_class(OPEN_HEADER_CLASS)


def _title_label(full_title):
    """The bold, black, end-ellipsized label of a news or update row, its text cut
    at MAX_TITLE_LEN. Returns the label and whether the title was cut."""
    truncated = len(full_title) > MAX_TITLE_LEN
    title = full_title[:MAX_TITLE_LEN - 1] + '\u2026' if truncated else full_title
    label = Gtk.Label()
    label.set_markup(f'<span foreground="#000000"><b>{GLib.markup_escape_text(title)}</b></span>')
    label.set_xalign(0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_hexpand(True)
    return label, truncated


class PopupMixin:
    def maybe_auto_show_startup(self):
        if self.has_anything_to_show():
            self.show_popup(auto=True)
        return False

    def _apply_compact_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(POPUP_CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _update_scroller_max_height(self):
        try:
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            screen_height = monitor.get_geometry().height
        except Exception:
            screen_height = 1080
        max_height = int(screen_height * 0.75)
        self.scroller.set_max_content_height(max_height)

    def on_launcher_button_clicked(self, button):
        """Builds the Launch list fresh (so config edits show up immediately)
        and pops it up above the button."""
        entries = load_launcher_entries()
        popover = Gtk.Popover.new(button)
        popover.set_position(Gtk.PositionType.TOP)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_start(4)
        box.set_margin_end(4)
        box.set_margin_top(4)
        box.set_margin_bottom(4)
        if not entries:
            hint = Gtk.Label(label='No commands yet — add them under [launcher]\nin the config (Label|command).')
            hint.set_margin_start(6)
            hint.set_margin_end(6)
            hint.set_margin_top(4)
            hint.set_margin_bottom(4)
            box.pack_start(hint, False, False, 0)
        for label, command in entries:
            item = Gtk.Button(label=label)
            item.set_relief(Gtk.ReliefStyle.NONE)
            item.get_child().set_xalign(0)
            item.set_tooltip_text(command)
            item.connect('clicked', self.on_launcher_item_clicked, command, popover)
            box.pack_start(item, False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(LAUNCHER_MAX_HEIGHT_PX)
        scroller.add(box)
        popover.add(scroller)
        popover.connect('closed', self.on_launcher_closed)
        scroller.show_all()
        popover.popup()

    def on_launcher_closed(self, popover):
        GLib.idle_add(popover.destroy)

    def on_launcher_item_clicked(self, _item, command, popover):
        run_launcher_command(command)
        popover.popdown()
        if self.popup:
            self.popup.hide()

    def build_popup_window(self):
        """The popup, top to bottom: weather bar, offline banner, schedule warning,
        the list with the timer slide over it, Media accordion (collapsed by default),
        the footer buttons. Each part is built by its own method; the order of the
        calls is the order the widgets were always made in, which the timer widgets
        depend on."""
        win = self._new_popup_window()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._add_weather_bar(outer)
        self._add_offline_banner(outer)
        self._add_schedule_warning(outer)

        content_overlay = self._build_list_overlay()
        timer_children = self._add_timer_slide(content_overlay)
        self._add_timer_status(content_overlay)
        self._apply_missed_style()  # a countdown missed while the popup was closed is still showing
        self._update_timer_widgets()
        self._update_timer_status()
        # timer_box has no_show_all(True) so that the popup's own show_all()
        # doesn't reveal it prematurely — but that flag ALSO blocks show_all()
        # called on timer_box itself (no_show_all stops recursion at the
        # widget that has it set, however show_all() was invoked). So its
        # children must be shown individually with .show(), which no_show_all
        # does not affect, rather than via any show_all() call on the box.
        for widget in timer_children:
            widget.show_all()
        self._apply_timer_mode()

        outer.pack_start(content_overlay, True, True, 0)

        # The accordions (slide-up lists of Movies with its Watch/Find/Track/Seen tabs, of Podcasts and of Music) are at the
        # bottom, just above the footer. Their three headers are one row of tabs; the list that is open is under the row.
        # Use pack_end so the revealers slide UP from the bottom edge of the popup
        self._media_accordion = LibraryAccordion(self)
        self.media_accordion_header, self.media_accordion_revealer = self._media_accordion.build()
        footer = self._build_footer()
        # Podcasts: not there at all until a podcast has something new
        self._podcast_accordion = PodcastAccordion(self)
        self.podcast_accordion_header, self.podcast_accordion_revealer = self._podcast_accordion.build()
        # Music: there while [music] has a playlist or a song is saved
        self._music_accordion = MusicAccordion(self)
        self.music_accordion_header, self.music_accordion_revealer = self._music_accordion.build()
        outer.pack_end(footer, False, False, 0)
        outer.pack_end(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 2)
        self._pack_accordions(outer)
        self._link_accordions()

        win.add(outer)
        self.popup = win

    def _new_popup_window(self):
        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.set_decorated(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_type_hint(Gdk.WindowTypeHint.POPUP_MENU)
        win.set_keep_above(True)
        win.set_default_size(WINDOW_WIDTH, -1)
        self._connect_popup_keys(win)  # ahead of Escape's handler: in a popup opened by the key it closes the article first
        win.connect('key-press-event', self.on_popup_key)
        return win

    def _add_weather_bar(self, outer):
        weather_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        weather_box.get_style_context().add_class('weather-bar')
        weather_box.set_margin_start(6)
        weather_box.set_margin_end(6)
        weather_box.set_margin_top(4)
        weather_box.set_margin_bottom(4)
        self.weather_box = weather_box
        self.rebuild_weather_bar()
        outer.pack_start(weather_box, False, False, 0)
        outer.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

    def _add_offline_banner(self, outer):
        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        banner.get_style_context().add_class('offline-banner')
        banner_label = Gtk.Label(label=OFFLINE_BANNER_TEXT)
        banner_label.set_hexpand(True)
        reset_btn = Gtk.Button(label='Reset network')
        reset_btn.set_tooltip_text(load_network_reset_command())
        reset_btn.connect('clicked', self.on_network_reset_clicked)
        banner.pack_start(banner_label, True, True, 0)
        banner.pack_start(reset_btn, False, False, 0)
        banner.set_no_show_all(True)  # shown/hidden by _set_online; children are shown explicitly
        banner_label.show()
        reset_btn.set_visible(bool(load_network_reset_command()))  # no command configured: no button
        banner.set_visible(not self.online)
        banner.set_tooltip_text(None if self.online else self._offline_tooltip())
        self.offline_banner = banner
        self.offline_banner_label = banner_label
        self.reset_btn = reset_btn
        outer.pack_start(banner, False, False, 0)

    def _add_schedule_warning(self, outer):
        warn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        warn_box.get_style_context().add_class('schedule-warning')
        warn_label = Gtk.Label()
        warn_label.set_xalign(0)
        warn_label.set_hexpand(True)
        cancel_btn = Gtk.Button(label='Cancel')
        cancel_btn.connect('clicked', self.on_schedule_cancel)
        warn_snooze_btn = Gtk.Button(label=f"Snooze {self._schedule_settings()['snooze']} min")
        warn_snooze_btn.connect('clicked', self.on_schedule_snooze)
        for widget in (warn_label, cancel_btn, warn_snooze_btn):
            warn_box.pack_start(widget, widget is warn_label, widget is warn_label, 0)
        warn_box.set_no_show_all(True)  # shown by _refresh_schedule_ui; children shown explicitly
        for widget in (warn_label, cancel_btn, warn_snooze_btn):
            widget.show()
        if self.schedule_warning:
            warn_label.set_text(f"{self.schedule_warning['action']} in {self.schedule_warning['left']} s")
        warn_box.set_visible(self.schedule_warning is not None)
        self.schedule_banner = warn_box
        self.schedule_banner_label = warn_label
        outer.pack_start(warn_box, False, False, 0)

    def _build_list_overlay(self):
        """The scrolled list (with the spacer under it) in an overlay the timer slide and
        its status readout are laid over. Sets self.scroller, self.listbox, self.list_spacer."""
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_min_content_height(TIMER_RESERVED_HEIGHT_PX)  # room for the Schedule slide even with an empty list
        self.scroller = scroller
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._connect_reader(self.listbox)
        self.listbox.connect('row-activated', self.on_row_activated)
        self.listbox.connect('button-press-event', self.on_listbox_button_press)

        # The list sits in a box together with a real spacer that reserves the
        # strip the timer slides over (timer_box is 60px tall, valign END; the
        # extra 25px keeps a gap above it instead of its top edge sitting flush
        # against the last row). It must be actual content rather than a margin
        # on the list: a margin lies outside every widget's paint area, so once
        # the list was scrolled to its end that strip rendered as an unpainted
        # black rectangle. An EventBox wraps it all so a right-click on any
        # empty part -- including the strip behind a closed timer -- closes
        # the popup.
        spacer = Gtk.Box()
        spacer.set_size_request(-1, LIST_BOTTOM_SPACE_PX)
        self.list_spacer = spacer
        list_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        list_content.pack_start(self.listbox, False, False, 0)
        list_content.pack_start(spacer, False, False, 0)
        list_events = Gtk.EventBox()
        list_events.get_style_context().add_class('popup-content')
        list_events.connect('button-press-event', self.on_empty_area_button_press)
        list_events.add(list_content)
        scroller.add(list_events)
        scroller.get_vadjustment().connect('value-changed', lambda *_: self._drop_news_hover())  # scrolled away

        content_overlay = Gtk.Overlay()
        content_overlay.add(scroller)
        return content_overlay

    def _add_timer_slide(self, content_overlay):
        """The Countdown/Schedule slide. Returns the boxes whose children must be shown
        one by one once the rest is set up (see build_popup_window)."""
        timer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        timer_box.set_margin_start(8)
        timer_box.set_margin_end(8)
        timer_box.set_margin_top(3)
        timer_box.set_margin_bottom(4)
        timer_box.set_size_request(-1, TIMER_HEIGHT_COUNTDOWN_PX)
        timer_box.set_halign(Gtk.Align.FILL)
        timer_box.set_valign(Gtk.Align.END)
        timer_box.get_style_context().add_class('timer-bar')
        timer_box.set_no_show_all(True)
        timer_box.set_visible(self.timer_visible)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.mode_buttons = {}
        for mode, title in (('countdown', 'Countdown'), ('schedule', 'Schedule')):
            mode_button = Gtk.ToggleButton(label=title)
            mode_button.set_active(self.timer_mode == mode)
            mode_button.connect('toggled', self.on_timer_mode_toggled, mode)
            self.mode_buttons[mode] = mode_button
            mode_row.pack_start(mode_button, False, False, 0)
        timer_label = Gtk.Label()
        timer_label.set_xalign(1)
        timer_label.set_hexpand(True)
        timer_label.set_text(format_timer_countdown(self.timer_remaining_seconds))
        self.timer_label = timer_label
        header.pack_start(mode_row, False, False, 0)
        header.pack_start(timer_label, True, True, 0)
        timer_box.pack_start(header, False, False, 0)

        timer_settings = load_timer_settings()
        max_seconds = timer_settings['max_seconds']
        step_seconds = timer_settings['step_seconds']
        if self.timer_remaining_seconds > max_seconds:
            self.timer_remaining_seconds = max_seconds  # clamp: config may have
                                                          # lowered max since a
                                                          # timer was last set
        timer_adjustment = Gtk.Adjustment(
            value=self.timer_remaining_seconds, lower=0, upper=max_seconds,
            step_increment=step_seconds, page_increment=step_seconds * 5, page_size=0
        )
        timer_scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=timer_adjustment)
        timer_scale.set_draw_value(False)
        timer_scale.connect('value-changed', self.on_timer_slider_changed)
        timer_scale.connect('button-press-event', self.on_timer_slider_pressed)
        timer_scale.connect('button-release-event', self.on_timer_slider_released)
        self.timer_scale = timer_scale
        countdown_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        countdown_box.pack_start(timer_scale, False, False, 0)
        timer_box.pack_start(countdown_box, False, False, 0)
        self.sched = None
        schedule_box = self._build_schedule_box()
        timer_box.pack_start(schedule_box, False, False, 0)
        self.countdown_box, self.schedule_box = countdown_box, schedule_box

        self.timer_box = timer_box
        content_overlay.add_overlay(timer_box)
        return header, countdown_box, schedule_box

    def _add_timer_status(self, content_overlay):
        # the readout that stands in for the slide while it is closed: what is counting,
        # one per line, right-aligned in the bottom-right corner above the footer
        status_label = Gtk.Label()
        status_label.set_xalign(1)
        status_label.set_justify(Gtk.Justification.RIGHT)
        status_label.show()
        status_box = Gtk.EventBox()  # an event box so a missed countdown can be clicked away
        status_box.get_style_context().add_class('timer-status')
        status_box.add(status_label)
        status_box.connect('button-press-event', self.on_timer_status_clicked)
        status_box.set_halign(Gtk.Align.END)
        status_box.set_valign(Gtk.Align.END)
        status_box.set_margin_end(10)
        status_box.set_margin_bottom(6)
        status_box.set_no_show_all(True)
        content_overlay.add_overlay(status_box)
        content_overlay.set_overlay_pass_through(status_box, True)  # clicks reach the list underneath
        self.timer_status_box, self.timer_status_label = status_box, status_label
        self.timer_overlay = content_overlay
        self._timer_status_text = None

    def _build_footer(self):
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        footer.set_margin_start(6)
        footer.set_margin_end(6)
        footer.set_margin_top(4)
        footer.set_margin_bottom(4)
        launch_btn = Gtk.Button(label='Launch')
        launch_btn.set_tooltip_text('Run one of your [launcher] commands')
        launch_btn.connect('clicked', self.on_launcher_button_clicked)
        footer.pack_start(launch_btn, True, True, 0)
        timer_toggle_btn = Gtk.Button(label='Timer')
        timer_toggle_btn.set_tooltip_text('Show/hide countdown timer')
        timer_toggle_btn.connect('clicked', self.on_timer_toggle_clicked)
        footer.pack_start(timer_toggle_btn, True, True, 0)
        edit_btn = Gtk.Button(label='Edit config')
        edit_btn.connect('clicked', lambda *_a: edit_file_externally(CONFIG_FILE))
        footer.pack_start(edit_btn, True, True, 0)
        refresh_btn = Gtk.Button(label='Refresh')
        refresh_btn.connect('clicked', lambda *_a: (
            self.start_check_thread(force=True), self.start_twitch_check(), self.start_library_check()
        ))
        footer.pack_start(refresh_btn, True, True, 0)
        mark_all_btn = Gtk.Button(label='Mark all read')
        mark_all_btn.connect('clicked', self.on_mark_all_read)
        footer.pack_start(mark_all_btn, True, True, 0)
        quit_btn = Gtk.Button(label='Quit')
        quit_btn.connect('clicked', lambda *_a: Gtk.main_quit())
        footer.pack_start(quit_btn, True, True, 0)
        return footer

    def _media_tab_open(self):
        """True while the Media accordion is expanded: the popup does not close itself under it, even with every
        news item read. The popup is rebuilt closed each time it is opened, so this is the person's own opening."""
        revealer = getattr(self, 'media_accordion_revealer', None)
        return bool(revealer is not None and revealer.get_reveal_child())

    def on_popup_key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            accordion = getattr(self, '_media_accordion', None)
            if accordion is not None and accordion.take_escape() is True:  # the search box of Find, being typed in, is cleared first
                return True
            widget.hide()
        return False

    def toggle_popup(self, *_args):
        if self.popup and self.popup.get_visible():
            self.popup.hide()
            return
        self.show_popup()

    def show_popup(self, auto=False):
        if auto and is_fullscreen_active():
            return  # don't interrupt a fullscreen video/game/presentation
        if auto and self.popup is not None and self.popup.get_visible():
            self.refresh_list(keep_open=True)  # already open: update in place, keeping scroll position and any open Launch list
            return
        self._cancel_timer_slide_close()  # a close meant for the slide of the popup being replaced
        if self.popup is not None:
            for name in ('_media_accordion', '_podcast_accordion', '_music_accordion'):
                accordion = getattr(self, name, None)
                if accordion is not None:
                    accordion.dispose()  # destroying the window alone leaves their rows alive (a leak of megabytes per rebuild)
            self.popup.destroy()
            self.popup = None
            self.timer_scale = None
            self.timer_label = None
            self.timer_box = None
            self.offline_banner = self.offline_banner_label = self.reset_btn = None
            self.countdown_box = self.schedule_box = self.sched = None
            self.list_spacer = self.schedule_banner = self.schedule_banner_label = None
            self.mode_buttons = {}
        self.weather_view = 'today'
        self.orphans_expanded = False
        self._close_waits = False
        if not auto:  # the orphaned-packages list is cheap to refresh and must be current before anyone removes from it
            threading.Thread(target=self.check_orphans_if_due, kwargs={'force': True}, daemon=True).start()
        self._popup_self_opened = auto
        self.build_popup_window()
        self._update_scroller_max_height()
        self.refresh_list()
        self._fit_popup_width()
        self.position_popup()
        self.popup.show_all()
        self.popup.present()
        self.popup.grab_focus()
        self._listen_for_down()

    def _fit_popup_width(self):
        """Sizes the popup to WINDOW_WIDTH, or wider when the weather bar needs it:
        the 5-day forecast with two-digit temperatures is wider than the default,
        and a window wider than its default grows past the screen's right edge,
        cutting the last value, the arrow and the footer's last button. Both views
        are measured on the real widgets, so the width does not depend on which is
        showing and switching views never resizes the window (the arrow stays put).
        position_popup places the window by this width. True when it changed."""
        showing = self.weather_view
        needed = WINDOW_WIDTH
        for view in ('today', 'forecast'):
            self.weather_view = view
            self.rebuild_weather_bar()
            needed = max(needed, self.weather_box.get_preferred_width()[0])
        self.weather_view = showing
        self.rebuild_weather_bar()
        changed = needed != self.popup_width
        self.popup_width = needed
        self.popup.set_default_size(needed, -1)
        return changed

    def _refit_open_popup(self):
        """New weather values can need a different width: resize an open popup
        and put its right edge back against the screen's."""
        if self.popup is None or not self.popup.get_visible():
            return
        if self._fit_popup_width():
            self.popup.resize(self.popup_width, self.popup.get_size()[1])
            self.position_popup()

    def position_popup(self):
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        geo = monitor.get_geometry()

        x = geo.x + geo.width - min(self.popup_width, geo.width)  # flush against the right edge

        y = geo.y + 2  # flush against the top, as a fallback
        try:
            ok, _screen, area, _orientation = self.status_icon.get_geometry()
            if ok and area is not None:
                y = area.y + area.height + 4  # 4px below the panel/tray icon
        except Exception:
            pass

        self.popup.move(max(x, 0), max(y, 0))

    def _apply_breaking_state(self):
        # a missed countdown pulses in step with the breaking items
        for widget in (self.timer_status_box, self.timer_label):
            if widget is not None and self.timer_missed_boot is not None:
                context = widget.get_style_context()
                (context.add_class if self._breaking_on else context.remove_class)('missed-on')
        for row in self._breaking_rows:
            context = row.get_style_context()
            if self._breaking_on:
                context.add_class('breaking-on')
            else:
                context.remove_class('breaking-on')

    def _breaking_pulse_tick(self):
        """Pulses highlighted news rows -- only while the popup is showing."""
        if (self._breaking_rows or self.timer_missed_boot is not None) and self.popup and self.popup.get_visible():
            self._breaking_on = not self._breaking_on
            self._apply_breaking_state()
        return True

    def refresh_list(self, keep_open=False):
        """Rebuilds the list. With nothing to show a visible popup closes itself,
        unless keep_open is set (refreshes the person did not ask for, such as a
        finished orphan scan), an orphan removal is showing its result or the Media
        tab is open."""
        self._breaking_rows = []
        self._highlight_words = load_highlight_words()
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        with self.lock:
            unread = list(self.state.get('unread', []))
            available = list(self.state.get('available_updates', []))
            orphans = list(self.state.get('orphans', []))
            read_later = list(self.state.get('read_later', []))
            live_channels = list(self.state.get('live_channels', []))
            live_youtube_channels = list(self.state.get('live_youtube_channels', []))

        feeds = load_feeds()
        feeds_map = {url: (custom_name or url) for url, custom_name, _interval in feeds}
        # orphaned packages never keep the popup open or fill it on their own: they are
        # shown below whatever else there is, and when the popup is opened by hand
        show_orphans = load_orphan_nudge() and bool(orphans or self.orphan_status)

        any_live = bool(live_channels or live_youtube_channels)
        media_urls = self.library_watch_keys()
        podcast_urls = self.podcast_source_urls() or bool(self.podcast_notice())  # the notice fills a popup opened by hand too
        discovery_urls = self.library_discovery_urls()
        track_count = self.library_track_count()
        # Only news and package updates keep a popup open. Live channels, media, podcasts and the Discover and Track
        # lists fill a popup that was opened by hand, but with nothing else left an open popup closes.
        others = bool(any_live or media_urls or podcast_urls or discovery_urls or track_count)
        truly_empty = not unread and not available and not others
        only_others = not unread and not available and others
        popup_already_visible = bool(self.popup and self.popup.get_visible())
        should_hide = truly_empty or (only_others and popup_already_visible)
        # The accordions are refreshed whether or not the list collapses: a popup kept open by a click in one
        # of them (or by a status) must show their rows.
        self._refresh_media_accordions()
        close_popup = (should_hide and not keep_open and not self.orphan_status and not self.update_summary
                       and not self._media_tab_open())
        # a popup that would have closed but for the open Movies list closes when that list is collapsed
        if not should_hide:
            self._close_waits = False
        elif popup_already_visible and not keep_open and self._media_tab_open():
            self._close_waits = True

        if should_hide:
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            lbl = Gtk.Label(label='No unread items')
            lbl.set_margin_top(8)
            lbl.set_margin_bottom(8)
            row.add(lbl)
            self.listbox.add(row)
            if read_later:  # saved items are listed even when nothing is unread
                self.add_read_later_rows(read_later)
            if self.update_summary:
                self.add_update_summary_rows()
            if show_orphans:
                self.add_orphan_rows(orphans, is_first=False)
            if self.popup and close_popup:
                self.popup.hide()
        else:
            is_first_section = True

            if any_live:
                self.listbox.add(self.build_header_row(
                    '__live__', 'Live now', is_first=is_first_section, clickable=False
                ))
                is_first_section = False
                for entry in live_channels:
                    self.listbox.add(self.build_twitch_row(entry))
                for entry in live_youtube_channels:
                    self.listbox.add(self.build_youtube_row(entry))

            # Media and podcasts are in their accordions (refreshed above), not in the main list

            if unread:
                shown = unread[:MAX_LIST_ITEMS]
                for i, (feed_url, entries) in enumerate(group_unread_by_feed(shown, [url for url, _name, _interval in feeds])):
                    feed_name = feeds_map.get(feed_url, feed_url)
                    self.listbox.add(self.build_header_row(
                        feed_url, feed_name, is_first=(is_first_section and i == 0)
                    ))
                    # Sort entries: live updates first, then by original order (newest first)
                    entries = sorted(entries, key=lambda e: (not e.get('live', False),))
                    for entry in entries:
                        self.listbox.add(self.build_row(entry))
                is_first_section = False

                if len(unread) > MAX_LIST_ITEMS:
                    row = Gtk.ListBoxRow()
                    row.set_selectable(False)
                    row.set_activatable(False)
                    lbl = Gtk.Label(label=f"... and {len(unread) - MAX_LIST_ITEMS} more")
                    row.add(lbl)
                    self.listbox.add(row)

            if read_later:
                self.add_read_later_rows(read_later, is_first=is_first_section)
                is_first_section = False

            if available:
                self.listbox.add(self.build_header_row(
                    '__updates__', 'Updates available',
                    is_first=is_first_section, clickable=False, install_all=True
                ))
                is_first_section = False
                for entry in available[:MAX_LIST_ITEMS]:
                    self.listbox.add(self.build_info_row(entry))
                if len(available) > MAX_LIST_ITEMS:
                    row = Gtk.ListBoxRow()
                    row.set_selectable(False)
                    row.set_activatable(False)
                    lbl = Gtk.Label(label=f"... and {len(available) - MAX_LIST_ITEMS} more")
                    row.add(lbl)
                    self.listbox.add(row)
            if self.update_summary:
                self.add_update_summary_rows(is_first=is_first_section)
                is_first_section = False
            if show_orphans:
                self.add_orphan_rows(orphans, is_first=is_first_section)
        self.listbox.show_all()
        if getattr(self, '_popup_keys', None) is not None:
            self.mark_key_row()
        if getattr(self, '_popup_self_opened', False):
            self._listen_for_down()  # unread news may have come, or the last of it gone
        self.load_pictures_ahead()  # rows that moved up into the list

    def add_read_later_rows(self, read_later, is_first=False):
        """The Read later list: saved items, newest first, under their own header. Neither
        it nor its length keeps the popup open or counts in the badge."""
        self.listbox.add(self.build_header_row(
            '__readlater__', f'Read later ({len(read_later)})', is_first=is_first, clickable=False, readlater=True))
        for entry in read_later[:MAX_LIST_ITEMS]:
            self.listbox.add(self.build_row(entry, saved=True))
        if len(read_later) > MAX_LIST_ITEMS:
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            row.add(Gtk.Label(label=f"... and {len(read_later) - MAX_LIST_ITEMS} more"))
            self.listbox.add(row)

    def add_update_summary_rows(self, is_first=False):
        """Topgrade's closing summary after Install all: a header (click it to dismiss)
        and one row per summary line, with a failed step's last output lines under it."""
        summary = self.update_summary
        verdict = 'OK' if summary['ok'] else 'FAILED'
        title = f"Topgrade · {summary['when']} · {verdict}"
        updated, not_updated = summary.get('updated', []), summary.get('not_updated', [])
        if 'updated' in summary:
            title += f" · {self._plural(len(updated), 'package')} updated" if updated else ' · no packages updated'
        row = self.build_header_row('__summary__', title, is_first=is_first, clickable=False, summary=True)
        row.set_tooltip_text('Click to dismiss')
        self.listbox.add(row)
        for line in summary['lines']:
            escaped = GLib.markup_escape_text(line)
            self.listbox.add(self._orphan_info_row(
                f'<b><span foreground="#b3261e">{escaped}</span></b>' if line.endswith(': FAILED') else escaped))
        changes = summary.get('changes')
        if changes is not None:  # one row per package or tool: name, old version -> new version
            for change in changes[:SUMMARY_MAX_NAMES]:
                self.listbox.add(self._orphan_info_row(GLib.markup_escape_text(format_change(change)), wrap=True))
            if len(changes) > SUMMARY_MAX_NAMES:
                self.listbox.add(self._orphan_info_row(f"… and {len(changes) - SUMMARY_MAX_NAMES} more"))
        elif updated:
            self.listbox.add(self._orphan_info_row(f"Updated: {self._name_list(updated)}", wrap=True))
        if not_updated:
            self.listbox.add(self._orphan_info_row(
                f'<span foreground="#b3261e">Not updated: {self._name_list(not_updated)}</span>', wrap=True))
        for line in summary['details']:
            self.listbox.add(self._orphan_info_row(f'<small>{GLib.markup_escape_text(line)}</small>', indent=28))

    @staticmethod
    def _name_list(names):
        """Package names for one wrapped line, escaped, cut after SUMMARY_MAX_NAMES."""
        shown = ', '.join(GLib.markup_escape_text(name) for name in names[:SUMMARY_MAX_NAMES])
        return shown + (f", … and {len(names) - SUMMARY_MAX_NAMES} more" if len(names) > SUMMARY_MAX_NAMES else '')

    def add_orphan_rows(self, orphans, is_first=False):
        """The orphaned-packages header and, once it has been clicked, the choices
        under it: Remove, Remove and clean the cache, Cancel, then what would go.
        They are plain list rows, so a short popup cannot clip them."""
        self.listbox.add(self.build_orphans_header(orphans, is_first=is_first))
        if not self.orphans_expanded or self.orphan_status or not orphans:
            return
        for text, action in ((f"Remove {self._plural(len(orphans), 'package')}", 'remove'),
                             ('Remove and clean the package cache', 'remove_cache'),
                             ('Cancel', 'cancel')):
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(True)
            row.orphans_action = action
            label = Gtk.Label()
            label.set_markup(f'<b>{GLib.markup_escape_text(text)}</b>' if action == 'remove' else GLib.markup_escape_text(text))
            label.set_margin_top(3)
            label.set_margin_bottom(3)
            row.add(label)
            self.listbox.add(row)
        shown = orphans[:ORPHAN_LIST_MAX_NAMES]
        for name in shown:
            self.listbox.add(self._orphan_info_row(GLib.markup_escape_text(name)))
        if len(orphans) > len(shown):
            self.listbox.add(self._orphan_info_row(f"... and {len(orphans) - len(shown)} more"))
        self.listbox.add(self._orphan_info_row('<small>To keep one: xbps-pkgdb -m manual &lt;name&gt;</small>'))

    @staticmethod
    def _plural(count, noun):
        return f"{count} {noun}{'s' if count != 1 else ''}"

    def _orphan_info_row(self, markup, indent=12, wrap=False):
        """A plain, inert text row (also used for the update summary); wrap=True lets a
        long line break at spaces instead of widening the popup."""
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        label = Gtk.Label()
        label.set_markup(markup)
        label.set_xalign(0)
        label.set_margin_start(indent)
        if wrap:
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(46)
        row.add(label)
        return row

    def build_orphans_header(self, orphans, is_first=False):
        """The "N orphaned packages" section header; clicking it opens the confirmation
        popover. While a removal runs or just finished it shows that status instead."""
        count = len(orphans)
        if self.orphan_status:
            title = f"Orphaned packages · {self.orphan_status}"
        else:
            title = f"{self._plural(count, 'orphaned package')}"
        row = self.build_header_row('__orphans__', title, is_first=is_first, clickable=False, orphans=True)
        shown = orphans[:15]
        listing = '\n'.join(shown) + (f"\n... and {count - len(shown)} more" if count > len(shown) else '')
        row.set_tooltip_text("Packages installed as dependencies that nothing needs any more. Click to review and remove them."
                             + (f"\n\n{listing}" if listing else ''))
        return row

    def build_header_row(self, feed_url, feed_name, is_first=False, clickable=True, install_all=False, orphans=False, summary=False,
                         readlater=False):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(clickable or install_all or orphans or summary or readlater)
        if orphans:
            row.orphans_header = True
        if summary:
            row.summary_header = True
        if readlater:
            row.readlater_header = True
            row.set_tooltip_text("Open all saved items as tabs")
        if install_all:
            row.install_all_header = True
            row.set_tooltip_text("Install all available updates")
        elif clickable:
            row.header_feed_url = feed_url
            row.set_tooltip_text(f"Mark all '{feed_name}' items as read (right-click: menu)")

        row.set_margin_top(4 if is_first else 20)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_start(4)
        box.set_margin_end(4)
        box.set_margin_bottom(2)

        label = Gtk.Label()
        label.set_markup(f'<span size="larger" weight="bold">{GLib.markup_escape_text(feed_name)}</span>')
        label.set_xalign(0.5)
        label.set_halign(Gtk.Align.CENTER)
        box.pack_start(label, False, False, 0)

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_hexpand(True)
        box.pack_start(sep, False, False, 0)

        row.add(box)
        return row

    def build_info_row(self, entry):
        """Informational row: no mark-as-read button, no click action; the window
        beside the popup says what the update brings (ui/reader.py).
        Used for 'Updates available' entries — install is only ever triggered
        via the section header (install all), never per-row."""
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        box.set_margin_start(3)
        box.set_margin_end(3)
        box.set_margin_top(0)
        box.set_margin_bottom(0)

        status = self.install_status.get(entry.get('pkgname'))
        if status:
            status_label = Gtk.Label()
            status_label.set_markup(
                f'<span foreground="#2b5fad"><i>{GLib.markup_escape_text(status)}</i></span>'
            )
            box.pack_start(status_label, False, False, 0)

        label, _truncated = _title_label(entry['title'])  # the whole title is in the window beside the popup
        box.pack_start(label, True, True, 0)
        row.add(box)
        row.package_item = entry  # not news_item: the keyboard and the right click act on those
        return row

    def build_row(self, entry, saved=False):
        """A news item row. In front is the button that saves it for later; on a row of
        the Read later list (saved=True) it removes the item from that list instead."""
        row = Gtk.ListBoxRow()
        if saved:
            row.readlater_id = entry['id']
        else:
            row.entry_id = entry['id']
            row.feed_url = entry.get('feed_url')  # so that its header can go with the last of its items
        row.link = entry['link']
        row.news_item = entry  # what the window beside the popup shows (ui/reader.py)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        box.set_margin_start(3)
        box.set_margin_end(3)
        box.set_margin_top(0)
        box.set_margin_bottom(0)

        front_btn = Gtk.Button()
        front_btn.set_relief(Gtk.ReliefStyle.NONE)
        icons, tip, callback = ((REMOVE_ICONS, 'Remove from Read later', self.on_read_later_remove_clicked) if saved
                                else (SAVE_ICONS, 'Save for later', self.on_save_clicked))
        front_btn.add(Gtk.Image.new_from_icon_name(_available_icon(icons), Gtk.IconSize.MENU))
        front_btn.set_tooltip_text(tip)
        front_btn.connect('clicked', callback, entry['id'])
        box.pack_start(front_btn, False, False, 0)

        # LIVE badge for updated articles
        if entry.get('live'):
            live_label = Gtk.Label(label=' 🔴 LIVE')
            live_label.get_style_context().add_class('live-badge')
            box.pack_start(live_label, False, False, 0)

        full_title = entry['title']
        label, _truncated = _title_label(full_title)  # the whole title is in the window beside the popup
        if not saved and item_is_highlighted(entry, self._highlight_words):
            self._breaking_rows.append(row)
            self._apply_breaking_state()

        box.pack_start(label, True, True, 0)
        row.add(box)
        return row

    def on_empty_area_button_press(self, _widget, event):
        if event.button == 3 and self.popup:  # right-click on empty space: close
            self.popup.hide()
            return True
        return False

    def on_listbox_button_press(self, listbox, event):
        if event.button == 3:  # right-click
            row = listbox.get_row_at_y(int(event.y))
            if row is not None and hasattr(row, 'header_feed_url'):
                self._show_feed_menu(row, event)
                return True
            if row is not None and hasattr(row, 'entry_id'):
                self._remove_unread_row(row, row.entry_id)  # fast remove without full rebuild
                return True
            if row is not None and hasattr(row, 'readlater_id'):
                self.on_read_later_remove_clicked(None, row.readlater_id)  # off the Read later list without opening
                return True
            if row is None:
                if self.popup:
                    self.popup.hide()  # empty space below the last item — close the popup
                return True
        return False

    def _media_accordions(self):
        return [accordion for accordion in (getattr(self, name, None) for name in ('_media_accordion', '_podcast_accordion', '_music_accordion'))
                if accordion is not None]

    def _pack_accordions(self, outer):
        """Packs the lists of the three accordions and, above them, the row of their headers, at the bottom of `outer`."""
        for revealer in (self.media_accordion_revealer, self.podcast_accordion_revealer, self.music_accordion_revealer):
            outer.pack_end(revealer, False, False, 0)  # one is open at a time, so they take the same place
        outer.pack_end(self._build_accordion_row(), False, False, 0)

    def _build_accordion_row(self):
        """The headers of Movies, Podcasts and Music on one line, like the tabs inside Movies: they share the width equally,
        and a header that is not shown (no podcast with something new, no music) leaves the width to the others."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        row.set_homogeneous(True)
        for header in (self.media_accordion_header, self.podcast_accordion_header, self.music_accordion_header):
            row.pack_start(header, True, True, 0)
        return row

    def _link_accordions(self):
        """Makes the Media, Podcasts and Music accordions one accordion: one is open at a time, and opening one collapses the
        one that was open. It is the revealers that are watched, so an accordion opened by code does the same as a click."""
        for accordion in self._media_accordions():
            accordion.revealer.connect('notify::reveal-child', self._on_accordion_revealed)
            accordion.revealer.connect('notify::child-revealed', self._fit_popup_height)  # told when the slide has ended

    def _on_accordion_revealed(self, revealer, _pspec):
        opened = revealer.get_reveal_child()
        for accordion in self._media_accordions():
            if accordion.revealer is revealer:
                _mark_header_open(accordion.header_button, opened)  # the header of the open list is the selected tab
            elif opened:
                accordion.collapse()
        if (not opened and getattr(self, '_close_waits', False) and self.popup
                and not any(a.revealer.get_reveal_child() for a in self._media_accordions())):
            self._close_waits = False
            if not self.orphan_status and not self.update_summary:
                self.popup.hide()

    def _fit_popup_height(self, *_args):
        """A window grows for a list that is opened but does not shrink by itself when it is closed: once the slide that
        closed the last one has ended, the popup is given the height its content asks for. Not while one is open: its
        content asks for more than the screen holds when the list above is long."""
        if self.popup and self.popup.get_visible() and not any(a.revealer.get_reveal_child() for a in self._media_accordions()):
            content = self.popup.get_child()
            self.popup.resize(self.popup_width, content.get_preferred_height_for_width(self.popup_width)[1])

    def _refresh_media_accordions(self):
        """Rebuilds the rows of the Media, Podcasts and Music accordions (the Podcasts one appears or goes away)."""
        for name in ('_media_accordion', '_podcast_accordion', '_music_accordion'):
            accordion = getattr(self, name, None)
            if accordion is not None:
                accordion.refresh()

    def _media_rows_removed(self, _gone):
        """Brings the popup in line with rows that were taken off its accordions. With unread items or updates showing the
        list is rebuilt as usual. Without them a rebuild would replace the media with 'No unread items' (media never fill
        a popup that is showing), so only the accordions are rebuilt, and the list when nothing is left in it at all."""
        if not self.popup:
            return False
        with self.lock:
            others = bool(self.state.get('unread') or self.state.get('available_updates'))
        if others:
            self.refresh_list(keep_open=True)  # which rebuilds the accordions too
            return False
        self._refresh_media_accordions()
        if not self.listbox.get_children():
            self.refresh_list(keep_open=True)  # nothing left at all: say so
        return False

    def _show_row_menu(self, row, event, content):
        """A popover on a row of a media list, holding what `content(popover)` builds."""
        popover = Gtk.Popover.new(row)
        allocation = row.get_allocation()
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = max(int(event.x) - allocation.x, 0), 0, 1, allocation.height
        popover.set_pointing_to(rect)
        position, max_height = self._feed_menu_room(row)
        popover.set_position(position)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(max_height)
        scroller.add(content(popover))
        popover.add(scroller)
        popover.connect('closed', self.on_launcher_closed)
        scroller.show_all()
        popover.popup()

    def _remove_unread_row(self, row, item_id):
        """Fast path: removes a single unread row (and its feed's header when it was the feed's last item)
        from the listbox and the state, without a full rebuild."""
        self._note_undo('unread', item_id)
        self._remove_unread(item_id)
        feed_url = getattr(row, 'feed_url', None)
        self.listbox.remove(row)
        if feed_url is not None:
            rows = self.listbox.get_children()
            if not any(getattr(r, 'feed_url', None) == feed_url for r in rows if hasattr(r, 'entry_id')):
                for header in rows:
                    if getattr(header, 'header_feed_url', None) == feed_url:
                        self.listbox.remove(header)  # a header with nothing under it says nothing
                        break
        self.update_icon()
        listed = any(hasattr(r, 'entry_id') for r in self.listbox.get_children())
        if not listed and self.popup and self.popup.get_visible():
            # the last news row listed: those past MAX_LIST_ITEMS come up (and are marked); with none left the popup
            # closes, as after reading one, unless updates or a status need it
            self.refresh_list()
        elif getattr(self, '_popup_keys', None) is not None:
            self.mark_key_row()

    def on_row_activated(self, _listbox, row):
        if getattr(row, 'summary_header', False):
            self._clear_update_summary()  # dismissed; works offline like the orphan rows
            return
        if getattr(row, 'orphans_header', False):  # these work offline: nothing here needs the network
            if self.active_installs == 0 and not self.orphan_status:
                self.orphans_expanded = not self.orphans_expanded
                self.refresh_list(keep_open=True)
            return
        action = getattr(row, 'orphans_action', None)
        if action:
            self.orphans_expanded = False
            if action == 'cancel':
                self.refresh_list(keep_open=True)
            else:
                self.remove_orphans(clean_cache=(action == 'remove_cache'))
            return
        if not self.online and (getattr(row, 'install_all_header', False) or getattr(row, 'readlater_header', False)
                                or hasattr(row, 'header_feed_url') or hasattr(row, 'entry_id') or hasattr(row, 'readlater_id')
                                or hasattr(row, 'twitch_channel') or hasattr(row, 'youtube_channel')):
            return  # offline: news, feed headers, "install all" and live channels do nothing
        if getattr(row, 'install_all_header', False):
            self.install_all_updates()
            return
        if getattr(row, 'readlater_header', False):
            self.open_all_read_later()
            return
        if hasattr(row, 'header_feed_url'):
            self.mark_feed_read(row.header_feed_url)
            return
        if hasattr(row, 'twitch_channel'):
            if self.popup:
                self.popup.hide()
            open_twitch_stream(row.twitch_channel, getattr(row, 'twitch_quality', 'best'),
                               title=getattr(row, 'live_title', None), name=getattr(row, 'live_name', None))
            return
        if hasattr(row, 'youtube_channel'):
            if self.popup:
                self.popup.hide()
            open_youtube_stream(row.youtube_channel, getattr(row, 'youtube_quality', 'best'),
                                title=getattr(row, 'live_title', None), name=getattr(row, 'live_name', None))
            return
        item = getattr(row, 'news_item', None)
        package = item if item and package_commit(item) else None  # may open a homepage instead (ui/reader.py)
        if hasattr(row, 'readlater_id'):
            if package:
                self.remove_read_later(row.readlater_id)
                self.open_package_page(package)
            else:
                self.open_read_later(row.readlater_id, row.link)
            return
        if not hasattr(row, 'entry_id'):
            return
        item_id, link = row.entry_id, row.link
        self._remove_unread(item_id)
        if package:
            self.open_package_page(package)
        elif link:
            open_link(link)
        self.update_icon()
        self.refresh_list()
