import unittest

from facade import rt


def playlist(*items):
    """mpv's playlist as `mpv_playlist` gives it; the entry written with a `*` is the one mpv is on."""
    return [{'filename': item.strip('*'), 'current': item.startswith('*')} for item in items]


class TestPlanSeason(unittest.TestCase):
    """The playlist holds the season of the playing episode, and the nearest episode on each side of it."""

    EPISODES = [{'id': n, 'season': 1 if n <= 3 else 2 if n <= 6 else 3} for n in range(1, 10)]
    KNOWN = {f'a{n}': n for n in range(1, 10)}

    def plan(self, items, skipped=()):
        return rt.plan_season(playlist(*items), self.KNOWN, self.EPISODES, set(skipped))

    def test_the_season_and_one_on_each_side_those_ahead_first_then_back(self):
        self.assertEqual(self.plan(['*a5']), {'remove': [], 'missing': [6, 7, 4, 3]})

    def test_the_first_season_has_nothing_before_it(self):
        self.assertEqual(self.plan(['*a1']), {'remove': [], 'missing': [2, 3, 4]})

    def test_going_into_the_next_season_takes_the_old_one_out_but_for_its_last(self):
        self.assertEqual(self.plan(['a1', 'a2', 'a3', '*a4']), {'remove': ['a1', 'a2'], 'missing': [5, 6, 7]})

    def test_going_back_into_the_season_before_brings_it_and_takes_the_later_one_out(self):
        self.assertEqual(self.plan(['*a3', 'a4', 'a5', 'a6', 'a7']), {'remove': ['a5', 'a6', 'a7'], 'missing': [2, 1]})

    def test_what_cannot_be_put_in_is_passed_over_also_at_the_edges(self):
        self.assertEqual(self.plan(['*a5'], skipped={4, 3, 7}), {'remove': [], 'missing': [6, 8, 2]})

    def test_when_mpv_is_on_something_else_there_is_no_plan(self):
        self.assertIsNone(self.plan(['a1', '*other']))
        self.assertIsNone(self.plan(['a1']))
        self.assertIsNone(self.plan([]))

    def test_where_an_entry_stands(self):
        entries, order = playlist('*a2', 'a4', 'other'), [e['id'] for e in self.EPISODES]
        self.assertEqual(rt.entry_to_stand_before(entries, self.KNOWN, order, 3), 'a4')
        self.assertEqual(rt.entry_to_stand_before(entries, self.KNOWN, order, 1), 'a2')
        self.assertIsNone(rt.entry_to_stand_before(entries, self.KNOWN, order, 9))


class TestStreamSession(unittest.TestCase):
    def test_it_knows_which_episode_each_address_plays_and_which_it_has_asked_for(self):
        session = rt.StreamSession('key')
        self.assertIsNone(session.episode_of('a1'))
        session.add('a1', 11)
        session.add('a2', 12)
        session.skipped.add(13)
        self.assertEqual((session.episode_of('a1'), session.episode_of('a2')), (11, 12))
        self.assertEqual(session.asked_for(), {11, 12, 13})

    def test_a_forgotten_address_is_not_known_but_its_episode_was_asked_for_only_while_it_is_in_the_list(self):
        session = rt.StreamSession('key')
        session.add('a1', 11)
        session.forget('a1')
        session.forget('never-added')
        self.assertIsNone(session.episode_of('a1'))
        self.assertEqual(session.asked_for(), set())

    def test_each_session_is_its_own(self):
        one, other = rt.StreamSession('k'), rt.StreamSession('k')
        one.add('a1', 1)
        self.assertIsNone(other.episode_of('a1'))
        self.assertIsNot(one.lock, other.lock)
