import unittest
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, Request

from app import request_performance_reset
from monitor import DiscoveryMonitor
from observations import GoldRate, Observations, PerformanceSession


def sample(**changes):
    return dict({'username':'Fixture','kills':100,'deaths':5,'quests_completed':20,'drops':300,
                 'gold':1000,'game_state':'reported_online'}, **changes)


class PerformanceTests(unittest.TestCase):
    def test_reset_and_rebuild_from_fresh_samples(self):
        stats = PerformanceSession()
        stats.observe(1, sample(), 0)
        stats.observe(1, sample(kills=110, gold=900), 10)
        stats.reset([(1, sample(kills=110, gold=900))], 10)
        view = stats.details(1, sample())
        self.assertEqual([view[k] for k in ('kills','deaths','quests_completed','drops','uptime_seconds')],[0]*5)
        self.assertIsNone(view['net_gpm'])
        self.assertIsNone(view['quests_per_minute'])
        stats.observe(1, sample(kills=113, deaths=6, quests_completed=22, drops=306, gold=880), 20)
        view = stats.details(1, sample())
        self.assertEqual([view[k] for k in ('kills','deaths','quests_completed','drops','uptime_seconds')],[3,1,2,6,10])
        self.assertEqual((view['net_gpm'],view['kills_per_minute']),(None,18.0))
        self.assertEqual(view['quests_per_minute'],12.0)

    def test_rolling_quests_wait_after_a_counter_reset(self):
        stats = Observations()
        for at, quests in [(0, 20), (5, 21), (10, 22), (15, 1), (20, 2), (25, 4)]:
            stats.observe(sample(quests_completed=quests,script_state='running',script='Farm.cs'),at)
            expected = {10:12.0,25:18.0}.get(at)
            self.assertEqual(stats.details(at)['quests_per_minute'],expected)

    def test_replacement_missing_metric_and_counter_reset_dont_invent_gains(self):
        stats = PerformanceSession()
        stats.reset([], 0)
        stats.observe(1, sample(kills=120, drops=None), 5)
        self.assertIsNone(stats.details(1, sample())['drops'])
        stats.observe(1, sample(kills=123), 15)
        stats.observe(1, sample(kills=1), 25)
        self.assertEqual(stats.details(1, sample())['kills'],3)
        stats.observe(2, sample(kills=900,gold=50000), 45)
        self.assertIsNone(stats.details(1, sample()))
        new = stats.details(2, sample())
        self.assertEqual((new['kills'],new['net_gpm'],new['uptime_seconds']),(3,None,20))
        stats.observe(2, sample(kills=901,gold=50010), 55)
        self.assertEqual(stats.details(2, sample())['kills'],4)


class PerformanceRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_fedora_reset_readback_is_independent_of_log_capture_and_raw_stats(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'42.remote.txt').write_text('8761')
            monitor = DiscoveryMonitor(root,lambda: {(42,8761)})
            app = SimpleNamespace(state=SimpleNamespace(monitor=monitor))

            def request(source):
                return Request({'type':'http','client':(source,4567),'scheme':'http','server':('192.168.56.246',8088),
                                'headers':[(b'host',b'192.168.56.246:8088'),(b'origin',b'http://192.168.56.246:8088'),
                                           (b'x-baseline-reset',b'confirmed')],'app':app})

            with patch.dict('os.environ',{'VIBESKUA_RESET_FROM':'192.168.56.1','VIBESKUA_SHOW_LOGS':'0'}), \
                 patch('monitor.monotonic',return_value=10) as clock, \
                 patch.object(monitor,'_read',return_value=sample(script_state='running',script='Farm.cs')) as read:
                monitor.poll_once()
                with self.assertRaises(HTTPException) as error:
                    await request_performance_reset(request('192.168.56.2'))
                self.assertEqual(error.exception.status_code,403)
                self.assertEqual(monitor.snapshot()['performance_generation'],0)

                response = await request_performance_reset(request('192.168.56.1'))
                snapshot = monitor.snapshot()
                self.assertEqual(json.loads(response.body)['performance_generation'],snapshot['performance_generation'])
                self.assertEqual(snapshot['clients'][0]['client']['performance']['kills'],0)
                self.assertEqual(snapshot['clients'][0]['client']['kills'],100)
                self.assertIsNone(snapshot['logs_reset_at'])
                clock.return_value = 20
                read.return_value = sample(kills=105,gold=1100,script_state='running',script='Farm.cs')
                monitor.poll_once()
                view = monitor.snapshot()['clients'][0]['client']
                self.assertEqual((view['performance']['kills_per_minute'],view['performance']['net_gpm']),(30.0,None))
                self.assertEqual((view['gold'],view['kills']),(1100,105))


class GoldRateTests(unittest.TestCase):
    def test_full_minute_ignores_placeholder_and_isolated_spike(self):
        stats = GoldRate()
        for at in range(0, 71, 5):
            stats.observe(at, 0 if at == 25 else 8_000_000 if at == 60 else 30_000 + 400 * at)
            if at < 70:
                self.assertIsNone(stats.rate())
        # A one-sample outlier can shift the median by one normal poll's gain,
        # but must not put the bogus 8M reading into the rate.
        self.assertAlmostEqual(stats.rate(),24_000,delta=2_000)
        stats.observe(90,99_000_000)
        self.assertIsNone(stats.rate())

    def test_baseline_reset_and_relogin_discard_old_gold_window(self):
        stats = PerformanceSession()
        stats.reset([(1,sample(gold=30_000,relogins=0))],0)
        for at in range(5, 71, 5):
            data = sample(gold=30_000 + 400 * at,relogins=0)
            stats.observe(1,data,at)
        self.assertEqual(stats.details(1,data)['net_gpm'],24_000)
        stats.observe(1,sample(gold=300_000,relogins=1),75)
        self.assertIsNone(stats.details(1,data)['net_gpm'])
        stats.reset([(1,data)],80)
        self.assertIsNone(stats.details(1,data)['net_gpm'])
