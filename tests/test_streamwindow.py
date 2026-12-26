import unittest

from facade import rt


def playlist(*items):
    """mpv's playlist as `mpv_playlist` gives it; the entry written with a `*` is the one mpv is on."""
    return [{'filename': item.strip('*'), 'current': item.startswith('*')} for item in items]


class TestPlanNeighbours(unittest.TestCase):
    """The playlist holds the episode before the playing one and the one after it."""

    ORDER = [1, 2, 3, 4, 5]
    KNOWN = {f'a{n}': n for n in ORDER}

    def plan(self, items, skipped=()):
        return rt.plan_neighbours(playlist(*items), self.KNOWN, self.ORDER, set(skipped))

    def test_the_one_after_first_then_the_one_before(self):
        self.assertEqual(self.plan(['*a3']), {'remove': [], 'missing': [4, 2]})
        self.assertEqual(self.plan(['*a1']), {'remove': [], 'missing': [2]})
        self.assertEqual(self.plan(['*a5']), {'remove': [], 'missing': [4]})

    def test_a_move_takes_out_the_far_one_and_asks_for_the_new_neighbour(self):
        self.assertEqual(self.plan(['a2', 'a3', '*a4']), {'remove': ['a2'], 'missing': [5]})
        self.assertEqual(self.plan(['*a2', 'a3', 'a4']), {'remove': ['a4'], 'missing': [1]})

    def test_one_that_cannot_be_put_in_is_not_replaced_by_one_further_away(self):
        self.assertEqual(self.plan(['*a3'], skipped={4}), {'remove': [], 'missing': [2]})

    def test_when_mpv_is_on_something_else_there_is_no_plan(self):
        for items in (['a1', '*other'], ['a1'], []):
            self.assertIsNone(self.plan(items))

    def test_where_an_entry_stands(self):
        entries = playlist('*a2', 'a4', 'other')
        self.assertEqual(rt.entry_to_stand_before(entries, self.KNOWN, self.ORDER, 3), 'a4')
        self.assertEqual(rt.entry_to_stand_before(entries, self.KNOWN, self.ORDER, 1), 'a2')
        self.assertIsNone(rt.entry_to_stand_before(entries, self.KNOWN, self.ORDER, 5))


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
