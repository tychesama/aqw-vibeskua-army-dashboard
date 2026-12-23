import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor import DiscoveryMonitor, parse_windows_listeners


class DiscoveryTests(unittest.TestCase):
    def test_windows_tcp_rows(self):
        text = '''  TCP    127.0.0.1:51201     0.0.0.0:0     LISTENING       101
  TCP    127.0.0.1:51201     127.0.0.1:55555   ESTABLISHED   999
  TCP    0.0.0.0:8088       0.0.0.0:0          LISTENING     102
  TCP    [::1]:51202        [::]:0             LISTENING     103
  UDP    127.0.0.1:51203    *:*                             104
'''
        self.assertEqual(parse_windows_listeners(text), {(101, 51201)})

    def test_six_workers_port_conflict_disappearance_and_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ports = {100 + i: 51000 + i for i in range(6)}
            for pid, port in ports.items():
                (root / f'{pid}.remote.txt').write_text(str(port))
            (root / 'host.remote.txt').write_text('100:8088')
            (root / '999.remote.txt').write_text(str(ports[100]))
            owners = set(ports.items())
            monitor = DiscoveryMonitor(root, lambda: owners)

            def status(port):
                return {'username': f'account-{port}', 'logged_in': True, 'playing': True,
                        'script_running': True, 'script_paused': False, 'script_logs': []}

            with patch('monitor.get_status', side_effect=status) as fetch:
                monitor.poll_once()
                snap = monitor.snapshot()
                self.assertEqual(snap['state'], 'fresh')
                self.assertEqual(len(snap['clients']), 6)
                self.assertEqual(fetch.call_count, 6)
                owners.remove((100, ports[100]))
                monitor.poll_once()
                by_name = {row['client']['username']: row['state'] for row in monitor.snapshot()['clients']}
                self.assertEqual(by_name['account-51000'], 'stale')
                self.assertEqual(list(by_name.values()).count('fresh'), 5)
                (root / '198.remote.txt').write_text(str(ports[100]))
                owners.add((198, ports[100]))
                monitor.poll_once()
                rows = monitor.snapshot()['clients']
                self.assertEqual(len(rows), 6)
                self.assertTrue(all(row['state'] == 'fresh' for row in rows))

    def test_two_live_registrations_for_same_account_show_once_and_block_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            owners = {(101,51201),(102,51202)}
            for pid,port in sorted(owners):
                (root / f'{pid}.remote.txt').write_text(str(port))
            monitor = DiscoveryMonitor(root,lambda: owners)

            def sample(pair, marker):
                return dict(username='Example' if pair[0] == 101 else 'EXAMPLE',
                            game_state='reported_online',script_state='running',script='Farm.cs')

            with patch.object(monitor,'_read',side_effect=sample):
                monitor.poll_once()
                row, = monitor.snapshot()['clients']
                self.assertEqual(row['state'],'fresh')
                self.assertTrue(row['duplicate_worker'])
                previous_key = row['worker_id']
                self.assertIsNone(monitor.command_target(previous_key))
                owners.remove((101,51201))
                monitor.poll_once()
                row, = monitor.snapshot()['clients']
                self.assertFalse(row['duplicate_worker'])
                self.assertEqual(monitor.command_target(row['worker_id']).pid,102)
                self.assertIsNone(monitor.command_target(previous_key))

    def test_discovery_failure_marks_existing_sample_stale(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '101.remote.txt').write_text('51201')
            owner = lambda: {(101, 51201)}
            monitor = DiscoveryMonitor(root, owner)
            with patch('monitor.get_status', return_value={'username':'Example', 'logged_in':True, 'playing':True, 'script_running':False, 'script_paused':False, 'script_logs':[]}):
                monitor.poll_once()
            monitor.listeners = lambda: (_ for _ in ()).throw(OSError('test'))
            monitor.poll_once()
            self.assertEqual(monitor.snapshot()['state'], 'stale')
