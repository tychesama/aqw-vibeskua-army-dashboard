import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from monitor import DiscoveryMonitor, Monitor, WorkerTarget


class WorkerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('VIBESKUA_SHOW_LOGS', None)
        self.status = {
            'username': 'TestAccount', 'logged_in': True, 'playing': True,
            'script_running': True, 'script_paused': False,
            'server': 'TestServer', 'map': 'battleon-1234', 'cell': 'Enter',
            'loaded_script': 'C:/private/' + 'a' * 170 + '/Farm.cs',
            'gold': 12, 'kills': 4, 'deaths': 1,
            'recent_chat': ['secret'], 'loaded_script_path': 'C:/private',
            'script_logs': ['secret log'],
        }
        self.requests = []
        owner = self

        class Worker(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append(self.path)
                body = json.dumps(owner.status).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        worker = ThreadingHTTPServer(('127.0.0.1', 0), Worker)
        thread = threading.Thread(target=worker.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(worker.server_close)
        self.addCleanup(worker.shutdown)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.marker = Path(temp.name) / '123.remote.txt'
        self.marker.write_text(str(worker.server_port))
        self.monitor = Monitor(WorkerTarget(self.marker, 'TestAccount'))

    def test_live_pause_and_reported_disconnect(self):
        self.monitor.poll_once()
        first = self.monitor.snapshot()
        self.assertEqual(first['state'], 'fresh')
        self.assertEqual(first['client']['script_state'], 'running')
        self.assertEqual(first['client']['game_state'], 'reported_online')
        self.assertEqual(first['client']['gold'], 12)
        self.assertEqual(self.requests, ['/api/status', '/api/logs/script'])
        for secret in ('recent_chat', 'C:/private', 'secret log'):
            self.assertNotIn(secret, json.dumps(first))
        self.status['script_paused'] = True
        self.monitor.poll_once()
        self.assertEqual(self.monitor.snapshot()['client']['script_state'], 'paused')
        self.status.update(logged_in=False, playing=False, script_running=False)
        self.monitor.poll_once()
        self.assertEqual(self.monitor.snapshot()['client']['game_state'], 'reported_offline')
        self.assertEqual(self.monitor.snapshot()['client']['script_state'], 'loaded')

    def test_wrong_account_and_missing_marker_keep_last_good_stale(self):
        self.monitor.poll_once()
        self.status.update(username='WrongAccount', gold=50)
        self.monitor.poll_once()
        stale = self.monitor.snapshot()
        self.assertEqual(stale['state'], 'stale')
        self.assertEqual(stale['client']['gold'], 12)
        self.assertNotIn('WrongAccount', json.dumps(stale))
        self.marker.unlink()
        self.monitor.poll_once()
        self.assertEqual(self.monitor.snapshot()['state'], 'stale')
        self.assertEqual(self.requests, ['/api/status', '/api/logs/script', '/api/status'])

    def test_refuses_gateway_style_fallback(self):
        self.status.pop('script_logs')
        self.monitor.poll_once()
        self.assertEqual(self.monitor.snapshot()['state'], 'unreachable')
        self.assertIsNone(self.monitor.snapshot()['client'])

    def test_rejects_marker_change_until_restart(self):
        self.monitor.poll_once()
        self.marker.write_text('1')
        self.monitor.poll_once()
        self.assertEqual(self.monitor.snapshot()['state'], 'stale')
        self.assertEqual(self.requests, ['/api/status', '/api/logs/script'])

    def test_no_target_is_unconfigured(self):
        self.assertEqual(Monitor(None).snapshot()['state'], 'unconfigured')

    def test_discovery_fetches_over_real_loopback(self):
        owners = {(123, int(self.marker.read_text()))}
        monitor = DiscoveryMonitor(self.marker.parent, lambda: owners)
        monitor.poll_once()
        snap = monitor.snapshot()
        self.assertEqual(snap['mode'], 'automatic')
        self.assertEqual(snap['clients'][0]['client']['username'], 'TestAccount')
        self.assertEqual(self.requests, ['/api/status', '/api/logs/script'])


if __name__ == '__main__':
    unittest.main()
