import unittest

from facade import rt


def playlist(*items):
    """mpv's playlist as `mpv_playlist` gives it; the entry written with a `*` is the one mpv is on."""
    return [{'filename': item.strip('*'), 'current': item.startswith('*')} for item in items]


class TestPlanWindow(unittest.TestCase):
    """docs/STREAM-PLAN.md, fork 6 and M3: `ahead` entries after the playing one, `behind` before it, the rest taken out."""

    KNOWN = {f'a{n}': n for n in range(1, 10)}

    def plan(self, items, ahead=2, behind=1, known=None):
        return rt.plan_window(playlist(*items), self.KNOWN if known is None else known, ahead, behind)

    def test_at_the_start_the_next_ahead_are_missing_and_nothing_is_removed(self):
        self.assertEqual(self.plan(['*a1']), {'remove': [], 'missing': 2, 'last': 1})

    def test_the_window_the_owner_described_is_complete_and_asks_for_nothing(self):
        self.assertEqual(self.plan(['a2', '*a3', 'a4', 'a5']), {'remove': [], 'missing': 0, 'last': 5})

    def test_going_on_removes_the_oldest_before_and_asks_for_one_more(self):
        self.assertEqual(self.plan(['a2', 'a3', '*a4', 'a5']), {'remove': ['a2'], 'missing': 1, 'last': 5})

    def test_going_on_twice_before_the_window_was_made_asks_for_both(self):
        self.assertEqual(self.plan(['a1', 'a2', '*a3']), {'remove': ['a1'], 'missing': 2, 'last': 3})
        self.assertEqual(self.plan(['a1', 'a2', 'a3', '*a4']), {'remove': ['a1', 'a2'], 'missing': 2, 'last': 4})

    def test_the_entries_beyond_behind_are_the_ones_furthest_from_the_playing_one(self):
        self.assertEqual(self.plan(['a1', 'a2', 'a3', '*a4', 'a5', 'a6'], behind=2)['remove'], ['a1'])
        self.assertEqual(self.plan(['a1', 'a2', 'a3', '*a4', 'a5', 'a6'], behind=1)['remove'], ['a1', 'a2'])

    def test_without_behind_nothing_is_ever_removed(self):
        self.assertEqual(self.plan(['a1', 'a2', 'a3', 'a4', '*a5'], behind=None)['remove'], [])

    def test_behind_zero_removes_everything_before_the_playing_one(self):
        self.assertEqual(self.plan(['a1', 'a2', '*a3'], behind=0)['remove'], ['a1', 'a2'])

    def test_ahead_zero_asks_for_nothing_and_the_last_is_the_playing_one(self):
        self.assertEqual(self.plan(['a1', '*a2'], ahead=0), {'remove': [], 'missing': 0, 'last': 2})

    def test_after_a_previous_nothing_is_asked_for_and_nothing_ahead_is_removed(self):
        plan = self.plan(['a3', '*a4', 'a5', 'a6'])
        self.assertEqual((plan['remove'], plan['missing']), ([], 0))
        plan = self.plan(['*a3', 'a4', 'a5', 'a6'])  # (back one more: three ahead, more than the window wants)
        self.assertEqual((plan['remove'], plan['missing'], plan['last']), ([], 0, 6))

    def test_an_entry_that_is_not_the_sessions_is_neither_counted_nor_removed(self):
        plan = self.plan(['other', 'a2', '*a3', 'also-other'], known={'a2': 2, 'a3': 3}, behind=0)
        self.assertEqual(plan, {'remove': ['a2'], 'missing': 2, 'last': 3})

    def test_when_mpv_is_on_something_else_there_is_no_plan(self):
        self.assertIsNone(self.plan(['a1', '*other', 'a2']))
        self.assertIsNone(self.plan(['a1', 'a2']))  # (on nothing)
        self.assertIsNone(self.plan([]))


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
