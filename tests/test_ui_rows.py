import unittest

from facade import rt


class TestDescribeError(unittest.TestCase):
    def test_a_message_from_a_driver_is_kept(self):
        self.assertEqual(rt.describe_media_error(ValueError('could not read x')), 'could not read x')
        self.assertEqual(rt.describe_media_error(rt.NoProvider('no source handler for y')), 'no source handler for y')

    def test_other_errors_name_their_kind(self):
        self.assertEqual(rt.describe_media_error(OSError('boom')), 'OSError: boom')
        self.assertEqual(rt.describe_media_error(TimeoutError()), 'TimeoutError')

    def test_an_empty_value_error_still_says_something(self):
        self.assertEqual(rt.describe_media_error(ValueError()), 'ValueError')

    def test_long_messages_are_cut(self):
        self.assertEqual(len(rt.describe_media_error(ValueError('x' * 1000))), 300)


if __name__ == '__main__':
    unittest.main()
