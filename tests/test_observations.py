import unittest
from unittest.mock import patch

from monitor import public_status, read_sample
from observations import Observations


class ObservationsTests(unittest.TestCase):
    def data(self, **changes):
        return dict({'username':'Example','game_state':'reported_online','script_state':'running',
                     'script':'farm.cs','kills':10,'deaths':5,'gold':500,'relogins':0}, **changes)

    def test_quest_status_exposes_only_bounded_active_names(self):
        status = dict(username='Example', logged_in=True, playing=True, script_running=True,
                      script_paused=False, script_logs=[], active_quests=[
                          {'id': 1, 'name': '  First  Quest ', 'requirements': ['not forwarded']},
                          {'id': 1, 'name': 'duplicate'}, {'id': 2, 'name': 'https://example.invalid/'},
                          {'id': True, 'name': 'invalid'}, None])
        self.assertEqual(public_status(status, None)['active_quests'], ['First Quest', 'Quest #2'])
        self.assertEqual(public_status(dict(status, playing=False), None)['active_quests'], [])

    def test_quest_done_only_after_confirmed_counter_increase(self):
        o = Observations()
        for time, count, age in [(0, 42, None), (5, 42, None), (10, 43, 0), (15, 43, 5), (20, 0, None)]:
            o.observe(self.data(quests_completed=count), time)
            self.assertEqual(o.details(time)['last_quest_age_seconds'], age)
        o.miss(25)
        o.observe(self.data(quests_completed=99), 30)
        self.assertIsNone(o.details(30)['last_quest_age_seconds'])

    def test_rate_death_and_persistence_through_outage(self):
        o = Observations()
        o.observe(self.data(), 100)
        self.assertIsNone(o.details(100)['last_death_age_seconds'])
        o.observe(self.data(kills=12, deaths=6, gold=480), 110)
        stats = o.details(112)
        self.assertEqual(stats['kills_per_minute'], 12)
        self.assertIsNone(stats['net_gpm'])
        self.assertEqual(stats['last_death_age_seconds'], 2)
        self.assertEqual(stats['script_run_seconds'], 10)
        o.miss(115)
        o.miss(120)
        self.assertEqual(o.details(121)['unreachable_age_seconds'], 6)
        o.observe(self.data(kills=30, deaths=7, gold=1500), 122)
        self.assertIsNone(o.details(122)['net_gpm'])
        self.assertEqual(o.details(122)['script_run_seconds'], 0)
        self.assertEqual(o.details(122)['last_death_age_seconds'], 12)

    def test_last_drop_only_moves_after_an_observed_drop(self):
        o = Observations()
        for time, drops, expected in [(0, 42, None),(5, 42, None),(10, 43, 0),(15, 43, 5),(20, 0, 10),(25, 1, 0)]:
            o.observe(self.data(drops=drops), time)
            self.assertEqual(o.details(time)['last_drop_age_seconds'], expected)
        o.miss(30)
        o.observe(self.data(drops=100),35)
        self.assertEqual(o.details(35)['last_drop_age_seconds'],10)
        o.observe(self.data(username='Another',drops=150),40)
        self.assertIsNone(o.details(40)['last_drop_age_seconds'])

    def test_logout_duration_relog_and_counter_reset(self):
        o = Observations()
        o.observe(self.data(), 100)
        o.observe(self.data(game_state='reported_offline', script_state='stopped'), 105)
        o.observe(self.data(game_state='reported_offline', script_state='stopped'), 110)
        self.assertEqual(o.details(112)['offline_age_seconds'], 7)
        o.observe(self.data(relogins=1, deaths=0, kills=0), 115)
        stats = o.details(115)
        self.assertIsNone(stats['offline_age_seconds'])
        self.assertIsNone(stats['last_death_age_seconds'])
        self.assertIsNone(stats['kills_per_minute'])

    def test_state_clock_does_not_reset_on_regular_samples(self):
        o = Observations()
        o.observe(self.data(), 100)
        o.observe(self.data(gold=700), 105)
        self.assertEqual((o.details(107)['worker_status'], o.details(107)['worker_status_age_seconds']), ('working', 7))
        o.observe(self.data(script_state='paused'), 110)
        o.observe(self.data(script_state='loaded'), 115)
        self.assertEqual((o.details(290)['worker_status'], o.details(290)['worker_status_age_seconds']), ('standby', 180))
        o.miss(292)
        o.miss(297)
        self.assertEqual((o.details(298)['worker_status'], o.details(298)['worker_status_age_seconds']), ('unreachable', 6))
        o.observe(self.data(game_state='reported_offline'), 300)
        self.assertEqual((o.details(303)['worker_status'], o.details(303)['worker_status_age_seconds']), ('logged-out', 3))

    @patch('monitor.read_worker_json')
    @patch('monitor.get_status')
    def test_logs_are_on_by_default_and_can_be_disabled(self, status, read):
        status.return_value = dict(username='Example',logged_in=True,playing=True,script_running=True,
                                   script_paused=False,script_logs=['fallback'],coins=24)
        read.return_value = {'success':True,'logs':['Arrived', 'password=hunter2', '[Watchdog] Tier 1']}
        with patch.dict('os.environ',{'VIBESKUA_SHOW_LOGS':'0'}):
            self.assertNotIn('logs',read_sample(1234,None))
        read.assert_not_called()
        with patch.dict('os.environ',{},clear=True):
            sample = read_sample(1234,None)
        read.assert_called_once_with(1234,'/api/logs/script')
        self.assertEqual(sample['logs'],['Arrived','[redacted]','[Watchdog] Tier 1'])
        self.assertEqual(sample['coins'],24)
