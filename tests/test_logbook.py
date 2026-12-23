import unittest

from logbook import LogBook


class LogBookTests(unittest.TestCase):
    def sample(self, count, *lines):
        return dict(username='SampleAccount', logs=list(lines), _log_count=count, _log_source='dedicated')

    def test_baseline_reset_and_no_replays(self):
        b = LogBook()
        s = self.sample(8, 'preexisting')
        b.observe(123, s)
        self.assertEqual(b.public(s)['logs'], [])
        s = self.sample(10, 'preexisting', 'repeated', 'repeated')
        b.observe(123, s)
        b.observe(123, s)
        self.assertEqual(b.summary()['log_total'], 2)
        self.assertEqual(b.public(s)['logs'], ['repeated'] * 2)
        self.assertEqual(len(b.public(s)['log_seen_at']), 2)
        self.assertNotIn('_log_count', b.public(s))
        b.reset()
        b.observe(123, s)
        self.assertEqual(b.public(s)['logs'], [])
        self.assertEqual(b.summary()['log_total'], 0)
        self.assertIsNotNone(b.summary()['logs_reset_at'])
        s = self.sample(11, 'preexisting', 'repeated', 'repeated', 'after reset')
        b.observe(123, s)
        self.assertEqual(b.public(s)['logs'], ['after reset'])
        self.assertEqual(b.summary()['log_total'], 1)

    def test_gap_report_and_bounded_window(self):
        b = LogBook()
        b.observe(123, self.sample(1, 'baseline'))
        s = self.sample(80, *map(str, range(50)))
        b.observe(123, s)
        self.assertEqual(b.summary()['log_total'], 50)
        self.assertEqual(b.summary()['log_gaps'], 1)
        s = self.sample(81, *map(str, range(1, 51)))
        b.observe(123, s)
        self.assertEqual(b.summary()['log_total'], 51)
        self.assertEqual(len(b.public(s)['logs']), 50)
        b.observe(567, s)
        self.assertEqual(b.summary()['log_total'], 51)
        self.assertEqual(b.summary()['log_gaps'], 2)
