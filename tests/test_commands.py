import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException, Request

from app import send_commands
from commands import CommandRunner, run_worker
from monitor import DiscoveryMonitor


class WorkerCommandTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.status = dict(username='Fixture',logged_in=True,playing=True,script_running=True,
                           script_paused=True,loaded_script='Farm.cs',loaded_script_path=r'C:\Skua\Farm.cs',script_logs=[],relogins=4,map='battleon')
        self.fail_stop = False
        self.switch_after_stop = False
        self.successful_relogin = True
        self.successful_home = True
        test = self

        class Worker(BaseHTTPRequestHandler):
            def send(self, result):
                payload = json.dumps(result).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json'); self.end_headers(); self.wfile.write(payload)

            def do_GET(self):
                self.send(test.status)

            def do_POST(self):
                test.calls.append((self.path,self.rfile.read(int(self.headers['Content-Length']))))
                if self.path == '/api/scripts/stop':
                    if test.fail_stop:
                        self.send({'success':False}); return
                    test.status['script_running'] = False
                    if test.switch_after_stop:
                        test.status['username'] = 'DifferentAccount'
                if self.path == '/api/scripts/start':
                    test.status.update(script_running=True,script_paused=False)
                if self.path == '/api/player/relog' and test.successful_relogin:
                    test.status.update(logged_in=True,playing=True,relogins=5,script_running=False,script_paused=False)
                if self.path == '/api/packet/send' and test.successful_home:
                    test.status['map'] = 'house'
                self.send({'success':True,'message':'never expose raw messages'})

            def log_message(self,*_):
                pass

        worker = ThreadingHTTPServer(('127.0.0.1',0),Worker)
        threading.Thread(target=worker.serve_forever,daemon=True).start()
        self.addCleanup(worker.server_close)
        self.addCleanup(worker.shutdown)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.marker = root / '123.remote.txt'
        self.marker.write_text(str(worker.server_port))
        self.owners = {(123,worker.server_port)}
        self.monitor = DiscoveryMonitor(root,lambda: self.owners)
        self.monitor.poll_once()
        self.key = self.monitor.snapshot()['clients'][0]['worker_id']
        self.target = self.monitor.command_target(self.key)

    def test_relogin_for_online_worker_and_cooldown(self):
        runner = CommandRunner(self.monitor)
        self.assertEqual(runner.run('login',[self.key])[0]['state'],'confirmed')
        self.assertEqual(runner.run('login',[self.key])[0]['state'],'skipped')
        self.assertEqual(self.calls,[('/api/player/relog',b'{}'),('/api/scripts/start',b'{}')])
        self.assertEqual(runner.status()['phases'][self.key],'Settling…')

    def test_relogin_accepted_but_no_reconnect_never_starts(self):
        self.successful_relogin = False
        with patch('commands.monotonic',side_effect=[0, 0, 36]), patch('commands.sleep'):
            self.assertEqual(run_worker(self.target,'login',self.monitor.listeners)['state'],'uncertain')
        self.assertEqual(self.calls,[('/api/player/relog',b'{}')])

    def test_stop_and_home_sends_only_verified_accounts_house(self):
        stages = []
        self.assertEqual(run_worker(self.target,'stop',self.monitor.listeners,stages.append)['state'],'confirmed')
        self.assertEqual(self.calls[0],('/api/scripts/stop',b'{}'))
        self.assertEqual(self.calls[1][0],'/api/packet/send')
        self.assertEqual(json.loads(self.calls[1][1]),{'packet':'%xt%zm%house%1%Fixture%'})
        self.assertEqual(stages,['Stopping script…','Going home…'])

    def test_failed_stop_never_sends_home(self):
        self.fail_stop = True
        self.assertEqual(run_worker(self.target,'stop',self.monitor.listeners)['state'],'uncertain')
        self.assertEqual(self.calls,[('/api/scripts/stop',b'{}')])

    def test_reset_stops_goes_home_then_starts(self):
        stages = []
        self.assertEqual(run_worker(self.target,'reset',self.monitor.listeners,stages.append)['state'],'confirmed')
        self.assertEqual([route for route,_ in self.calls],['/api/scripts/stop','/api/packet/send','/api/scripts/start'])
        self.assertEqual(stages,['Stopping script…','Going home…','Starting script…'])

    def test_reset_does_not_start_when_home_is_unconfirmed(self):
        self.successful_home = False
        with patch('commands.sleep'):
            outcome = run_worker(self.target,'reset',self.monitor.listeners)
        self.assertEqual(outcome['state'],'uncertain')
        self.assertIn('Start was not sent',outcome['message'])
        self.assertEqual([route for route,_ in self.calls],['/api/scripts/stop','/api/packet/send'])

    def test_reset_without_loaded_script_sends_nothing(self):
        self.status.update(loaded_script='',loaded_script_path='')
        self.assertEqual(run_worker(self.target,'reset',self.monitor.listeners)['state'],'skipped')
        self.assertEqual(self.calls, [])

    def test_start_forces_restart_of_paused_worker(self):
        result = run_worker(self.target,'start',self.monitor.listeners)
        self.assertEqual(result['state'],'confirmed')
        self.assertEqual(self.calls,[('/api/scripts/stop',b'{}'),('/api/scripts/start',b'{}')])
        self.assertNotIn('never expose', json.dumps(result))

    def test_stop_rejection_never_sends_start(self):
        self.fail_stop=True
        self.assertEqual(run_worker(self.target,'start',self.monitor.listeners)['state'],'uncertain')
        self.assertEqual(self.calls,[('/api/scripts/stop',b'{}')])

    def test_changed_identity_after_stop_never_sends_start(self):
        self.switch_after_stop=True
        self.assertEqual(run_worker(self.target,'start',self.monitor.listeners)['state'],'uncertain')
        self.assertEqual(self.calls,[('/api/scripts/stop',b'{}')])

    def test_outage_invalidates_old_selection(self):
        owners=set(self.owners)
        self.owners.clear();self.monitor.poll_once()
        self.owners.update(owners);self.monitor.poll_once()
        result=CommandRunner(self.monitor).run('login',[self.key])[0]
        self.assertEqual(result['state'],'skipped')
        self.assertEqual(self.calls,[])


class CommandRouteTests(unittest.IsolatedAsyncioTestCase):
    def request(self,runner,*,scheme='http',host='127.0.0.1',sender='127.0.0.1',origin=None,token=b'fixture-only-password',data=None):
        payload=json.dumps(data or {'action':'login','targets':['abcdefghijklmnop']}).encode()
        headers=[(b'host',f'{host}:8765'.encode()),(b'origin',(origin or f'{scheme}://{host}:8765').encode()),
                 (b'authorization',b'Bearer '+token),(b'content-length',str(len(payload)).encode())]
        app=SimpleNamespace(state=SimpleNamespace(command_runner=runner,command_passphrase=b'fixture-only-password'))
        async def receive():
            return {'type':'http.request','body':payload,'more_body':False}
        return Request({'type':'http','method':'POST','headers':headers,'client':(sender,4500),'server':(host,8765),'scheme':scheme,'app':app,'path':'/api/commands'},receive)

    async def test_rejects_remote_plaintext_bad_origin_and_wrong_passphrase(self):
        runner=Mock()
        for req,status in [(self.request(runner,host='192.168.56.246',sender='192.168.56.1'),403),
                           (self.request(runner,origin='http://other.invalid'),403),
                           (self.request(runner,token=b'wrong-password'),401),
                           (self.request(runner,data={'action':'start','targets':['abcdefghijklmnop'],'path':'evil'}),400),
                           (self.request(None),403)]:
            with self.assertRaises(HTTPException) as error:
                await send_commands(req)
            self.assertEqual(error.exception.status_code,status)
        runner.run.assert_not_called()

    async def test_accepts_local_or_remote_tls_with_matching_origin(self):
        runner=Mock()
        runner.run.return_value=[]
        for req in (self.request(runner),self.request(runner,scheme='https',host='192.168.56.246',sender='192.168.56.1')):
            response=await send_commands(req)
            self.assertEqual(response.status_code,200)
        self.assertEqual(runner.run.call_count,2)
