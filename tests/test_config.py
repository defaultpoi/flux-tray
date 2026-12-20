import ast
import os
import pathlib
import shutil
import tempfile
import time
import unittest
from unittest import mock

from facade import rt
from helpers import TmpConfigCase, dt


class TestFeeds(TmpConfigCase):
    def test_missing_config_gives_no_feeds(self):
        self.assertEqual(rt.load_feeds(), [])

    def test_url_only_uses_default_interval(self):
        self.conf('[feeds]\nhttps://a.example/feed\n')
        self.assertEqual(rt.load_feeds(), [('https://a.example/feed', None, rt.CHECK_INTERVAL)])

    def test_name_and_interval(self):
        self.conf('[feeds]\nhttps://a|My Blog|5\n')
        self.assertEqual(rt.load_feeds(), [('https://a', 'My Blog', 300)])

    def test_empty_name_keeps_interval(self):
        self.conf('[feeds]\nhttps://a||5\n')
        self.assertEqual(rt.load_feeds(), [('https://a', None, 300)])

    def test_bad_interval_falls_back_to_default(self):
        self.conf('[feeds]\nhttps://a|x|abc\n')
        self.assertEqual(rt.load_feeds(), [('https://a', 'x', rt.CHECK_INTERVAL)])

    def test_zero_interval_clamped_to_one_minute(self):
        self.conf('[feeds]\nhttps://a||0\n')
        self.assertEqual(rt.load_feeds()[0][2], 60)

    def test_comments_blanks_and_unknown_sections_ignored(self):
        self.conf('# c\n\n[feeds]\n# x\nhttps://a\n[other]\nhttps://b\n')
        self.assertEqual([f[0] for f in rt.load_feeds()], ['https://a'])

    def test_section_names_case_insensitive(self):
        self.conf('[FEEDS]\nhttps://a\n')
        self.assertEqual(len(rt.load_feeds()), 1)


class TestTwitchChannels(TmpConfigCase):
    def test_lowercased_deduped_order_preserved(self):
        self.conf('[twitch]\nFoo\nbar\nfoo\n')
        self.assertEqual(rt.load_twitch_channels(), ['foo', 'bar'])


class TestWeatherCoords(TmpConfigCase):
    @staticmethod
    def coords():
        s = rt.load_weather_settings()
        return s['lat'], s['lon']

    def test_no_section_gives_none(self):
        self.assertEqual(self.coords(), (None, None))

    def test_valid_coords_parsed(self):
        self.conf('[weather]\n40.0|-3.7\n')
        self.assertEqual(self.coords(), (40.0, -3.7))

    def test_garbage_gives_none(self):
        self.conf('[weather]\nnot-a-number|also-not\n')
        self.assertEqual(self.coords(), (None, None))

    def test_missing_second_field_gives_none(self):
        self.conf('[weather]\n40.0\n')
        self.assertEqual(self.coords(), (None, None))

    def test_fetch_weather_skips_network_without_coords(self):
        with mock.patch.object(rt.urllib.request, 'urlopen') as urlopen:
            self.assertIsNone(rt.fetch_weather())
        urlopen.assert_not_called()


class TestDebugLogging(unittest.TestCase):
    def output(self, env):
        with mock.patch.dict(rt.os.environ, env, clear=True), mock.patch('builtins.print') as p:
            rt._log('hello')
        return p.call_args[0][0] if p.called else None

    def test_silent_by_default(self):
        self.assertIsNone(self.output({}))

    def test_prints_with_the_app_name_when_the_debug_variable_is_set(self):
        self.assertEqual(self.output({'FLUX_TRAY_DEBUG': '1'}), 'flux-tray: hello')


class TestLauncher(TmpConfigCase):
    def test_label_and_command_in_config_order(self):
        self.conf('[launcher]\nFiles|thunar ~\nUpdate|xfce4-terminal -e "sudo xbps-install -Su"\n')
        self.assertEqual(rt.load_launcher_entries(), [
            ('Files', 'thunar ~'), ('Update', 'xfce4-terminal -e "sudo xbps-install -Su"')])

    def test_command_may_contain_pipes_and_equals(self):
        self.conf('[launcher]\nBusy|ps aux | grep -c FOO=1\n')
        self.assertEqual(rt.load_launcher_entries(), [('Busy', 'ps aux | grep -c FOO=1')])

    def test_bare_line_is_label_and_command(self):
        self.conf('[launcher]\nmousepad\n')
        self.assertEqual(rt.load_launcher_entries(), [('mousepad', 'mousepad')])

    def test_empty_commands_and_comments_are_skipped(self):
        self.conf('[launcher]\n# note\nNothing|\n\nReal|true\n')
        self.assertEqual(rt.load_launcher_entries(), [('Real', 'true')])

    def test_no_section_is_empty(self):
        self.conf('[feeds]\n')
        self.assertEqual(rt.load_launcher_entries(), [])

    def test_run_command_is_detached_through_the_shell_from_home(self):
        with mock.patch.object(rt.subprocess, 'Popen') as popen, mock.patch.object(rt.threading, 'Thread'):
            self.assertTrue(rt.run_launcher_command('thunar ~ && echo hi'))
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ['sh', '-c', 'thunar ~ && echo hi'])
        self.assertTrue(kwargs['start_new_session'])
        self.assertEqual(kwargs['cwd'], rt.os.path.expanduser('~'))
        self.assertIs(kwargs['stdout'], rt.subprocess.DEVNULL)

    def test_run_command_failure_is_reported_not_raised(self):
        with mock.patch.object(rt.subprocess, 'Popen', side_effect=OSError('nope')), mock.patch.object(rt, '_log'):
            self.assertFalse(rt.run_launcher_command('x'))


class TestScheduleIconAndCss(unittest.TestCase):
    def test_warning_css_keeps_button_text_dark(self):
        self.assertIn('.schedule-warning button label { color: #000000', rt.POPUP_CSS)

    def test_template_config_parses_with_no_schedules_by_default(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with mock.patch.object(rt, 'CONFIG_DIR', d), mock.patch.object(rt, 'CONFIG_FILE', os.path.join(d, 'config.conf')):
            rt.ensure_config()
            s = rt.load_schedule_settings()
            self.assertEqual(s['schedules'], [])
            self.assertEqual((s['warn'], s['snooze'], s['grace']), (60, 30, 120))
            self.assertEqual([a[0] for a in rt.load_actions()], ['Suspend', 'Power off'])


class TestDefaultStreamQuality(TmpConfigCase):
    def test_best_when_nothing_is_configured(self):
        self.assertEqual(rt.load_twitch_default_quality(), 'best')
        self.assertEqual(rt.load_youtube_default_quality(), 'best')

    def test_section_default_quality_with_fallbacks_and_comment(self):
        self.conf('[twitch]\nquality=720p60,720p,best # laptop screen\nchan\n[youtube]\nquality = 720p,480p,best\n@h\n')
        self.assertEqual(rt.load_twitch_default_quality(), '720p60,720p,best')
        self.assertEqual(rt.load_youtube_default_quality(), '720p,480p,best')

    def test_empty_value_means_best(self):
        self.conf('[twitch]\nquality=\n')
        self.assertEqual(rt.load_twitch_default_quality(), 'best')

    def test_the_setting_line_is_not_a_channel_and_does_not_leak_into_qualities(self):
        self.conf('[twitch]\nquality=720p\nchan\nother||1080p60\n')
        self.assertEqual(rt.load_twitch_channels(), ['chan', 'other'])
        self.assertEqual(rt.load_twitch_qualities(), {'other': '1080p60'})

    def test_rows_use_their_own_quality_else_the_section_default(self):
        self.conf('[twitch]\nquality=720p,best\nplain\nown||480p\n[youtube]\nquality=360p,best\n@a\n@b||1080p\n')

        class Stub:
            build_twitch_row = rt.FluxTray.build_twitch_row
            build_youtube_row = rt.FluxTray.build_youtube_row

            def _build_live_row(self, entry, site, color, name=None):
                return mock.Mock()
        stub = Stub()
        self.assertEqual(stub.build_twitch_row({'channel': 'plain'}).twitch_quality, '720p,best')
        self.assertEqual(stub.build_twitch_row({'channel': 'own'}).twitch_quality, '480p')
        self.assertEqual(stub.build_youtube_row({'channel': '@a'}).youtube_quality, '360p,best')
        self.assertEqual(stub.build_youtube_row({'channel': '@b'}).youtube_quality, '1080p')


class TestIntervalDefaults(TmpConfigCase):
    def test_weather_refresh_interval(self):
        self.assertEqual(rt.load_weather_refresh_interval(), 30 * 60)
        self.conf('[weather]\n10.0|20.0\ninterval=10\n')
        self.assertEqual(rt.load_weather_refresh_interval(), 600)
        self.conf('[weather]\ninterval=1\n')
        self.assertEqual(rt.load_weather_refresh_interval(), rt.MIN_WEATHER_REFRESH_MINUTES * 60)
        self.assertIsNone(rt.load_weather_settings()['lat'])  # the setting isn't mistaken for coordinates

    def test_weather_interval_does_not_disturb_the_other_weather_settings(self):
        self.conf('[weather]\n10.0|20.0\ninterval=10\nalerts=true\n')
        s = rt.load_weather_settings()
        self.assertEqual((s['lat'], s['lon'], s['alerts_enabled']), (10.0, 20.0, True))

    def test_documented_defaults(self):
        self.assertEqual(rt.load_twitch_check_interval(), 15 * 60)
        self.assertEqual(rt.load_youtube_check_interval(), 15 * 60)
        self.assertEqual(rt.load_updates_check_interval(), 12 * 3600)  # twice a day

    def test_updates_interval_is_in_hours_with_a_one_hour_floor(self):
        self.conf('[updates]\ninterval=6\n')
        self.assertEqual(rt.load_updates_check_interval(), 6 * 3600)
        self.conf('[updates]\ninterval=0\n')
        self.assertEqual(rt.load_updates_check_interval(), 3600)
        self.conf('[updates]\ninterval=soon\n')
        self.assertEqual(rt.load_updates_check_interval(), 12 * 3600)


class TestUpdatesInstaller(TmpConfigCase):
    def test_defaults_are_auto_and_the_system_step(self):
        self.assertEqual(rt.load_updates_installer(), ('auto', ('system',)))
        self.conf('[updates]\ninterval=6\n')
        self.assertEqual(rt.load_updates_installer(), ('auto', ('system',)))

    def test_installer_choices_and_unknown_values(self):
        for value in ('auto', 'topgrade', 'xbps'):
            self.conf('[updates]\ninstaller=%s\n' % value)
            self.assertEqual(rt.load_updates_installer()[0], value)
        self.conf('[updates]\ninstaller = TopGrade # comment\n')
        self.assertEqual(rt.load_updates_installer()[0], 'topgrade')
        self.conf('[updates]\ninstaller=apt\n')
        self.assertEqual(rt.load_updates_installer()[0], 'auto')

    def test_steps_accept_commas_pipes_and_spaces_without_duplicates(self):
        self.conf('[updates]\nsteps=System, flatpak|cargo  system\n')
        self.assertEqual(rt.load_updates_installer()[1], ('system', 'flatpak', 'cargo'))

    def test_names_that_are_not_plain_identifiers_are_dropped(self):
        self.conf('[updates]\nsteps=sys;tem, rustup, --yes, $(x)\n')
        self.assertEqual(rt.load_updates_installer()[1], ('rustup',))

    def test_nothing_usable_falls_back_to_the_system_step(self):
        self.conf('[updates]\nsteps=\n')
        self.assertEqual(rt.load_updates_installer()[1], ('system',))
        self.conf('[updates]\nsteps=;;, ||\n')
        self.assertEqual(rt.load_updates_installer()[1], ('system',))

    def test_all_means_every_step(self):
        self.conf('[updates]\nsteps=all\n')
        self.assertIsNone(rt.load_updates_installer()[1])

    def test_new_configs_document_both_keys_and_still_parse(self):
        rt.ensure_config()
        with open(rt.CONFIG_FILE) as f:
            text = f.read()
        self.assertIn('# installer=', text)
        self.assertIn('# steps=', text)
        self.assertEqual(rt.load_updates_installer(), ('auto', ('system',)))


class TestOrphanNudgeSetting(TmpConfigCase):
    def test_on_by_default(self):
        self.assertTrue(rt.load_orphan_nudge())
        self.conf('[updates]\ninterval=6\n')
        self.assertTrue(rt.load_orphan_nudge())

    def test_switched_off_by_any_of_the_usual_words(self):
        for value in ('false', 'FALSE', 'no', 'off', '0', 'false # not wanted'):
            self.conf('[updates]\norphans=%s\n' % value)
            self.assertFalse(rt.load_orphan_nudge(), value)

    def test_explicitly_on(self):
        for value in ('true', 'yes', 'on', '1', 'anything-else'):
            self.conf('[updates]\norphans=%s\n' % value)
            self.assertTrue(rt.load_orphan_nudge(), value)

    def test_new_configs_document_the_key(self):
        rt.ensure_config()
        with open(rt.CONFIG_FILE) as f:
            self.assertIn('# orphans=false', f.read())
        self.assertTrue(rt.load_orphan_nudge())


class TestLiveCheckIntervals(TmpConfigCase):
    def test_defaults_without_setting(self):
        self.conf('[twitch]\nchan\n[youtube]\n@h\n')
        self.assertEqual(rt.load_twitch_check_interval(), rt.TWITCH_CHECK_INTERVAL_SECONDS)
        self.assertEqual(rt.load_youtube_check_interval(), rt.YOUTUBE_CHECK_INTERVAL_SECONDS)

    def test_defaults_without_config_file(self):
        self.assertEqual(rt.load_twitch_check_interval(), rt.TWITCH_CHECK_INTERVAL_SECONDS)

    def test_minutes_are_converted_to_seconds(self):
        self.conf('[twitch]\ninterval=10\nchan\n[youtube]\ninterval = 15 # note\n@h\n')
        self.assertEqual(rt.load_twitch_check_interval(), 600)
        self.assertEqual(rt.load_youtube_check_interval(), 900)

    def test_low_values_are_raised_to_the_minimum(self):
        self.conf('[twitch]\ninterval=0\n[youtube]\ninterval=1\n')
        self.assertEqual(rt.load_twitch_check_interval(), rt.MIN_TWITCH_CHECK_MINUTES * 60)
        self.assertEqual(rt.load_youtube_check_interval(), rt.MIN_YOUTUBE_CHECK_MINUTES * 60)

    def test_garbage_falls_back_to_default(self):
        self.conf('[twitch]\ninterval=often\n')
        self.assertEqual(rt.load_twitch_check_interval(), rt.TWITCH_CHECK_INTERVAL_SECONDS)

    def test_setting_is_per_section(self):
        self.conf('[twitch]\ninterval=7\n')
        self.assertEqual(rt.load_twitch_check_interval(), 420)
        self.assertEqual(rt.load_youtube_check_interval(), rt.YOUTUBE_CHECK_INTERVAL_SECONDS)

    def test_interval_lines_are_not_channels(self):
        self.conf('[twitch]\ninterval=10\nchan||720p60\n[youtube]\ninterval=20\n@h||480p\n')
        self.assertEqual(rt.load_twitch_channels(), ['chan'])
        self.assertEqual(rt.load_twitch_qualities(), {'chan': '720p60'})
        self.assertEqual(rt.load_youtube_channels(), ['@h'])
        self.assertEqual(rt.load_youtube_qualities(), {'@h': '480p'})


class TestScheduleConfig(TmpConfigCase):
    def test_schedule_is_the_fourth_field_and_name_and_quality_may_be_empty(self):
        self.conf('[twitch]\nplain\nweekly|||wed 18:00-23:00\nboth||720p60|tue-sun 13:00-; sat 10:00-12:00\n'
                  '[youtube]\n@Handle||480p|mon 20:00-\n')
        self.assertEqual(rt.load_twitch_channels(), ['plain', 'weekly', 'both'])
        self.assertEqual(rt.load_twitch_qualities(), {'both': '720p60'})
        schedules = rt.load_twitch_schedules()
        self.assertEqual(set(schedules), {'weekly', 'both'})
        self.assertEqual(len(schedules['both']), 2)
        self.assertEqual(rt.load_youtube_channels(), ['@Handle'])
        self.assertEqual(rt.load_youtube_qualities(), {'@Handle': '480p'})
        self.assertEqual(set(rt.load_youtube_schedules()), {'@Handle'})

    def test_invalid_schedule_means_always_checked(self):
        self.conf('[twitch]\nbroken|||someday 99:99\nfine|||wed 18:00\n')
        self.assertEqual(set(rt.load_twitch_schedules()), {'fine'})
        self.assertEqual(rt.channels_due(rt.load_twitch_channels(), rt.load_twitch_schedules(), set(), dt(0, 3)),
                         ['broken'])

    def test_first_line_wins_for_duplicates(self):
        self.conf('[twitch]\nChan||720p60\nchan||480p|wed 18:00\n')
        self.assertEqual(rt.load_twitch_channels(), ['chan'])
        self.assertEqual(rt.load_twitch_qualities(), {'chan': '720p60'})
        self.assertEqual(rt.load_twitch_schedules(), {})


class TestLiveDisplayNames(TmpConfigCase):
    def test_the_display_name_is_the_second_field(self):
        self.conf('[twitch]\nplain\nnamed|Some Name\nfull|Daily Show|720p60|tue-sun 13:00-\n'
                  '[youtube]\n@handle|Other Name|480p\nchannel/UCxxxx\n')
        self.assertEqual(rt.load_twitch_channels(), ['plain', 'named', 'full'])
        self.assertEqual(rt.load_twitch_names(), {'named': 'Some Name', 'full': 'Daily Show'})
        self.assertEqual(rt.load_twitch_qualities(), {'full': '720p60'})
        self.assertEqual(set(rt.load_twitch_schedules()), {'full'})
        self.assertEqual(rt.load_youtube_channels(), ['@handle', 'channel/UCxxxx'])
        self.assertEqual(rt.load_youtube_names(), {'@handle': 'Other Name'})
        self.assertEqual(rt.load_youtube_qualities(), {'@handle': '480p'})

    def test_an_empty_name_field_means_no_name_and_the_rest_still_counts(self):
        self.conf('[twitch]\nweekly|||wed 18:00-23:00\nq||720p60\n')
        self.assertEqual(rt.load_twitch_names(), {})
        self.assertEqual(rt.load_twitch_qualities(), {'q': '720p60'})
        self.assertEqual(set(rt.load_twitch_schedules()), {'weekly'})

    def test_names_are_trimmed_may_hold_spaces_and_keep_their_case(self):
        self.conf('[twitch]\nChan |  Some  Name \n[youtube]\n@Handle| Mixed Case \n')
        self.assertEqual(rt.load_twitch_names(), {'chan': 'Some  Name'})  # the login is folded, the name is not
        self.assertEqual(rt.load_youtube_names(), {'@Handle': 'Mixed Case'})

    def test_the_name_of_the_first_line_wins_for_duplicates(self):
        self.conf('[twitch]\nchan|First\nChan|Second\n')
        self.assertEqual(rt.load_twitch_names(), {'chan': 'First'})

    def test_settings_are_not_names(self):
        self.conf('[twitch]\ninterval=10\nquality=720p\nchan|Some Name\n')
        self.assertEqual(rt.load_twitch_names(), {'chan': 'Some Name'})

    def test_no_names_means_an_empty_mapping(self):
        self.conf('[twitch]\nchan\n')
        self.assertEqual(rt.load_twitch_names(), {})
        self.assertEqual(rt.load_youtube_names(), {})

    def test_rows_get_their_configured_name(self):
        self.conf('[twitch]\nplain\nnamed|Some Name\n[youtube]\n@h|Other Name\n')
        seen = []

        class Stub:
            build_twitch_row = rt.FluxTray.build_twitch_row
            build_youtube_row = rt.FluxTray.build_youtube_row

            def _build_live_row(self, entry, site, color, name=None):
                seen.append((site, entry['channel'], name))
                return mock.Mock()
        stub = Stub()
        stub.build_twitch_row({'channel': 'plain'})
        stub.build_twitch_row({'channel': 'named'})
        stub.build_youtube_row({'channel': '@h'})
        self.assertEqual(seen, [('Twitch', 'plain', None), ('Twitch', 'named', 'Some Name'), ('YouTube', '@h', 'Other Name')])

    def test_the_template_documents_the_four_fields(self):
        text = open(rt.CONFIG_FILE).read() if rt.os.path.exists(rt.CONFIG_FILE) else ''
        if not text:
            rt.ensure_config()
            text = open(rt.CONFIG_FILE).read()
        self.assertIn('channel|display name (optional)|quality (optional)|schedule (optional)', text)


class TestWeatherSettings(TmpConfigCase):
    def test_defaults(self):
        s = rt.load_weather_settings()
        self.assertIsNone(s['lat'])
        self.assertIsNone(s['lon'])
        self.assertFalse(s['alerts_enabled'])
        self.assertIsNone(s['country'])
        self.assertIsNone(s['region'])

    def test_full_section(self):
        self.conf('[weather]\n40.0|-3.7\nalerts=true\ncountry=Exampleland\nregion=Northshire\n')
        s = rt.load_weather_settings()
        self.assertEqual((s['lat'], s['lon']), (40.0, -3.7))
        self.assertTrue(s['alerts_enabled'])
        self.assertEqual(s['country'], 'Exampleland')
        self.assertEqual(s['region'], 'Northshire')

    def test_alerts_case_insensitive_and_variants(self):
        for val in ('True', 'YES', '1', 'on'):
            self.conf(f'[weather]\nalerts={val}\n')
            self.assertTrue(rt.load_weather_settings()['alerts_enabled'])
        for val in ('false', '0', 'no', ''):
            self.conf(f'[weather]\nalerts={val}\n')
            self.assertFalse(rt.load_weather_settings()['alerts_enabled'])


class TestUpdateWeatherRegionCache(TmpConfigCase):
    def test_round_trip_preserves_other_content(self):
        self.conf(
            '[feeds]\nhttps://a\n'
            '\n[weather]\n45.0|26.0\nalerts=true\n# a comment\n'
            '\n[twitch]\nsomechannel\n'
        )
        rt._update_weather_region_cache('Northshire', 'Exampleland')
        s = rt.load_weather_settings()
        self.assertEqual((s['country'], s['region']), ('Exampleland', 'Northshire'))
        self.assertEqual((s['lat'], s['lon']), (45.0, 26.0))
        self.assertTrue(s['alerts_enabled'])
        self.assertEqual(rt.load_twitch_channels(), ['somechannel'])
        self.assertEqual([f[0] for f in rt.load_feeds()], ['https://a'])

    def test_overwrites_previous_region_values(self):
        self.conf('[weather]\n45.0|26.0\nregion=Old\n')
        rt._update_weather_region_cache('New', 'Newland')
        s = rt.load_weather_settings()
        self.assertEqual((s['country'], s['region']), ('Newland', 'New'))

    def test_country_written_and_replaced(self):
        self.conf('[weather]\n45.0|26.0\ncountry=Old\nregion=Old\n')
        rt._update_weather_region_cache('New', 'Newland')
        s = rt.load_weather_settings()
        self.assertEqual((s['country'], s['region']), ('Newland', 'New'))
        with open(rt.CONFIG_FILE) as f:
            self.assertEqual(f.read().count('country='), 1)

    def test_creates_section_if_missing(self):
        self.conf('[feeds]\nhttps://a\n')
        rt._update_weather_region_cache('Northshire', 'Exampleland')
        self.assertEqual(rt.load_weather_settings()['region'], 'Northshire')


class TestDisableWeatherAlerts(TmpConfigCase):
    def test_flips_alerts_and_drops_cache_keeping_rest(self):
        self.conf('[feeds]\nhttps://a\n\n[weather]\n10.0|20.0\nalerts=true\n# note\n'
                  'country=X\nregion=Y\n\n[twitch]\nsomechannel\n')
        rt._disable_weather_alerts()
        s = rt.load_weather_settings()
        self.assertFalse(s['alerts_enabled'])
        self.assertEqual((s['lat'], s['lon']), (10.0, 20.0))
        self.assertIsNone(s['country'])
        self.assertIsNone(s['region'])
        self.assertEqual(rt.load_twitch_channels(), ['somechannel'])
        with open(rt.CONFIG_FILE) as f:
            self.assertIn('# note', f.read())

    def test_adds_alerts_false_when_line_missing(self):
        self.conf('[weather]\n10.0|20.0\n')
        rt._disable_weather_alerts()
        self.assertFalse(rt.load_weather_settings()['alerts_enabled'])
        with open(rt.CONFIG_FILE) as f:
            self.assertIn('alerts=false', f.read())


class TestFetchAlertsBg(TmpConfigCase):
    class Stub:
        _fetch_alerts_bg = rt.FluxTray._fetch_alerts_bg

    def test_non_meteoalarm_country_disables_alerts_in_config(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\n')
        with mock.patch.object(rt, 'reverse_geocode_region', return_value=('Elsewhere', 'Somestate', 'ZZ')), \
                mock.patch.object(rt, 'fetch_meteoalarm_alerts') as fetch:
            self.assertEqual(self.Stub()._fetch_alerts_bg(), [])
        fetch.assert_not_called()
        self.assertFalse(rt.load_weather_settings()['alerts_enabled'])

    def test_covered_country_caches_location_and_fetches(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\n')
        with mock.patch.object(rt, 'reverse_geocode_region', return_value=('Exampleland', 'Northshire', 'RO')), \
                mock.patch.object(rt, 'fetch_meteoalarm_alerts', return_value=[]) as fetch:
            self.assertEqual(self.Stub()._fetch_alerts_bg(), [])
        fetch.assert_called_once_with('Northshire', 'Exampleland', upcoming_days=rt.FORECAST_DAYS)
        s = rt.load_weather_settings()
        self.assertTrue(s['alerts_enabled'])
        self.assertEqual((s['country'], s['region']), ('Exampleland', 'Northshire'))

    def test_geocode_failure_with_nothing_cached_is_none(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\n')
        with mock.patch.object(rt, 'reverse_geocode_region', return_value=None):
            self.assertIsNone(self.Stub()._fetch_alerts_bg())
        self.assertTrue(rt.load_weather_settings()['alerts_enabled'])

    def test_cached_location_is_never_looked_up_again(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\ncountry=Exampleland\nregion=Northshire\n')
        with mock.patch.object(rt, 'reverse_geocode_region') as geocode, \
                mock.patch.object(rt, 'fetch_meteoalarm_alerts', return_value=[]) as fetch:
            self.Stub()._fetch_alerts_bg()
        geocode.assert_not_called()
        fetch.assert_called_once_with('Northshire', 'Exampleland', upcoming_days=rt.FORECAST_DAYS)

    def test_lookup_runs_again_once_the_values_are_deleted(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\ncountry=Exampleland\n')  # region missing
        with mock.patch.object(rt, 'reverse_geocode_region', return_value=('Exampleland', 'Eastshire', 'RO')) as geocode, \
                mock.patch.object(rt, 'fetch_meteoalarm_alerts', return_value=[]):
            self.Stub()._fetch_alerts_bg()
        geocode.assert_called_once()
        self.assertEqual(rt.load_weather_settings()['region'], 'Eastshire')

    def test_unknown_country_code_does_not_disable(self):
        self.conf('[weather]\n10.0|20.0\nalerts=true\n')
        with mock.patch.object(rt, 'reverse_geocode_region', return_value=('Exampleland', 'Northshire', None)), \
                mock.patch.object(rt, 'fetch_meteoalarm_alerts', return_value=[]):
            self.Stub()._fetch_alerts_bg()
        self.assertTrue(rt.load_weather_settings()['alerts_enabled'])


class TestMediaConfig(TmpConfigCase):
    def setting(self, name, value):
        self.conf(f'[movies]\n{name}={value}\n')
        return rt.load_media_settings()[name]

    def test_behind_is_how_many_watched_episodes_are_kept_and_unset_means_all(self):
        self.assertIsNone(self.setting('behind', ''))
        self.assertIsNone(self.setting('behind', 'many'))
        self.assertEqual(self.setting('behind', '0'), 0)
        self.assertEqual(self.setting('behind', '3'), 3)
        self.assertEqual(self.setting('behind', '-2'), 0)
        self.assertEqual(self.setting('behind', '99999'), rt.MAX_MEDIA_BEHIND)

    def test_grace_is_hours_before_a_watched_movie_goes_and_defaults_to_a_day(self):
        self.assertEqual(self.setting('grace', ''), 24 * 3600)
        self.assertEqual(self.setting('grace', 'soon'), 24 * 3600)
        self.assertEqual(self.setting('grace', '0'), 0)
        self.assertEqual(self.setting('grace', '12'), 12 * 3600)
        self.assertEqual(self.setting('grace', '1.5'), 5400)
        self.assertEqual(self.setting('grace', '-4'), 0)

    def test_a_tmdb_key_is_in_use_and_an_old_tmdb_line_is_not_read(self):
        self.assertIsNone(rt.load_media_settings()['tmdb_key'])
        self.conf('[movies]\ntmdb_key=SECRET\n')
        self.assertEqual((rt.load_media_settings()['tmdb_key'], rt.tmdb_key()), ('SECRET', 'SECRET'))
        for old_line in ('tmdb=on', 'tmdb=off', 'tmdb=yes'):  # the switch there used to be: it neither turns the key on nor off
            self.conf(f'[movies]\ntmdb_key=SECRET\n{old_line}\n')
            self.assertEqual(rt.tmdb_key(), 'SECRET', old_line)
        self.conf('[movies]\ntmdb_key=\ntmdb=on\n')
        self.assertIsNone(rt.tmdb_key())  # no key, nothing to use

    def test_a_setting_line_is_not_taken_for_a_source(self):
        self.conf('[movies]\nengine=new\ndiscovery=imdb-charts:tvmeter\ntmdb=on\nomdb_daily_limit=500\nhttps://example.com/feed.xml\n')
        self.assertEqual([url for url, _n in rt.load_media_sources()], ['https://example.com/feed.xml'])

    def test_the_omdb_daily_limit_defaults_to_a_thousand(self):
        self.assertEqual(self.setting('omdb_daily_limit', ''), 1000)
        self.assertEqual(self.setting('omdb_daily_limit', 'lots'), 1000)
        self.assertEqual(self.setting('omdb_daily_limit', '250'), 250)
        self.assertEqual(self.setting('omdb_daily_limit', '0'), 0)
        self.assertEqual(self.setting('omdb_daily_limit', '-5'), 0)

    def test_sleep_is_minutes_without_input_and_off_unless_given(self):
        self.assertEqual(self.setting('sleep', ''), 0)
        self.assertEqual(self.setting('sleep', 'x'), 0)
        self.assertEqual(self.setting('sleep', '0'), 0)
        self.assertEqual(self.setting('sleep', '-5'), 0)
        self.assertEqual(self.setting('sleep', '45'), 45 * 60)
        self.assertEqual(self.setting('sleep', '1'), rt.MIN_MEDIA_SLEEP_MINUTES * 60)  # not a nag every minute

    def test_the_new_settings_are_not_taken_for_sources(self):
        self.conf('[movies]\nbehind=2\ngrace=12\nsleep=30\nhttps://example.com/pod.xml\n')
        self.assertEqual([u for u, _n in rt.load_media_sources()], ['https://example.com/pod.xml'])

    def test_defaults_without_a_section(self):
        self.conf('[feeds]\nhttps://example.com/feed.xml\n')
        self.assertEqual(rt.load_media_settings(),
                         {'path': os.path.expanduser('~/videos'), 'interval': 3600, 'ahead': 2, 'behind': None,
                          'grace': 24 * 3600, 'sleep': 0, 'ytdlp': [], 'screen': None,
                          'omdb_key': None, 'tmdb_key': None, 'omdb_daily_limit': 1000, 'mode': 'stream'})
        self.assertEqual(rt.load_media_sources(), [])

    def test_defaults_without_a_config_file(self):
        self.assertEqual(rt.load_media_settings()['ahead'], 2)
        self.assertEqual(rt.load_media_sources(), [])

    def test_settings_are_read_and_the_path_is_expanded(self):
        self.conf('[movies]\npath=~/shows\ninterval=30\nahead=4\n')
        self.assertEqual(rt.load_media_settings(), {'path': os.path.expanduser('~/shows'), 'interval': 1800, 'ahead': 4,
                                                    'behind': None, 'grace': 24 * 3600, 'sleep': 0, 'ytdlp': [], 'screen': None,
                                                    'omdb_key': None, 'tmdb_key': None, 'omdb_daily_limit': 1000, 'mode': 'stream'})

    def test_the_interval_has_a_minimum_and_ahead_a_range(self):
        self.conf('[movies]\ninterval=1\nahead=500\n')
        self.assertEqual(rt.load_media_settings()['interval'], 600)
        self.assertEqual(rt.load_media_settings()['ahead'], rt.MAX_MEDIA_AHEAD)
        self.conf('[movies]\nahead=-3\n')
        self.assertEqual(rt.load_media_settings()['ahead'], 0)  # 0 is allowed: download only on a click

    def test_unusable_numbers_fall_back_to_the_defaults(self):
        self.conf('[movies]\ninterval=often\nahead=\n')
        self.assertEqual((rt.load_media_settings()['interval'], rt.load_media_settings()['ahead']), (3600, 2))

    def test_comments_after_a_setting_are_ignored(self):
        self.conf('[movies]\nahead=3  # three\npath=/data/videos # here\n')
        self.assertEqual((rt.load_media_settings()['ahead'], rt.load_media_settings()['path']), (3, '/data/videos'))

    def test_sources_are_url_and_name_and_a_third_column_is_not_read(self):
        self.conf('[movies]\nahead=1\nhttps://archive.org/details/show|Some Series\n'
                  'https://example.com/pod.xml|A Podcast|newest\nhttps://example.com/other.xml\n'
                  'http://example.com/x.xml||oldest\n')
        self.assertEqual(rt.load_media_sources(), [
            ('https://archive.org/details/show', 'Some Series'),
            ('https://example.com/pod.xml', 'A Podcast'),
            ('https://example.com/other.xml', None),
            ('http://example.com/x.xml', None)])

    def test_a_url_with_a_query_string_is_a_source_not_a_setting(self):
        self.conf('[movies]\nhttps://example.com/feed?format=rss&x=1|Name\n')
        self.assertEqual(rt.load_media_sources(), [('https://example.com/feed?format=rss&x=1', 'Name')])

    def test_duplicates_and_lines_that_are_not_sources_are_skipped(self):
        self.conf('[movies]\nhttps://a.example/x|First\nhttps://a.example/x|Second\nnot a url\njust text\nname=value\n')
        self.assertEqual(rt.load_media_sources(), [('https://a.example/x', 'First')])

    def test_a_line_for_a_driver_or_plugin_is_a_source_too(self):
        self.conf('[movies]\nyt-dlp:https://vimeo.com/channels/x|Staff Picks|oldest\nmysite:show-1|My Show\n'
                  'mysite:show-1|again\nftp://a.example/x\n')
        self.assertEqual(rt.load_media_sources(), [
            ('yt-dlp:https://vimeo.com/channels/x', 'Staff Picks'),
            ('mysite:show-1', 'My Show'),
            ('ftp://a.example/x', None)])  # nothing reads them: the notice names them

    def test_settings_with_a_colon_in_their_value_are_not_sources(self):
        self.conf('[movies]\npath=/mnt/disk:1/videos\nytdlp=--proxy socks5://127.0.0.1:9050\n')
        self.assertEqual(rt.load_media_sources(), [])

    def test_extra_ytdlp_arguments_are_split_like_a_shell_would(self):
        self.conf('[movies]\nytdlp=-S res:720 --cookies-from-browser firefox --sub-langs "en,ro"\n')
        self.assertEqual(rt.load_media_settings()['ytdlp'],
                         ['-S', 'res:720', '--cookies-from-browser', 'firefox', '--sub-langs', 'en,ro'])

    def test_the_screen_is_width_x_height(self):
        for text in ('1366x768', '1366 x 768', '1366X768', ' 1920x1080 '):
            self.conf(f'[movies]\nscreen={text}\n')
            self.assertIsNotNone(rt.load_media_settings()['screen'], text)
        self.conf('[movies]\nscreen=1366x768\n')
        self.assertEqual(rt.load_media_settings()['screen'], (1366, 768))
        self.conf('[movies]\nscreen = 1920 x 1080  # the tv\n')
        self.assertEqual(rt.load_media_settings()['screen'], (1920, 1080))

    def test_the_screen_is_the_monitors_own_unless_it_says_a_size(self):
        for text in ('auto', '', 'big', '1366', '13x7', 'x768', '1366x', '1366x768x2', '-1366x768'):
            self.conf(f'[movies]\nscreen={text}\n')
            self.assertIsNone(rt.load_media_settings()['screen'], text)
        self.conf('[movies]\nahead=1\n')
        self.assertIsNone(rt.load_media_settings()['screen'])

    def test_a_screen_line_is_not_a_source(self):
        self.conf('[movies]\nscreen=1366x768\n')
        self.assertEqual(rt.load_media_sources(), [])

    def test_the_template_documents_the_screen(self):
        rt.ensure_config()
        self.assertIn('screen=<width>x<height>', open(rt.CONFIG_FILE).read())

    def test_unusable_ytdlp_arguments_are_none(self):
        self.conf('[movies]\nytdlp=--x "unclosed\n')
        self.assertEqual(rt.load_media_settings()['ytdlp'], [])
        self.conf('[movies]\nahead=1\n')
        self.assertEqual(rt.load_media_settings()['ytdlp'], [])

    def test_the_template_documents_the_section(self):
        rt.ensure_config()
        text = open(rt.CONFIG_FILE).read()
        for expected in ('[movies]', 'mode=stream|save', 'path=<folder>', 'ahead=<n>', 'tmdb_key=<API Read Access Token>', 'queue=<id of your TMDb list>'):
            self.assertIn(expected, text)
        self.assertEqual(rt.load_media_sources(), [])  # its examples are comments
        self.assertNotIn('engine=', text)
        self.assertNotIn('discovery=', text)
        self.assertNotIn('[media]', text)  # not as a header, not in the comments of [podcasts]


class TestTheMediaMode(TmpConfigCase):
    """docs/STREAM-PLAN.md, M2: `mode=` of [movies] says whether a title is played from its site or downloaded."""

    def mode(self, text):
        self.conf(text)
        return rt.load_media_settings()['mode']

    def setUp(self):
        super().setUp()
        self.logs = []
        patcher = mock.patch.object(rt, '_log', side_effect=self.logs.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        rt._unusable_media_modes.clear()
        self.addCleanup(rt._unusable_media_modes.clear)

    def test_the_default_is_stream_without_a_file_a_section_or_a_line(self):
        self.assertEqual(rt.load_media_settings()['mode'], 'stream')  # no file
        self.assertEqual(self.mode('[feeds]\nhttps://example.com/feed.xml\n'), 'stream')
        self.assertEqual(self.mode('[movies]\nahead=3\n'), 'stream')
        self.assertEqual(self.logs, [])

    def test_the_two_words_are_read_whatever_their_capitals_and_what_stands_around_them(self):
        for line, wanted in (('mode=save', 'save'), ('mode=stream', 'stream'), ('Mode = SAVE', 'save'), ('mode=  Stream  ', 'stream'),
                             ('mode=save # downloads, as before', 'save')):
            self.assertEqual(self.mode(f'[movies]\n{line}\n'), wanted, line)
        self.assertEqual(rt.DEFAULT_MEDIA_MODE, 'stream')
        self.assertEqual(rt.MEDIA_MODES, ('stream', 'save'))

    def test_a_value_that_is_neither_word_is_stream_and_the_log_says_so_once_for_each_value(self):
        for _ in range(3):
            self.assertEqual(self.mode('[movies]\nmode=download\n'), 'stream')
        self.assertEqual(len(self.logs), 1, self.logs)
        self.assertIn('mode=download', self.logs[0])
        self.assertIn('stream', self.logs[0])
        self.assertEqual(self.mode('[movies]\nmode=\n'), 'stream')  # (an empty value is not a word either)
        self.assertEqual(len(self.logs), 2, self.logs)
        self.assertEqual(self.mode('[movies]\nmode=download\n'), 'stream')
        self.assertEqual(len(self.logs), 2, self.logs)

    def test_an_edit_of_the_file_is_read_at_once_without_a_restart(self):
        self.assertEqual(self.mode('[movies]\nmode=save\n'), 'save')
        self.assertEqual(self.mode('[movies]\nmode=stream\n'), 'stream')
        self.assertEqual(self.mode('[movies]\nmode=save\nahead=1\n'), 'save')
        self.assertEqual(rt.media_mode(), 'save')

    def test_a_mode_line_of_another_section_is_not_this_setting(self):
        self.assertEqual(self.mode('[podcasts]\nmode=save\n[movies]\nahead=1\n'), 'stream')

    def test_a_new_file_says_what_the_setting_does_and_leaves_it_at_its_default(self):
        rt.ensure_config()
        text = open(rt.CONFIG_FILE).read()
        self.assertIn('# mode=stream|save', text)
        self.assertEqual(rt.load_media_settings()['mode'], 'stream')  # the line is a comment


class TestPodcastMode(TmpConfigCase):
    """`mode=` of [podcasts]: the same two words as [movies] has, read when it is asked."""

    def mode(self, text):
        self.conf(text)
        return rt.podcast_mode()

    def setUp(self):
        super().setUp()
        self.logs = []
        patcher = mock.patch.object(rt, '_log', side_effect=self.logs.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        rt._unusable_podcast_modes.clear()
        self.addCleanup(rt._unusable_podcast_modes.clear)

    def test_the_default_is_stream_without_a_file_a_section_or_a_line(self):
        self.assertEqual(rt.podcast_mode(), 'stream')  # no file
        self.assertEqual(self.mode('[feeds]\nhttps://example.com/feed.xml\n'), 'stream')
        self.assertEqual(self.mode('[podcasts]\nhttps://example.com/pod.xml|A podcast|keep=2\n'), 'stream')
        self.assertEqual(self.logs, [])

    def test_the_two_words_are_read_whatever_their_capitals_and_what_stands_around_them(self):
        for line, wanted in (('mode=save', 'save'), ('mode=stream', 'stream'), ('Mode = SAVE', 'save'), ('mode=  Stream  ', 'stream'),
                             ('mode=save # downloads, as before', 'save')):
            self.assertEqual(self.mode(f'[podcasts]\n{line}\n'), wanted, line)

    def test_a_value_that_is_neither_word_is_stream_and_the_log_says_so_once_for_each_value(self):
        for _ in range(3):
            self.assertEqual(self.mode('[podcasts]\nmode=download\n'), 'stream')
        self.assertEqual(len(self.logs), 1, self.logs)
        self.assertIn('mode=download in [podcasts]', self.logs[0])
        self.assertEqual(self.mode('[podcasts]\nmode=\n'), 'stream')
        self.assertEqual(len(self.logs), 2, self.logs)

    def test_an_edit_of_the_file_is_read_at_once_without_a_restart(self):
        self.assertEqual(self.mode('[podcasts]\nmode=save\n'), 'save')
        self.assertEqual(self.mode('[podcasts]\nmode=stream\n'), 'stream')

    def test_it_is_not_the_mode_of_movies_and_the_one_of_movies_is_not_it(self):
        self.assertEqual(self.mode('[movies]\nmode=save\n[podcasts]\nmode=stream\n'), 'stream')
        self.assertEqual(rt.media_mode(), 'save')
        self.assertEqual(self.mode('[movies]\nmode=stream\n[podcasts]\nmode=save\n'), 'save')
        self.assertEqual(rt.media_mode(), 'stream')
        self.assertEqual(self.mode('[movies]\nmode=save\n'), 'stream')  # a line of [movies] alone is not the podcasts'

    def test_the_line_is_not_a_podcast(self):
        self.conf('[podcasts]\nmode=save\nhttps://example.com/pod.xml|A podcast\n')
        self.assertEqual(rt.load_podcast_sources(), [('https://example.com/pod.xml', 'A podcast', None)])

    def test_taking_a_podcast_out_of_the_list_leaves_the_line(self):
        self.conf('[podcasts]\nmode=save\nhttps://example.com/pod.xml|A podcast\n')
        rt.remove_podcast_sources(['https://example.com/pod.xml'])
        with open(rt.CONFIG_FILE) as f:
            self.assertEqual(self.mode(f.read()), 'save')

    def test_a_new_file_says_what_the_setting_does_and_leaves_it_at_its_default(self):
        rt.ensure_config()
        with open(rt.CONFIG_FILE) as f:
            text = f.read()
        self.assertIn('# mode=stream|save stream plays an episode from its address', text.split('[podcasts]', 1)[1].split('[music]', 1)[0])
        self.assertEqual(rt.podcast_mode(), 'stream')  # the line is a comment


class TestTwitchQuality(TmpConfigCase):
    def test_channels_still_just_names(self):
        self.conf('[twitch]\nfoo\nbar||720p60\n')
        self.assertEqual(rt.load_twitch_channels(), ['foo', 'bar'])

    def test_qualities_parsed(self):
        self.conf('[twitch]\nfoo\nbar||720p60\nbaz||1080p60\n')
        self.assertEqual(rt.load_twitch_qualities(), {'bar': '720p60', 'baz': '1080p60'})

    def test_channel_without_quality_absent_from_qualities(self):
        self.conf('[twitch]\nfoo\n')
        self.assertEqual(rt.load_twitch_qualities(), {})


class TestTimerSettings(TmpConfigCase):
    def test_defaults(self):
        s = rt.load_timer_settings()
        self.assertEqual(s['max_seconds'], rt.DEFAULT_TIMER_MAX_MINUTES * 60)
        self.assertEqual(s['step_seconds'], rt.DEFAULT_TIMER_STEP_SECONDS)

    def test_custom_values(self):
        self.conf('[timer]\nmax=90\nstep=5\n')
        s = rt.load_timer_settings()
        self.assertEqual(s['max_seconds'], 90 * 60)
        self.assertEqual(s['step_seconds'], 5)

    def test_inline_comments_ignored(self):
        self.conf('[timer]\nmax=120 #minutes\nstep=5 #seconds\n')
        s = rt.load_timer_settings()
        self.assertEqual(s['max_seconds'], 120 * 60)
        self.assertEqual(s['step_seconds'], 5)

    def test_bad_values_fall_back_to_defaults(self):
        self.conf('[timer]\nmax=abc\nstep=-5\n')
        s = rt.load_timer_settings()
        self.assertEqual(s['max_seconds'], rt.DEFAULT_TIMER_MAX_MINUTES * 60)
        self.assertEqual(s['step_seconds'], rt.DEFAULT_TIMER_STEP_SECONDS)

    def test_partial_section_keeps_other_default(self):
        self.conf('[timer]\nmax=30\n')
        s = rt.load_timer_settings()
        self.assertEqual(s['max_seconds'], 30 * 60)
        self.assertEqual(s['step_seconds'], rt.DEFAULT_TIMER_STEP_SECONDS)


class TestYoutubeChannelsAndQualities(TmpConfigCase):
    def test_channels_case_preserved_dedup_case_insensitive(self):
        self.conf('[youtube]\n@SomeHandle\nchannel/UCxxxx||720p60\n@somehandle\n')
        self.assertEqual(rt.load_youtube_channels(), ['@SomeHandle', 'channel/UCxxxx'])

    def test_qualities_keyed_case_sensitive(self):
        self.conf('[youtube]\n@SomeHandle||1080p60\nchannel/UCxxxx||720p60\n')
        self.assertEqual(rt.load_youtube_qualities(),
                          {'@SomeHandle': '1080p60', 'channel/UCxxxx': '720p60'})

    def test_channel_without_quality_absent_from_qualities(self):
        self.conf('[youtube]\n@foo\n')
        self.assertEqual(rt.load_youtube_qualities(), {})


if __name__ == '__main__':
    unittest.main()


class TestConfigEditsFromSeveralThreads(TmpConfigCase):
    """A weather write and a Mute click are edits of config.conf from different threads."""

    def test_edits_of_different_sections_do_not_overwrite_each_other(self):
        import threading
        import time
        self.conf('[feeds]\n[mute]\n[twitch]\n[youtube]\n')
        names, per_thread = ['feeds', 'mute', 'twitch', 'youtube'], 10
        start = threading.Barrier(len(names))

        def work(name):
            start.wait()
            for i in range(per_thread):
                def transform(lines, i=i):
                    time.sleep(0.002)  # a slow edit: the read and the write are far apart
                    return lines + [f'{name}{i}\n']
                rt._edit_config_section(name, transform)

        threads = [threading.Thread(target=work, args=(n,)) for n in names]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        sections = rt._read_config_sections()
        for name in names:
            self.assertEqual(sections[name], [f'{name}{i}' for i in range(per_thread)], name)

    def test_no_temp_file_is_left_beside_the_config(self):
        self.conf('[feeds]\n')
        rt._edit_config_section('feeds', lambda lines: lines + ['https://x.example/rss\n'])
        self.assertEqual(os.listdir(self.dir), ['config.conf'])

    def test_a_write_that_fails_leaves_the_config_alone_and_no_temp_file(self):
        self.conf('[feeds]\nhttps://x.example/rss\n')
        with mock.patch.object(rt.os, 'replace', side_effect=OSError('read-only')):
            rt._edit_config_section('feeds', lambda lines: lines + ['https://y.example/rss\n'])  # best-effort: no error
        self.assertEqual(os.listdir(self.dir), ['config.conf'])
        with open(rt.CONFIG_FILE) as f:
            self.assertEqual(f.read(), '[feeds]\nhttps://x.example/rss\n')


class TestTheConfigIsParsedOncePerChange(TmpConfigCase):
    """`_read_config_sections` keeps a snapshot: config.conf is parsed once per change of the file, not once per reader
    (a rebuild of the popup asked for it 31 times)."""
    TEXT = '[feeds]\nhttps://a.example/x\n[movies]\npath=~/videos\n'

    def old_file(self, text):
        """The file, with a modification time an hour ago, so the snapshot of it can be trusted."""
        self.conf(text)
        st = os.stat(rt.CONFIG_FILE)
        os.utime(rt.CONFIG_FILE, ns=(st.st_atime_ns, st.st_mtime_ns - 3600 * 10**9))

    def counting(self):
        return mock.patch.object(rt, '_parse_config_text', wraps=rt._parse_config_text)

    def test_a_file_that_has_not_changed_is_read_and_parsed_once(self):
        self.old_file(self.TEXT)
        with self.counting() as parse, mock.patch('builtins.open', wraps=open) as opened:
            for _ in range(5):
                self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])
        self.assertEqual(parse.call_count, 1)
        self.assertEqual([c.args[0] for c in opened.call_args_list], [rt.CONFIG_FILE])

    def test_an_edit_shows_at_the_next_read(self):
        self.old_file(self.TEXT)
        self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])
        rt._edit_config_section('feeds', lambda lines: lines + ['https://b.example/y\n'])
        self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x', 'https://b.example/y'])

    def test_a_file_replaced_by_one_of_the_same_size_and_time_is_read_again(self):
        self.old_file(self.TEXT)
        rt._read_config_sections()
        st = os.stat(rt.CONFIG_FILE)
        other = rt.CONFIG_FILE + '.other'
        with open(other, 'w') as f:
            f.write(self.TEXT.replace('a.example', 'b.example'))  # the same length
        os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(other, rt.CONFIG_FILE)
        self.assertEqual(rt._read_config_sections()['feeds'], ['https://b.example/x'])

    def test_a_file_changed_a_moment_ago_is_checked_against_its_text_every_time(self):
        """Two edits can carry the same timestamp, so the signature of a young file is not enough."""
        self.conf('[feeds]\nhttps://a.example/x\n')
        fixed = mock.Mock(st_ino=7, st_size=26, st_mtime_ns=time.time_ns(), st_ctime_ns=time.time_ns())
        with mock.patch.object(rt.os, 'stat', return_value=fixed):
            self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])
            self.conf('[feeds]\nhttps://b.example/x\n')  # as long, and the stat says nothing changed
            self.assertEqual(rt._read_config_sections()['feeds'], ['https://b.example/x'])

    def test_a_file_changed_a_moment_ago_is_not_parsed_again_while_its_text_is_the_same(self):
        self.conf(self.TEXT)
        with self.counting() as parse:
            for _ in range(4):
                rt._read_config_sections()
        self.assertEqual(parse.call_count, 1)

    def test_an_old_file_is_not_read_again_while_its_signature_is_the_same(self):
        self.old_file('[feeds]\nhttps://a.example/x\n')
        fixed = mock.Mock(st_ino=7, st_size=26, st_mtime_ns=time.time_ns() - 3600 * 10**9, st_ctime_ns=time.time_ns() - 3600 * 10**9)
        with mock.patch.object(rt.os, 'stat', return_value=fixed), mock.patch('builtins.open', wraps=open) as opened:
            rt._read_config_sections()
            self.conf('[feeds]\nhttps://b.example/x\n')
            opened.reset_mock()
            self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])
        self.assertEqual(opened.call_count, 0)

    def test_another_file_is_never_answered_with_the_snapshot_of_this_one(self):
        self.old_file(self.TEXT)
        other = os.path.join(self.dir, 'other.conf')
        with open(other, 'w') as f:
            f.write(self.TEXT.replace('a.example', 'z.example'))
        fixed = mock.Mock(st_ino=7, st_size=len(self.TEXT), st_mtime_ns=time.time_ns() - 3600 * 10**9,
                          st_ctime_ns=time.time_ns() - 3600 * 10**9)
        with mock.patch.object(rt.os, 'stat', return_value=fixed):
            self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])
            with mock.patch.object(rt, 'CONFIG_FILE', other):
                self.assertEqual(rt._read_config_sections()['feeds'], ['https://z.example/x'])

    def test_what_a_caller_does_to_the_lists_is_not_kept(self):
        self.old_file(self.TEXT)
        rt._read_config_sections()['feeds'].append('https://mine.example/')  # the read that parsed the file
        rt._read_config_sections()['feeds'].append('https://mine.example/')  # a read from the snapshot
        self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x'])

    def test_a_file_that_goes_away_reads_as_no_sections(self):
        self.old_file(self.TEXT)
        rt._read_config_sections()
        os.remove(rt.CONFIG_FILE)
        sections = rt._read_config_sections()
        self.assertEqual(sections['feeds'], [])
        self.assertEqual(sections['movies'], [])

    def test_only_a_newline_ends_a_line(self):
        """U+2028 and U+0085 are part of a name, as they were when the file was read line by line."""
        self.old_file('[feeds]\nhttps://a.example/x | Two\u2028Lines\n')
        self.assertEqual(rt._read_config_sections()['feeds'], ['https://a.example/x | Two\u2028Lines'])

    def test_every_section_is_there_and_an_unknown_one_is_not(self):
        self.old_file('[feeds]\nhttps://a.example/x\n[nonsense]\nx\n')
        sections = rt._read_config_sections()
        self.assertEqual(sorted(sections), sorted(['feeds', 'mute', 'twitch', 'weather', 'timer', 'youtube', 'updates',
                                                   'launcher', 'actions', 'schedule', 'network', 'highlight', 'movies', 'catalogs', 'podcasts', 'music']))
        self.assertNotIn('nonsense', sections)


class TestPodcastSources(TmpConfigCase):
    def test_a_podcast_is_a_url_a_name_and_options(self):
        self.conf('[podcasts]\nhttps://example.com/pod.xml|A Podcast|keep=3\nhttps://example.com/other.xml\n'
                  'https://example.com/named.xml|Named\nhttps://example.com/opts.xml||keep=1\n')
        self.assertEqual(rt.load_podcast_sources(), [
            ('https://example.com/pod.xml', 'A Podcast', 3),
            ('https://example.com/other.xml', None, None),
            ('https://example.com/named.xml', 'Named', None),
            ('https://example.com/opts.xml', None, 1)])

    def test_keep_zero_is_allowed_and_means_download_only_on_a_click(self):
        self.conf('[podcasts]\nhttps://example.com/pod.xml|P|keep=0\n')
        self.assertEqual(rt.load_podcast_sources(), [('https://example.com/pod.xml', 'P', 0)])

    def test_a_keep_that_is_not_a_whole_number_is_ignored_and_a_big_one_is_cut(self):
        self.conf('[podcasts]\nhttps://a.example/x|A|keep=many\nhttps://b.example/x|B|keep=-2\nhttps://c.example/x|C|keep=500\n'
                  'https://d.example/x|D|keep=\n')
        self.assertEqual([k for _u, _n, k in rt.load_podcast_sources()], [None, None, rt.MAX_PODCAST_KEEP, None])

    def test_options_are_separated_by_spaces_or_commas_and_the_unknown_ones_are_ignored(self):
        self.conf('[podcasts]\nhttps://a.example/x|A|loud, keep=2 shiny\nhttps://b.example/x|B|KEEP=4\n')
        self.assertEqual([k for _u, _n, k in rt.load_podcast_sources()], [2, 4])

    def test_a_youtube_channel_and_a_yt_dlp_line_are_podcasts_too(self):
        self.conf('[podcasts]\nhttps://www.youtube.com/@SomeChannel|Some Channel|keep=1\nyt-dlp:https://vimeo.com/channels/x|Staff\n')
        self.assertEqual([u for u, _n, _k in rt.load_podcast_sources()],
                         ['https://www.youtube.com/@SomeChannel', 'yt-dlp:https://vimeo.com/channels/x'])

    def test_duplicates_and_lines_that_are_not_podcasts_are_skipped(self):
        self.conf('[podcasts]\nhttps://a.example/x|First\nhttps://a.example/x|Second\nnot a url\njust text\nkeep=3\n# https://c.example/x\n')
        self.assertEqual(rt.load_podcast_sources(), [('https://a.example/x', 'First', None)])

    def test_the_lines_of_media_are_not_podcasts(self):
        self.conf('[movies]\nhttps://example.com/pod.xml|A Podcast|newest\n')
        self.assertEqual(rt.load_podcast_sources(), [])

    def test_the_lines_of_podcasts_are_not_media_sources(self):
        self.conf('[podcasts]\nhttps://example.com/pod.xml|A Podcast\n')
        self.assertEqual(rt.load_media_sources(), [])

    def test_there_is_no_section_and_there_is_no_file(self):
        self.conf('[movies]\nahead=1\n')
        self.assertEqual(rt.load_podcast_sources(), [])
        os.remove(rt.CONFIG_FILE)
        self.assertEqual(rt.load_podcast_sources(), [])

    def test_the_template_documents_the_podcasts(self):
        rt.ensure_config()
        with open(rt.CONFIG_FILE) as f:
            text = f.read()
        self.assertIn('\n[podcasts]\n', text)
        self.assertIn('keep=<n>', text)
        self.assertEqual(rt.load_podcast_sources(), [])  # the examples are comments


class TestRemovePodcastSources(TmpConfigCase):
    CONFIG = ('# my config\n[movies]\nahead=1\nhttps://archive.org/details/film|The Film|oldest\n\n[podcasts]\n# the podcasts\n'
              'https://example.com/pod.xml|Podcast|keep=2\nhttps://example.com/other.xml\n# https://example.com/old.xml|Old\n\n'
              '[twitch]\nsomechannel\n')

    def text(self):
        with open(rt.CONFIG_FILE) as f:
            return f.read()

    def test_the_line_of_a_podcast_goes_and_everything_else_stays_as_it_was(self):
        self.conf(self.CONFIG)
        rt.remove_podcast_sources(['https://example.com/pod.xml'])
        self.assertEqual(self.text(), self.CONFIG.replace('https://example.com/pod.xml|Podcast|keep=2\n', ''))

    def test_several_podcasts_at_once_and_a_podcast_written_twice(self):
        self.conf('[podcasts]\nhttps://a.example/x|One\nhttps://b.example/x\nhttps://a.example/x|Two\nhttps://c.example/x\n')
        rt.remove_podcast_sources(['https://a.example/x', 'https://c.example/x'])
        self.assertEqual(self.text(), '[podcasts]\nhttps://b.example/x\n')

    def test_a_comment_that_mentions_a_podcast_is_not_a_podcast(self):
        self.conf(self.CONFIG)
        rt.remove_podcast_sources(['https://example.com/old.xml'])
        self.assertEqual(self.text(), self.CONFIG)

    def test_a_podcast_line_in_media_is_not_touched(self):
        self.conf('[movies]\nhttps://example.com/pod.xml|In media\n[podcasts]\nhttps://example.com/pod.xml|In podcasts\n')
        rt.remove_podcast_sources(['https://example.com/pod.xml'])
        self.assertEqual(self.text(), '[movies]\nhttps://example.com/pod.xml|In media\n[podcasts]\n')

    def test_nothing_to_take_out_leaves_the_file_alone_and_adds_no_section(self):
        self.conf('[movies]\nahead=1\n')
        before = os.stat(rt.CONFIG_FILE).st_mtime_ns
        rt.remove_podcast_sources(['https://example.com/pod.xml'])
        self.assertEqual(self.text(), '[movies]\nahead=1\n')
        self.assertEqual(os.stat(rt.CONFIG_FILE).st_mtime_ns, before)


class TestWhatTheOldMediaCodeLeftInMedia(TmpConfigCase):
    def test_nothing_is_left_in_a_new_config(self):
        self.assertEqual(rt.leftover_media_settings(), [])
        self.assertEqual(rt.leftover_media_sources(), [])
        self.conf('[movies]\ntmdb_key=abc\npath=~/videos\n')
        self.assertEqual((rt.leftover_media_settings(), rt.leftover_media_sources()), ([], []))

    def test_the_settings_of_the_old_code_are_named_in_config_order_once_each_in_any_case_and_with_a_comment(self):
        self.conf('[movies]\ndiscovery=imdb\nengine = NEW  # trying it\nDiscovery=again\ndiscovery_types=series\nqueue=123\n')
        self.assertEqual(rt.leftover_media_settings(), ['discovery', 'engine', 'discovery_types'])

    def test_a_setting_is_not_a_source(self):
        self.conf('[movies]\nengine=new\nqueue=123\n')
        self.assertEqual(rt.load_media_sources(), [])

    def test_the_source_lines_are_named_with_their_display_names(self):
        self.conf('[movies]\nhttps://archive.org/details/x|Some Series|oldest\nyt-dlp:https://example.com/c\n# https://a/commented\n')
        self.assertEqual(rt.leftover_media_sources(), [('https://archive.org/details/x', 'Some Series'), ('yt-dlp:https://example.com/c', None)])

    def test_a_line_in_another_section_does_not_count(self):
        self.conf('[podcasts]\nengine=new\n')
        self.assertEqual(rt.leftover_media_settings(), [])


class TestTheQueueList(TmpConfigCase):
    def test_none_without_a_line_and_the_number_with_one(self):
        self.assertIsNone(rt.queue_list_id())
        self.conf('[movies]\nqueue=8722388\n')
        self.assertEqual(rt.queue_list_id(), 8722388)

    def test_the_address_of_the_list_is_accepted_too(self):
        for text in ('https://www.themoviedb.org/list/8722388', 'https://www.themoviedb.org/list/8722388-my-queue',
                     'http://themoviedb.org/list/8722388?language=en'):
            self.conf(f'[movies]\nqueue={text}\n')
            self.assertEqual(rt.queue_list_id(), 8722388, text)

    def test_anything_else_is_none(self):
        for text in ('', 'abc', '12ab', 'https://example.com/list/5', '-5', 'list:5'):
            self.conf(f'[movies]\nqueue={text}\n')
            self.assertIsNone(rt.queue_list_id(), text)


class TestCatalogSources(TmpConfigCase):
    def test_trending_alone_without_a_line(self):
        self.assertEqual(rt.load_catalog_sources(), [('trending', 'Trending', None)])
        self.conf('[catalogs]\n# list:5|Commented\n\nnonsense\n')
        self.assertEqual(rt.load_catalog_sources(), [('trending', 'Trending', None)])

    def test_a_list_is_its_id_a_name_and_an_order(self):
        self.conf('[catalogs]\ntrending|Hot\nlist:8721821|My picks|vote_average.desc\nlist:77\n')
        self.assertEqual(rt.load_catalog_sources(), [('trending', 'Hot', None), ('list:8721821', 'My picks', 'vote_average.desc'),
                                                     ('list:77', 'list:77', None)])

    def test_naming_only_a_list_means_trending_is_not_listed(self):
        self.conf('[catalogs]\nlist:5|Only this\n')
        self.assertEqual(rt.load_catalog_sources(), [('list:5', 'Only this', None)])

    def test_a_catalog_that_is_there_twice_counts_once_and_case_does_not_matter(self):
        self.conf('[catalogs]\nTrending|First\nlist:5|One|release_date.asc\nLIST:5|Two\ntrending|Second\n')
        self.assertEqual(rt.load_catalog_sources(), [('trending', 'First', None), ('list:5', 'One', 'release_date.asc')])

    def test_an_order_that_is_not_one_of_tmdbs_forms_is_not_used(self):
        self.conf('[catalogs]\nlist:5|One|sideways\nlist:6|Two|Vote_Average.DESC\n')
        self.assertEqual(rt.load_catalog_sources(), [('list:5', 'One', None), ('list:6', 'Two', 'vote_average.desc')])

    def test_a_line_that_is_not_a_source_is_ignored(self):
        self.conf('[catalogs]\nlist:abc|No\nhttps://example.com/x|No\nlist:9|Yes\n')
        self.assertEqual(rt.load_catalog_sources(), [('list:9', 'Yes', None)])

    def test_the_template_explains_the_new_lines(self):
        rt.ensure_config()
        with open(rt.CONFIG_FILE) as handle:
            text = handle.read()
        for needle in ('[catalogs]', 'queue=<id of your TMDb list>', 'list:8721821|My picks|vote_average.desc'):
            self.assertIn(needle, text)
        self.assertEqual(rt.leftover_media_settings(), [])  # all of it a comment
        self.assertEqual(rt.load_catalog_sources(), [('trending', 'Trending', None)])


class TestMovingMediaToMovies(TmpConfigCase):
    """The first start with `[movies]`: the owner's `[media]` header is renamed once and nothing else in the file changes."""

    TEXT = (b'# my config\n[feeds]\nhttps://a.example/x|News\n\n[media]\n# the section [media] holds the series\npath=~/videos\n'
            b'tmdb_key=SECRET\n\n[podcasts]\n# ahead= of [media]\nhttps://example.com/pod.xml|Pod\n')

    def setUp(self):
        super().setUp()
        self.logs = []
        for name in ('_log', '_note'):  # what the app says, as a problem or as a note (log.py)
            patcher = mock.patch.object(rt, name, side_effect=self.logs.append)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.backup = rt.CONFIG_FILE + '.v1'

    def put(self, data, path=None):
        with open(path or rt.CONFIG_FILE, 'wb') as f:
            f.write(data)

    def get(self, path=None):
        with open(path or rt.CONFIG_FILE, 'rb') as f:
            return f.read()

    def failing_write_of(self, target):
        real = rt.write_atomic

        def write(path, writer, binary=False):
            if path == target:
                raise OSError('disk full')
            return real(path, writer, binary=binary)
        return mock.patch.object(rt, 'write_atomic', side_effect=write)

    def test_the_header_is_renamed_and_every_other_byte_of_the_file_stays(self):
        self.put(self.TEXT)
        self.assertEqual(rt.rename_media_section(), 'renamed')
        self.assertEqual(self.get(), self.TEXT.replace(b'\n[media]\n', b'\n[movies]\n', 1))  # the comments still say [media]
        self.assertEqual(rt.tmdb_key(), 'SECRET')

    def test_the_header_is_found_whatever_its_case_and_spacing(self):
        for header, renamed in ((b'[Media]', b'[movies]'), (b'[ media ]', b'[movies]'), (b'  [MEDIA]  ', b'  [movies]  '),
                                (b'[\tMedia\t]', b'[movies]')):
            with self.subTest(header=header):
                self.put(b'[feeds]\nx\n' + header + b'\ntmdb_key=k\n')
                self.assertEqual(rt.rename_media_section(), 'renamed')
                self.assertEqual(self.get(), b'[feeds]\nx\n' + renamed + b'\ntmdb_key=k\n')
                self.assertEqual(rt.tmdb_key(), 'k')
                os.remove(self.backup)

    def test_the_file_as_it_was_is_kept_as_v1(self):
        self.put(self.TEXT)
        rt.rename_media_section()
        self.assertEqual(self.get(self.backup), self.TEXT)
        self.assertEqual(len(self.logs), 1)
        self.assertIn('config.conf.v1', self.logs[0])

    def test_a_v1_that_is_already_there_is_never_written_over_and_the_header_is_renamed_all_the_same(self):
        self.put(b'the first', self.backup)
        self.put(self.TEXT)
        self.assertEqual(rt.rename_media_section(), 'renamed')
        self.assertEqual(self.get(self.backup), b'the first')
        self.assertEqual(self.get(), self.TEXT.replace(b'\n[media]\n', b'\n[movies]\n', 1))
        self.assertIn('already there', self.logs[0])

    def test_a_second_start_has_nothing_left_to_do(self):
        self.put(self.TEXT)
        rt.rename_media_section()
        after = self.get()
        self.logs.clear()
        self.assertIsNone(rt.rename_media_section())
        self.assertEqual((self.get(), self.get(self.backup), self.logs), (after, self.TEXT, []))

    def test_a_file_with_movies_only_neither_or_none_is_left_alone(self):
        for text in (b'[feeds]\nx\n\n[movies]\ntmdb_key=k\n', b'[feeds]\nx\n# [media]\n'):
            with self.subTest(text=text):
                self.put(text)
                self.assertIsNone(rt.rename_media_section())
                self.assertEqual((self.get(), os.path.exists(self.backup), self.logs), (text, False, []))
        os.remove(rt.CONFIG_FILE)
        self.assertIsNone(rt.rename_media_section())
        self.assertFalse(os.path.exists(rt.CONFIG_FILE))  # nothing is made

    def test_a_file_with_both_sections_is_left_alone_and_the_log_names_media_once(self):
        text = b'[media]\npath=/old\ntmdb_key=old\n\n[Movies]\npath=/new\n'
        self.put(text)
        self.assertEqual(rt.rename_media_section(), 'both')
        self.assertEqual((self.get(), os.path.exists(self.backup)), (text, False))
        self.assertEqual(len(self.logs), 1)
        self.assertIn('[media]', self.logs[0])
        self.assertEqual(rt.load_media_settings()['path'], '/new')
        self.assertIsNone(rt.tmdb_key())  # [media] is not read

    def test_line_ends_a_missing_last_newline_and_bytes_that_are_not_utf8_stay_as_they_were(self):
        text = b'[feeds]\r\nhttps://a.example/x\r\n# caf\xe9 \xff\r\n[media]\r\npath=/p\r\n[podcasts]\r# lone cr\r\n# no last newline'
        self.put(text)
        self.assertEqual(rt.rename_media_section(), 'renamed')
        self.assertEqual(self.get(), text.replace(b'[media]', b'[movies]', 1))
        self.assertEqual(self.get(self.backup), text)
        self.assertEqual(rt.load_media_settings()['path'], '/p')

    def test_a_file_whose_lines_end_in_a_lone_cr_is_read_the_way_the_reader_reads_it(self):
        self.put(b'[feeds]\rx\r[media]\rpath=/p\r')
        self.assertEqual(rt.rename_media_section(), 'renamed')
        self.assertEqual(self.get(), b'[feeds]\rx\r[movies]\rpath=/p\r')
        self.assertEqual(rt.load_media_settings()['path'], '/p')

    def test_a_section_that_is_in_the_file_twice_is_renamed_twice_and_still_reads_as_one(self):
        self.put(b'[media]\nahead=1\n[feeds]\nx\n[media]\npath=/p\n')
        rt.rename_media_section()
        self.assertEqual(self.get(), b'[movies]\nahead=1\n[feeds]\nx\n[movies]\npath=/p\n')
        self.assertEqual((rt.load_media_settings()['ahead'], rt.load_media_settings()['path']), (1, '/p'))

    def test_a_file_that_cannot_be_written_stays_as_it_was_and_the_log_says_so(self):
        self.put(self.TEXT)
        with self.failing_write_of(rt.CONFIG_FILE):
            self.assertEqual(rt.rename_media_section(), 'failed')
        self.assertEqual(self.get(), self.TEXT)
        self.assertEqual(len(self.logs), 1)
        self.assertIn('[movies]', self.logs[0])
        self.assertIsNone(rt.tmdb_key())  # so Find says what it says without a key

    def test_a_file_is_not_touched_when_its_copy_cannot_be_kept(self):
        self.put(self.TEXT)
        with self.failing_write_of(self.backup):
            self.assertEqual(rt.rename_media_section(), 'failed')
        self.assertEqual((self.get(), os.path.exists(self.backup)), (self.TEXT, False))

    def test_a_file_the_app_makes_has_nothing_to_rename(self):
        rt.ensure_config()
        self.assertIsNone(rt.rename_media_section())
        self.assertFalse(os.path.exists(self.backup))

    def test_every_reader_reads_movies_and_none_reads_media(self):
        body = ('{}\npath=/new\nahead=3\nomdb_key=ok\ntmdb_key=tk\nomdb_daily_limit=7\nqueue=55\nengine=new\n'
                'https://example.com/feed.xml|Old\n')
        self.conf(body.format('[movies]'))
        settings = rt.load_media_settings()
        self.assertEqual((settings['path'], settings['ahead'], settings['omdb_key'], settings['tmdb_key'], settings['omdb_daily_limit']),
                         ('/new', 3, 'ok', 'tk', 7))
        self.assertEqual((rt.tmdb_key(), rt.omdb_daily_limit(), rt.queue_list_id()), ('tk', 7, 55))
        self.assertEqual(rt.leftover_media_settings(), ['engine'])
        self.assertEqual(rt.leftover_media_sources(), [('https://example.com/feed.xml', 'Old')])
        self.assertEqual(rt.load_media_sources(), [('https://example.com/feed.xml', 'Old')])
        self.conf(body.format('[media]'))
        settings = rt.load_media_settings()
        self.assertEqual((settings['path'], settings['ahead'], settings['omdb_key'], settings['tmdb_key'], settings['omdb_daily_limit']),
                         (os.path.expanduser(rt.DEFAULT_MEDIA_PATH), rt.DEFAULT_MEDIA_AHEAD, None, None, rt.DEFAULT_OMDB_DAILY_LIMIT))
        self.assertEqual((rt.tmdb_key(), rt.queue_list_id(), rt.leftover_media_settings(), rt.leftover_media_sources(),
                          rt.load_media_sources()), (None, None, [], [], []))

    def test_the_app_does_it_at_its_start_before_anything_reads_the_config(self):
        tree = ast.parse((pathlib.Path(__file__).resolve().parent.parent / 'flux_tray' / 'app.py').read_text())
        init = next(f for c in tree.body if isinstance(c, ast.ClassDef) and c.name == 'FluxTray' for f in c.body
                    if isinstance(f, ast.FunctionDef) and f.name == '__init__')
        line = {n.func.id: n.lineno for n in ast.walk(init) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertIn('rename_media_section', line)
        self.assertLess(line['ensure_config'], line['rename_media_section'])
        for later in ('load_state', 'Providers', 'set_aside_old_media_files', '_open_media_db'):
            self.assertLess(line['rename_media_section'], line[later], later)
