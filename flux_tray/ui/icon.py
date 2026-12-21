"""Tray icon drawing and badge state."""

import math

from ..gi_env import Gdk, cairo
from ..weather import alerts_tooltip


ALERT_BADGE_COLORS = {
    'yellow': (0.90, 0.75, 0.0, 1),
    'orange': (0.90, 0.45, 0.0, 1),
    'red': (0.90, 0.05, 0.05, 1),
}


# The tray icon draws the degree sign as a small stroked ring (a text glyph
# would be too tiny/blurry at 24px and would eat into the digits' width).
TEMP_RING_RADIUS = 1.0


TEMP_RING_LINE_WIDTH = 1.0


TEMP_RING_GAP = 0.4


TEMP_RING_RESERVE = TEMP_RING_GAP + 2 * TEMP_RING_RADIUS + TEMP_RING_LINE_WIDTH


def _fit_temperature_font(ctx, text, size, padding=1, max_font=20, min_font=10):
    """Sets the bold font of the current-temperature digits: the largest from max_font down
    whose `text` fits the width `size` leaves after `padding` and the degree ring."""
    ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    max_width = size - 2 * padding - TEMP_RING_RESERVE
    font_size = max_font
    while font_size > min_font:
        ctx.set_font_size(font_size)
        if ctx.text_extents(text)[4] <= max_width:
            break
        font_size -= 1


def temp_icon_layout(size, text_width, text_height):
    """Horizontal start of the digits and centre of the degree ring so that
    digits + ring are centred together in a `size`-px icon, ring top level
    with the digits' top. Returns (digits_left, ring_cx, ring_cy)."""
    total = text_width + TEMP_RING_RESERVE
    digits_left = (size - total) / 2
    ring_outer = 2 * TEMP_RING_RADIUS + TEMP_RING_LINE_WIDTH
    ring_cx = digits_left + text_width + TEMP_RING_GAP + ring_outer / 2
    ring_cy = max(size / 2 - text_height / 2 + ring_outer / 2, ring_outer / 2)
    return digits_left, ring_cx, ring_cy


class IconMixin:
    _tray_tooltip_text = None  # the text the tray icon's tooltip has now

    def update_icon(self):
        count = self.total_badge_count()
        self.status_icon.set_from_pixbuf(self.render_icon(count))
        self._tray_tooltip_text = self.tray_tooltip(count)
        self.status_icon.set_tooltip_text(self._tray_tooltip_text)
        return False

    def update_tray_tooltip(self):
        """Sets the tooltip alone, when the text changed: the song that plays came or went, the icon is not drawn again."""
        icon = getattr(self, 'status_icon', None)
        if icon is None:
            return
        text = self.tray_tooltip(self.total_badge_count())
        if text != self._tray_tooltip_text:
            self._tray_tooltip_text = text
            icon.set_tooltip_text(text)

    def tray_tooltip(self, count):
        """The first of a scheduled action, an alert, the weather or the unread count, with the song that plays above it."""
        if self.schedule_warning:
            tooltip = (f"{self.schedule_warning['action']} in {self.schedule_warning['left']} s "
                       "\u2014 open the popup to cancel or snooze")
        elif self.has_active_alerts():
            tooltip = alerts_tooltip(self.active_alerts)  # the full MeteoAlarm text (the summary has the details)
        elif self._should_show_weather_icon(count):
            tooltip = self.format_weather_tooltip_text()
        elif self.has_pkg_update():
            tooltip = f"{count} unread — package update available"
        elif count:
            tooltip = f"{count} unread"
        else:
            tooltip = "No unread items"
        song = self.music_tray_tip()
        return f"{song}\n{tooltip}" if song else tooltip

    def total_badge_count(self):
        # Live channels intentionally excluded — they show in the popup list
        # and still trigger the sound/auto-popup notification, but shouldn't
        # affect the tray icon's badge number or color.
        with self.lock:
            return (
                len(self.state.get('unread', []))
                + len(self.state.get('available_updates', []))
            )

    def has_anything_to_show(self):
        with self.lock:
            return (
                bool(self.state.get('unread'))
                or bool(self.state.get('available_updates'))
                or bool(self.state.get('live_channels'))
                or bool(self.state.get('live_youtube_channels'))
            )

    def has_pkg_update(self):
        with self.lock:
            return bool(self.state.get('available_updates'))

    def render_icon(self, count):
        size = 24
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        ctx = cairo.Context(surface)

        if self.schedule_warning is not None and self._schedule_flash_on:
            # pending scheduled action: flash a red "!" every other second
            ctx.set_source_rgba(0.82, 0.12, 0.12, 1)
            ctx.arc(size / 2, size / 2, size / 2 - 1, 0, 2 * 3.14159265)
            ctx.fill()
            ctx.set_source_rgba(1, 1, 1, 1)
            ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(18)
            xb, yb, w, h, _dx, _dy = ctx.text_extents('!')
            ctx.move_to(size / 2 - w / 2 - xb, size / 2 - h / 2 - yb)
            ctx.show_text('!')
            surface.flush()
            return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)

        worst_alert_color = self._worst_alert_color()
        # an alert with nothing unread and nothing to update: the temperature alone,
        # in the alert's colour (the colour the disc with the count takes too)
        alert_temperature = bool(count == 0 and worst_alert_color and self._current_temperature() is not None)

        if self._should_show_weather_icon(count):
            # plain weather icon (no alert): white temperature
            ctx.set_source_rgba(1, 1, 1, 1)
            self._draw_temperature(ctx, size)
        elif alert_temperature:
            ctx.set_source_rgba(*ALERT_BADGE_COLORS[worst_alert_color])
            self._draw_temperature(ctx, size)
        else:
            if worst_alert_color:
                ctx.set_source_rgba(*ALERT_BADGE_COLORS[worst_alert_color])   # the worst alert's colour
            elif self.has_pkg_update():
                ctx.set_source_rgba(0.82, 0.18, 0.18, 1)   # red: update available
            else:
                ctx.set_source_rgba(0.20, 0.65, 0.30, 1)   # green: unread news / live channel, or nothing and no weather yet
            ctx.arc(size / 2, size / 2, size / 2 - 1, 0, 2 * 3.14159265)
            ctx.fill()

            ctx.set_source_rgba(1, 1, 1, 1)
            text = str(count) if count < 100 else '99+'
            ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(12 if len(text) <= 2 else 8)
            xb, yb, w, h = ctx.text_extents(text)[:4]
            ctx.move_to(size / 2 - w / 2 - xb, size / 2 - h / 2 - yb)
            ctx.show_text(text)

        surface.flush()
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)

    def _current_temperature(self):
        return self.weather_data.get('temp') if self.weather_data else None

    def _draw_temperature(self, ctx, size, padding=1, max_font=20, min_font=10):
        """Draws the current temperature in the current colour, the digits and
        the small degree ring centred together; the font shrinks from max_font
        until the digits fit the width left by `padding` and the ring."""
        temp_text = f"{self.weather_data['temp']:.0f}"
        _fit_temperature_font(ctx, temp_text, size, padding, max_font, min_font)

        xb, yb, tw, th, _dx, _dy = ctx.text_extents(temp_text)
        digits_left, ring_cx, ring_cy = temp_icon_layout(size, tw, th)
        ctx.move_to(digits_left - xb, size / 2 - th / 2 - yb)
        ctx.show_text(temp_text)
        ctx.set_line_width(TEMP_RING_LINE_WIDTH)
        ctx.new_sub_path()
        # snap the centre to a pixel centre so the tiny ring is drawn
        # crisp (full-intensity pixels) instead of a blurry grey dot
        ctx.arc(math.floor(ring_cx) + 0.5, math.floor(ring_cy) + 0.5,
                TEMP_RING_RADIUS, 0, 2 * 3.14159265)
        ctx.stroke()
