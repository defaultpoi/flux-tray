import threading
import unittest
from unittest import mock

from facade import rt


class TestTempIconLayout(unittest.TestCase):
    def test_digits_and_ring_are_centred_together(self):
        left, cx, cy = rt.temp_icon_layout(24, 12.0, 9.0)
        ring_outer = 2 * rt.TEMP_RING_RADIUS + rt.TEMP_RING_LINE_WIDTH
        right_edge = cx + ring_outer / 2
        self.assertAlmostEqual(left, 24 - right_edge, places=6)  # equal margins either side

    def test_ring_follows_the_digits_and_sits_at_their_top(self):
        left, cx, cy = rt.temp_icon_layout(24, 12.0, 9.0)
        self.assertGreater(cx, left + 12.0)             # to the right of the digits
        digits_top = 24 / 2 - 9.0 / 2
        self.assertAlmostEqual(cy - (2 * rt.TEMP_RING_RADIUS + rt.TEMP_RING_LINE_WIDTH) / 2, digits_top, places=6)

    def test_ring_never_leaves_the_icon_top(self):
        _left, _cx, cy = rt.temp_icon_layout(24, 12.0, 40.0)
        self.assertGreaterEqual(cy - rt.TEMP_RING_RADIUS - rt.TEMP_RING_LINE_WIDTH / 2, -1e-9)


class FakeContext:
    """Records what render_icon draws, standing in for a cairo context."""

    def __init__(self):
        self.calls = []
        self.font_size = 12

    def _record(self, name, *args):
        self.calls.append((name, args))

    def set_source_rgba(self, *rgba):
        self._record('rgba', *rgba)

    def set_font_size(self, size):
        self.font_size = size

    def text_extents(self, text):
        return (0, 0, 0.6 * self.font_size * len(text), 0.7 * self.font_size, 0, 0)

    def __getattr__(self, name):
        return lambda *args: self._record(name, *args)

    def drawn(self, name):
        return [args for call, args in self.calls if call == name]


class TestTrayTooltipOfAlerts(unittest.TestCase):
    class Stub:
        update_icon = rt.FluxTray.update_icon
        tray_tooltip = rt.FluxTray.tray_tooltip
        has_active_alerts = rt.FluxTray.has_active_alerts
        music_tray_tip = lambda self: ''
        schedule_warning = None

        def __init__(self, alerts):
            self.active_alerts = alerts
            self.status_icon = mock.Mock()
            self.total_badge_count = lambda: 0
            self.render_icon = lambda count: None

    def test_the_tooltip_is_the_full_text_of_every_alert_in_force(self):
        stub = self.Stub([{'summary': 'Red Wind Warning for Example. Valid from A to B.', 'hazard': 'Wind'},
                          {'summary': 'Yellow Rain Warning for Example. Valid from C to D.', 'hazard': 'Rain'}])
        stub.update_icon()
        stub.status_icon.set_tooltip_text.assert_called_once_with(
            'Red Wind Warning for Example. Valid from A to B.\nYellow Rain Warning for Example. Valid from C to D.')

    def test_an_alert_with_no_text_is_named_by_its_hazard(self):
        stub = self.Stub([{'hazard': 'Wind'}])
        stub.update_icon()
        stub.status_icon.set_tooltip_text.assert_called_once_with('\u26a0 Wind warning')


class TestTrayTooltipWithMusic(unittest.TestCase):
    class Stub:
        update_icon = rt.FluxTray.update_icon
        update_tray_tooltip = rt.FluxTray.update_tray_tooltip
        tray_tooltip = rt.FluxTray.tray_tooltip
        _tray_tooltip_text = None
        schedule_warning = None
        weather_data = None
        song = ''

        def __init__(self):
            self.status_icon = mock.Mock()
            self.render_icon = mock.Mock(return_value=None)
            self.count = 0

        total_badge_count = lambda self: self.count
        has_active_alerts = lambda self: False
        has_pkg_update = lambda self: False
        music_tray_tip = lambda self: self.song
        _should_show_weather_icon = lambda self, count: False

    def test_the_song_that_plays_is_above_the_usual_text_and_the_text_is_alone_when_nothing_plays(self):
        stub = self.Stub()
        stub.count = 3
        stub.update_icon()
        stub.status_icon.set_tooltip_text.assert_called_with('3 unread')
        stub.song = '\u266a Band - Song\nMy Mix \u00b7 2 of 3'
        stub.update_icon()
        stub.status_icon.set_tooltip_text.assert_called_with('\u266a Band - Song\nMy Mix \u00b7 2 of 3\n3 unread')

    def test_a_warning_about_a_scheduled_action_is_still_there_below_the_song(self):
        stub = self.Stub()
        stub.schedule_warning = {'action': 'Suspend', 'left': 30}
        stub.song = '\u266a Band - Song'
        stub.update_icon()
        stub.status_icon.set_tooltip_text.assert_called_once_with(
            '\u266a Band - Song\nSuspend in 30 s \u2014 open the popup to cancel or snooze')

    def test_a_new_song_sets_the_tooltip_alone_and_the_same_text_is_not_set_again(self):
        stub = self.Stub()
        stub.update_icon()
        stub.update_tray_tooltip()
        stub.status_icon.set_tooltip_text.assert_called_once_with('No unread items')
        stub.song = '\u266a Band - Song'
        stub.update_tray_tooltip()
        stub.update_tray_tooltip()
        self.assertEqual(stub.status_icon.set_tooltip_text.call_args_list[1].args, ('\u266a Band - Song\nNo unread items',))
        self.assertEqual(stub.status_icon.set_tooltip_text.call_count, 2)
        stub.song = ''  # the music stopped
        stub.update_tray_tooltip()
        stub.status_icon.set_tooltip_text.assert_called_with('No unread items')
        stub.render_icon.assert_called_once()  # the icon was drawn by update_icon only


class TestAlertIconText(unittest.TestCase):
    class Stub:
        render_icon = rt.FluxTray.render_icon
        _draw_temperature = rt.FluxTray._draw_temperature
        _current_temperature = rt.FluxTray._current_temperature
        total_badge_count = rt.FluxTray.total_badge_count
        _should_show_weather_icon = rt.FluxTray._should_show_weather_icon
        has_pkg_update = rt.FluxTray.has_pkg_update
        has_active_alerts = rt.FluxTray.has_active_alerts
        _worst_alert_color = rt.FluxTray._worst_alert_color

    # the Stub has no pulse counter: render_icon reading one would raise, so every test here shows nothing blinks
    def render(self, temp=24.6, color='red', unread=0, updates=0, alert=True):
        stub = self.Stub()
        stub.schedule_warning = None
        stub._schedule_flash_on = False
        stub.weather_data = {'temp': temp} if temp is not None else None
        stub.active_alerts = [{'severity_color': color, 'hazard': 'Wind'}] if alert else []
        stub.state = {'unread': [object()] * unread, 'available_updates': [object()] * updates}
        stub.lock = threading.RLock()
        ctx = FakeContext()
        fake_cairo = mock.Mock(Context=lambda _surface: ctx)
        with mock.patch.object(rt, 'cairo', fake_cairo), mock.patch.object(rt, 'Gdk', mock.Mock()):
            stub.render_icon(stub.total_badge_count())
        return ctx

    def texts(self, ctx):
        return [args[0] for args in ctx.drawn('show_text')]

    def test_an_alert_with_nothing_unread_shows_the_temperature_not_zero(self):
        ctx = self.render(temp=24.6)
        self.assertEqual(self.texts(ctx), ['25'])
        self.assertEqual(len(ctx.drawn('stroke')), 1)  # the degree ring

    def test_an_alert_with_nothing_unread_shows_only_the_temperature_whatever_the_severity(self):
        # the digits and their ring, nothing filled (the hazard icon it alternated with was a fill)
        for color in ('red', 'orange', 'yellow'):
            ctx = self.render(color=color)
            self.assertEqual(ctx.drawn('fill'), [], color)
            self.assertEqual(self.texts(ctx), ['25'], color)
            self.assertEqual(len(ctx.drawn('arc')), 1, color)  # only the degree ring is an arc

    def test_the_alerting_temperature_is_in_the_colour_of_the_alert(self):
        for color in ('red', 'orange', 'yellow'):
            self.assertEqual(self.render(color=color).drawn('rgba'), [rt.ALERT_BADGE_COLORS[color]], color)

    def test_the_digits_and_the_degree_ring_share_the_colour(self):
        for alert in (True, False):
            self.assertEqual(len(self.render(alert=alert).drawn('rgba')), 1)  # one colour set before both are drawn

    def test_the_worst_of_several_alerts_sets_the_colour(self):
        stub = self.Stub()
        stub.schedule_warning, stub._schedule_flash_on = None, False
        stub.weather_data = {'temp': 20}
        stub.active_alerts = [{'severity_color': 'yellow'}, {'severity_color': 'red'}, {'severity_color': 'orange'}]
        stub.state = {'unread': [], 'available_updates': []}
        stub.lock = threading.RLock()
        ctx = FakeContext()
        with mock.patch.object(rt, 'cairo', mock.Mock(Context=lambda _surface: ctx)), mock.patch.object(rt, 'Gdk', mock.Mock()):
            stub.render_icon(0)
        self.assertEqual(ctx.drawn('rgba'), [rt.ALERT_BADGE_COLORS['red']])
        self.assertEqual(ctx.drawn('fill'), [])

    def test_negative_temperatures_keep_their_sign(self):
        self.assertEqual(self.texts(self.render(temp=-5.2, color='yellow')), ['-5'])

    def test_without_a_temperature_the_disc_falls_back_to_zero(self):
        self.assertEqual(self.texts(self.render(temp=None)), ['0'])
        self.assertEqual(len(self.render(temp=None).drawn('stroke')), 0)

    def test_unread_items_still_show_their_count_during_an_alert(self):
        ctx = self.render(unread=3)
        self.assertEqual(self.texts(ctx), ['3'])
        self.assertEqual(len(ctx.drawn('stroke')), 0)

    def test_pending_package_updates_still_show_their_count_during_an_alert(self):
        self.assertEqual(self.texts(self.render(updates=2)), ['2'])

    def test_without_an_alert_the_temperature_is_drawn_without_a_disc(self):
        ctx = self.render(alert=False)
        self.assertEqual(self.texts(ctx), ['25'])
        self.assertEqual(len(ctx.drawn('fill')), 0)

    def test_without_an_alert_the_temperature_is_white(self):
        self.assertEqual(self.render(alert=False).drawn('rgba'), [(1, 1, 1, 1)])

    def test_the_alerting_temperature_is_as_big_as_the_plain_temperature_icon(self):
        plain = self.render(alert=False, temp=25)
        alerting = self.render(temp=25)
        self.assertEqual(self.texts(alerting), ['25'])
        self.assertEqual(alerting.font_size, plain.font_size)

    def test_with_unread_items_the_disc_that_holds_their_count_is_in_the_alert_colour(self):
        for color in ('red', 'orange', 'yellow'):
            ctx = self.render(unread=3, color=color)
            self.assertEqual(ctx.drawn('rgba')[0], rt.ALERT_BADGE_COLORS[color], color)
            self.assertEqual(len(ctx.drawn('fill')), 1, color)

    def test_with_package_updates_the_alert_colours_the_disc_not_the_updates_red(self):
        ctx = self.render(updates=2, color='yellow')
        self.assertEqual(len(ctx.drawn('fill')), 1)
        self.assertEqual(ctx.drawn('rgba')[0], rt.ALERT_BADGE_COLORS['yellow'])

    def test_without_a_temperature_the_alert_falls_back_to_the_disc_in_its_colour(self):
        for color in ('red', 'orange', 'yellow'):
            ctx = self.render(temp=None, color=color)
            self.assertEqual(ctx.drawn('rgba')[0], rt.ALERT_BADGE_COLORS[color], color)
            self.assertEqual(len(ctx.drawn('fill')), 1, color)

    def test_unread_news_without_an_alert_is_a_green_disc_with_their_count(self):
        ctx = self.render(alert=False, unread=3)
        self.assertEqual(ctx.drawn('rgba')[0], (0.20, 0.65, 0.30, 1))
        self.assertEqual(self.texts(ctx), ['3'])
        self.assertEqual(len(ctx.drawn('fill')), 1)

    def test_package_updates_without_an_alert_are_a_red_disc(self):
        ctx = self.render(alert=False, updates=2)
        self.assertEqual(ctx.drawn('rgba')[0], (0.82, 0.18, 0.18, 1))
        self.assertEqual(self.texts(ctx), ['2'])

    def test_nothing_unread_and_no_weather_yet_is_a_green_disc_with_a_zero(self):
        ctx = self.render(alert=False, temp=None)
        self.assertEqual(ctx.drawn('rgba')[0], (0.20, 0.65, 0.30, 1))
        self.assertEqual(self.texts(ctx), ['0'])


if __name__ == '__main__':
    unittest.main()
