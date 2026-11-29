"""Weather bar, alerts and their pulsing."""

import threading
from datetime import date, timedelta

from ..gi_env import GLib, Gdk, Gtk, Pango, cairo
from ..config import (
    _disable_weather_alerts,
    _update_weather_region_cache,
    load_weather_refresh_interval,
    load_weather_settings,
)
from ..constants import WEATHER_GLYPH_COLOR
from ..network import run_when_online
from ..weather import (
    FORECAST_DAYS,
    alerts_tooltip,
    fetch_meteoalarm_alerts,
    fetch_weather,
    forecast_alerts_by_day,
    glyph_rise_units,
    mono_glyph_markup,
    reverse_geocode_region,
    weather_code_glyph,
    weather_row_pad,
    worst_severity,
)


# ISO 3166-1 alpha-2 codes of the countries MeteoAlarm publishes feeds for.
# Anywhere else (reverse-geocoded country_code not in here) alerts are
# switched off in config.conf, since there's no feed to poll.
METEOALARM_COUNTRY_CODES = frozenset({
    'AT', 'BA', 'BE', 'BG', 'CH', 'CY', 'CZ', 'DE', 'DK', 'EE', 'ES', 'FI',
    'FR', 'GB', 'GR', 'HR', 'HU', 'IE', 'IL', 'IS', 'IT', 'LT', 'LU', 'LV',
    'MD', 'ME', 'MK', 'MT', 'NL', 'NO', 'PL', 'PT', 'RO', 'RS', 'SE', 'SI',
    'SK', 'UA',
})


WEATHER_BULLET_MARKUP = '<span size="large"><b>·</b></span>'  # between weather-bar values


ALERT_SEVERITY_RANK = {'yellow': 1, 'orange': 2, 'red': 3}


# (bright, dim) hex pairs for weather-bar text/glyph coloring, and (bright, dim)
# RGBA tuples for the tray badge, per awareness color.
ALERT_TEXT_COLORS = {
    'yellow': ('#c9a600', '#6b5800'),
    'orange': ('#d97300', '#6b3900'),
    'red': ('#cc0000', '#7a1414'),
}


def severity_button_css():
    """Style rules for a button of class `severity-alert-<colour>`: the severity colour as its
    background (the theme's gradient is switched off), text that reads on it, and a little
    lighter and darker for hover and press. The text is the button's label, a widget of
    its own that the popup's `.weather-bar label` rule colours, so the rule says
    `label` too and, being more specific, wins."""
    rules = []
    for name, (bright, _dim) in ALERT_TEXT_COLORS.items():
        text = '#000000' if name == 'yellow' else '#ffffff'
        rules += [f'button.severity-alert-{name} {{ background-image: none; background-color: {bright}; color: {text}; }}',
                  f'button.severity-alert-{name} label {{ color: {text}; }}',
                  f'button.severity-alert-{name}:hover {{ background-image: none; background-color: shade({bright}, 1.15); }}',
                  f'button.severity-alert-{name}:active {{ background-image: none; background-color: shade({bright}, 0.85); }}']
    return ' '.join(rules)


_severity_styles_installed = []  # [True] once the stylesheet above is on the screen


def _paint_button(button, color_name):
    """Gives this one button the severity colour (a class the screen-wide rules above act on)."""
    if not _severity_styles_installed:
        provider = Gtk.CssProvider()
        provider.load_from_data(severity_button_css().encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _severity_styles_installed.append(True)
    button.get_style_context().add_class(f'severity-alert-{color_name}')


def one_decimal(value):
    """`value` with one decimal, '-0.0' never: a temperature of -0.04 reads 0.0."""
    text = f"{value:.1f}"
    return '0.0' if text == '-0.0' else text


class AlertSegment(str):
    """The markup of a forecast day that has an alert and no rain glyph, which also carries what its
    warning triangle shows: the severity colour's name and the text of the day's alerts."""

    def __new__(cls, markup, alert_color, alert_text):
        segment = super().__new__(cls, markup)
        segment.alert_color, segment.alert_text = alert_color, alert_text
        return segment


ALERT_TRIANGLE_SPACING = 4  # px between the warning triangle and the day's temperatures
ALERT_TRIANGLE_ASPECT = 1.15  # width over height: about an equilateral triangle
DIGIT_MARKUP = '<span size="large"><b>0</b></span>'  # a digit as the weather bar sets them: what the triangle is sized against


def _hex_rgb(hexcolor):
    """'#c9a600' as the (r, g, b) floats of 0 to 1 that cairo takes."""
    return tuple(int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _draw_alert_triangle(area, cr, color_name):
    """A solid triangle in the severity colour with a white exclamation mark; its corners are rounded
    by stroking the outline in the fill colour."""
    w, h = area.get_allocated_width(), area.get_allocated_height()
    line = max(1.5, h * 0.12)
    cr.set_source_rgb(*_hex_rgb(ALERT_TEXT_COLORS[color_name][0]))
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_width(line)
    cr.move_to(w / 2, line / 2)
    cr.line_to(w - line / 2, h - line / 2)
    cr.line_to(line / 2, h - line / 2)
    cr.close_path()
    cr.fill_preserve()
    cr.stroke()
    cr.set_source_rgb(1, 1, 1)
    bar = max(1.6, w * 0.13)
    cr.rectangle((w - bar) / 2, h * 0.38, bar, h * 0.28)
    cr.fill()
    cr.arc(w / 2, h * 0.81, max(1.0, w * 0.075), 0, 2 * 3.141592653589793)
    cr.fill()
    return False


def _alert_triangle(color_name, tooltip, size):
    """The warning triangle of a forecast day, `size` px high, with the alerts' text as its tooltip."""
    area = Gtk.DrawingArea()
    area.set_size_request(round(size * ALERT_TRIANGLE_ASPECT), size)
    area.set_tooltip_text(tooltip)
    area.connect('draw', _draw_alert_triangle, color_name)
    return area


def _label_with_alert_triangle(label, segment):
    """`label` with its day's warning triangle in front of it, the pair centred where the label alone
    would be. The triangle stands on the label's text baseline and is as high as the ink of a digit
    (its point is narrow, so it looks a little smaller), so it does not rise above the temperatures."""
    layout = label.get_layout()
    text_height = layout.get_pixel_size()[1]
    descent = text_height - round(layout.get_baseline() / Pango.SCALE)
    digit = label.create_pango_layout('')
    digit.set_markup(DIGIT_MARKUP, -1)
    digit_height = digit.get_pixel_extents()[0].height  # the ink of a digit, not the line it stands in
    triangle = _alert_triangle(segment.alert_color, segment.alert_text, digit_height)
    triangle.set_valign(Gtk.Align.END)
    triangle.set_margin_bottom(descent)
    label.set_hexpand(False)
    pair = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=ALERT_TRIANGLE_SPACING)
    pair.set_halign(Gtk.Align.CENTER)
    pair.set_valign(Gtk.Align.BASELINE)
    pair.pack_start(triangle, False, False, 0)
    pair.pack_start(label, False, False, 0)
    return pair


class WeatherMixin:
    def initial_weather_check(self):
        run_when_online(self.start_weather_fetch)
        return False

    def periodic_weather_check(self):
        self.start_weather_fetch()
        # re-arm with the interval currently in config.conf (edits apply without a restart)
        GLib.timeout_add_seconds(load_weather_refresh_interval(), self.periodic_weather_check)
        return False

    def start_weather_fetch(self):
        threading.Thread(target=self._fetch_weather_bg, daemon=True).start()

    def _fetch_weather_bg(self):
        data = fetch_weather()
        alerts = self._fetch_alerts_bg()
        if data is None and load_weather_settings()['lat'] is not None:
            self.note_request_failure()  # configured, yet nothing came back
        GLib.idle_add(self._on_weather_fetched, data, alerts)

    def _fetch_alerts_bg(self):
        """Fetches active MeteoAlarm alerts for the country/region in
        config.conf, resolving them from the coordinates (once) if they are
        missing. Returns None on failure (caller keeps the previous alerts),
        [] if alerts are disabled or the region genuinely has nothing active."""
        settings = load_weather_settings()
        if not settings['alerts_enabled'] or settings['lat'] is None or settings['lon'] is None:
            return []
        country, region = settings['country'], settings['region']
        if not (country and region):
            resolved = reverse_geocode_region(settings['lat'], settings['lon'])
            if not resolved:
                return None  # lookup failed; retried on the next poll
            country, region, code = resolved
            if code and code not in METEOALARM_COUNTRY_CODES:
                _disable_weather_alerts()  # no MeteoAlarm feed for this country
                return []
            if not (country and region):
                return None
            _update_weather_region_cache(region, country)
        return fetch_meteoalarm_alerts(region, country, upcoming_days=FORECAST_DAYS)

    def _on_weather_fetched(self, data, alerts=None):
        if data is not None:
            self.weather_data = data
        if alerts is not None:
            # alerts in force now drive the icon and today's values; ones still to come
            # (and the ones in force that run into tomorrow) show on the forecast
            self.active_alerts = [a for a in alerts if not a.get('upcoming')]
            self.upcoming_alerts = [a for a in alerts if a.get('upcoming')]
        self.rebuild_weather_bar()
        self._refit_open_popup()  # new values can need a wider or narrower popup
        self.update_icon()
        return False

    def has_active_alerts(self):
        return bool(self.active_alerts)

    def _forecast_alerts_by_day(self):
        """{n: [alerts]} for the forecast days (1 = tomorrow) that an alert, in force or still
        to come, reaches into."""
        return forecast_alerts_by_day(self.active_alerts + self.upcoming_alerts, date.today())

    @staticmethod
    def _forecast_alert_lines(by_day):
        """One line per forecast day with an alert: 'Thu: Wind, Rain (orange)'."""
        return '\n'.join(
            f"{(date.today() + timedelta(days=n)).strftime('%a')}: "
            f"{', '.join(sorted({a['hazard'] for a in alerts}))} ({worst_severity(alerts)})"
            for n, alerts in sorted(by_day.items()))

    def _segment_alert_colors(self):
        """{segment_key: color_name}, using the worst-severity alert
        targeting each segment when more than one does."""
        info = {}
        for a in self.active_alerts:
            seg = a.get('segment')
            if not seg:
                continue
            color = a.get('severity_color', 'yellow')
            if seg not in info or ALERT_SEVERITY_RANK[color] > ALERT_SEVERITY_RANK[info[seg]]:
                info[seg] = color
        return info

    def _worst_alert_color(self):
        colors = [a.get('severity_color', 'yellow') for a in self.active_alerts]
        if not colors:
            return None
        return max(colors, key=lambda c: ALERT_SEVERITY_RANK.get(c, 0))

    def _pulse_on_for(self, color_name):
        """Whether `color_name`'s pulse is in its bright phase right now.
        Extreme (red) flips every tick (the base/fastest rate); severe
        (orange) flips half as often; moderate (yellow) a quarter as often
        -- all derived from one shared counter/timer rather than separate
        timers per color."""
        c = self._alert_pulse_counter
        if color_name == 'red':
            return (c % 2) == 0
        if color_name == 'orange':
            return (c % 4) < 2
        return (c % 8) < 4  # yellow

    def _pulse_signature(self):
        """Bright/dim phase of every alert colour in play; changes only when
        something visible would actually change."""
        colors = {a.get('severity_color', 'yellow') for a in self.active_alerts}
        return tuple(self._pulse_on_for(c) for c in sorted(colors))

    def _alert_pulse_tick(self):
        self._alert_pulse_counter += 1
        if self.has_active_alerts():
            signature = self._pulse_signature()
            if signature != self._last_pulse_signature:  # yellow/orange flip far less often than red
                self._last_pulse_signature = signature
                self.update_icon()
                if self.popup and self.popup.get_visible():
                    self.rebuild_weather_bar()
        return True

    def build_forecast_weather_segments(self):
        """Returns one markup segment per forecast day (rain glyph + high/low),
        or [] if there's no forecast. Rendered by rebuild_weather_bar exactly
        like the 'today' segments: spread across the bar, bullet-separated."""
        d = self.weather_data
        if not d:
            return []
        segments = []
        pad = weather_row_pad(getattr(self, 'weather_box', None))
        by_day = self._forecast_alerts_by_day()
        for n, day in enumerate(d.get('forecast_days', []), start=1):
            alert_color = worst_severity(by_day.get(n, []))  # the worst alert of the day, if any
            segment = ''
            if not alert_color and day.get('rain_prob') is not None and day['rain_prob'] > 0:
                segment += mono_glyph_markup('\u2614', WEATHER_GLYPH_COLOR) + ' '  # a day with an alert shows its triangle instead, rain or not
            if day.get('max_temp') is not None and day.get('min_temp') is not None:
                segment += GLib.markup_escape_text(
                    f"{day['max_temp']:.0f}/{day['min_temp']:.0f}°C"
                )
            if alert_color:  # the triangle is a widget of its own, so that it can say what the alert is
                segments.append(AlertSegment(f'<span size="large"><b>{segment}{pad}</b></span>',
                                             alert_color, alerts_tooltip(by_day[n])))
            elif segment:
                segments.append(f'<span size="large"><b>{segment}{pad}</b></span>')
        return segments

    def build_today_weather_segments(self):
        """Returns a list of independently-markup'd segments (temp, high/low,
        wind, rain) for the 'today' view — rendered as separate widgets so
        they can be evenly spaced across the full row, bullet-separated."""
        d = self.weather_data
        if not d:
            return []
        seg_colors = self._segment_alert_colors()

        def colorize(text, segment):
            color_name = seg_colors.get(segment)
            if not color_name:
                return text
            bright, dim = ALERT_TEXT_COLORS[color_name]
            hexcolor = bright if self._pulse_on_for(color_name) else dim
            return f'<span foreground="{hexcolor}">{text}</span>'

        segments = []
        glyph = weather_code_glyph(d.get('weather_code'))
        widget = getattr(self, 'weather_box', None)
        rise = glyph_rise_units(glyph, widget) if glyph else 0
        pad = weather_row_pad(widget)
        if d.get('temp') is not None:
            temp_text = GLib.markup_escape_text(f"{one_decimal(d['temp'])}°C")
            if glyph:
                glyph_color_name = seg_colors.get('glyph')
                if glyph_color_name:
                    bright, dim = ALERT_TEXT_COLORS[glyph_color_name]
                    glyph_color = bright if self._pulse_on_for(glyph_color_name) else dim
                else:
                    glyph_color = WEATHER_GLYPH_COLOR
                temp_text = mono_glyph_markup(glyph, glyph_color, rise) + ' ' + temp_text
            segments.append(f'<span size="large"><b>{temp_text}{pad}</b></span>')
        if d.get('today_max_temp') is not None and d.get('today_min_temp') is not None:
            hi_lo = colorize(GLib.markup_escape_text(
                f"{d['today_max_temp']:.0f}/{d['today_min_temp']:.0f}°C"
            ), 'hilo')
            segments.append(f'<span size="large"><b>{hi_lo}{pad}</b></span>')
        if d.get('wind') is not None and d.get('today_max_wind') is not None:
            wind_text = colorize(GLib.markup_escape_text(
                f"{d['wind']:.0f}/{d['today_max_wind']:.0f} km/h"
            ), 'wind')
            segments.append(f'<span size="large"><b>{wind_text}{pad}</b></span>')
        elif d.get('wind') is not None:
            wind_text = colorize(GLib.markup_escape_text(f"{d['wind']:.0f} km/h"), 'wind')
            segments.append(f'<span size="large"><b>{wind_text}{pad}</b></span>')
        prob, precip = d.get('today_rain_prob'), d.get('today_precip_sum')
        if prob is not None:
            if round(prob) == 0 and precip is not None:
                rain = f"{precip:.1f}mm"  # 0% chance: just the amount, no "0%/"
            elif precip is not None:
                rain = f"{prob:.0f}%/{precip:.1f}mm"
            else:
                rain = f"{prob:.0f}%"
            rain_text = colorize(GLib.markup_escape_text(rain), 'rain')
            segments.append(f'<span size="large"><b>{rain_text}{pad}</b></span>')
        return segments

    def _build_weather_row(self, segments, empty_markup):
        """Spreads `segments` evenly across the bar's full width with a bullet
        between each pair; shared by the 'today' and 'forecast' views so
        they look identical."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        row.set_hexpand(True)
        row.set_valign(Gtk.Align.CENTER)
        # Align the values on their text baselines (not by box edges): the raised
        # glyph makes the first label taller, which otherwise shifts its text.
        row.set_baseline_position(Gtk.BaselinePosition.CENTER)
        if not segments:
            segments, separate = [empty_markup], False
        else:
            separate = True
        for n, seg in enumerate(segments):
            if separate and n > 0:
                bullet = Gtk.Label()
                bullet.set_markup(WEATHER_BULLET_MARKUP)
                bullet.set_valign(Gtk.Align.BASELINE)
                row.pack_start(bullet, False, False, 0)
            lbl = Gtk.Label()
            lbl.set_markup(seg)
            lbl.set_hexpand(True)
            lbl.set_xalign(0.5)
            lbl.set_valign(Gtk.Align.BASELINE)
            if getattr(seg, 'alert_color', None):  # a forecast day with a warning triangle
                row.pack_start(_label_with_alert_triangle(lbl, seg), True, True, 0)
            else:
                row.pack_start(lbl, True, True, 0)
        return row

    def rebuild_weather_bar(self):
        if self.weather_box is None:
            return
        for child in self.weather_box.get_children():
            self.weather_box.remove(child)

        if self.weather_view == 'forecast':
            pad = weather_row_pad(self.weather_box)
            empty = (f'<span size="large">Weather unavailable{pad}</span>' if not self.weather_data
                     else f'<span size="large">Forecast unavailable{pad}</span>')
            row = self._build_weather_row(self.build_forecast_weather_segments(), empty)
            self.weather_box.pack_start(row, True, True, 0)

            # the same slot as the forward arrow, so the button stays under the pointer
            back_btn = Gtk.Button(label='‹')
            back_btn.set_tooltip_text('Back to today')
            back_btn.connect('clicked', self.on_weather_arrow_clicked, 'today')
            back_btn.set_valign(Gtk.Align.CENTER)
            self.weather_box.pack_start(back_btn, False, False, 0)
        else:
            row = self._build_weather_row(
                self.build_today_weather_segments(),
                f'<span size="large">Weather unavailable{weather_row_pad(self.weather_box)}</span>')
            self.weather_box.pack_start(row, True, True, 0)

            fwd_btn = Gtk.Button(label='›')
            by_day = self._forecast_alerts_by_day()
            tooltip = 'Show 5-day forecast'
            worst = worst_severity([a for alerts in by_day.values() for a in alerts])
            if worst:  # something in the forecast: the button says so, and the tooltip says what
                _paint_button(fwd_btn, worst)
                tooltip += '\n' + self._forecast_alert_lines(by_day)
            fwd_btn.set_tooltip_text(tooltip)
            fwd_btn.connect('clicked', self.on_weather_arrow_clicked, 'forecast')
            fwd_btn.set_valign(Gtk.Align.CENTER)
            self.weather_box.pack_start(fwd_btn, False, False, 0)

        self.weather_box.show_all()

    def on_weather_arrow_clicked(self, _button, target_view):
        self.weather_view = target_view
        self.rebuild_weather_bar()

    def _should_show_weather_icon(self, count):
        return (
            count == 0 and not self.has_pkg_update() and not self.has_active_alerts()
            and self.weather_data and self.weather_data.get('temp') is not None
        )

    def format_weather_tooltip_text(self):
        """Plain-text version of the popup's 'today' weather line, for the
        tray icon's tooltip (which doesn't render Pango markup)."""
        d = self.weather_data
        if not d:
            return "Weather unavailable"
        parts = []
        if d.get('temp') is not None:
            parts.append(f"{d['temp']:.0f}°C")
        if d.get('today_max_temp') is not None and d.get('today_min_temp') is not None:
            parts.append(f"{d['today_max_temp']:.0f}/{d['today_min_temp']:.0f}°C")
        if d.get('wind') is not None and d.get('today_max_wind') is not None:
            parts.append(f"{d['wind']:.0f}/{d['today_max_wind']:.0f} km/h")
        elif d.get('wind') is not None:
            parts.append(f"{d['wind']:.0f} km/h")
        if d.get('today_rain_prob') is not None and d.get('today_precip_sum') is not None:
            parts.append(f"{d['today_rain_prob']:.0f}%/{d['today_precip_sum']:.1f}mm")
        elif d.get('today_rain_prob') is not None:
            parts.append(f"{d['today_rain_prob']:.0f}%")
        return " · ".join(parts) if parts else "Weather unavailable"
