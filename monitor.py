"""Read VibeSkua tab workers over loopback, explicitly or by Windows discovery."""

import json
import os
import re
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from threading import Lock
from time import monotonic

from logbook import LogBook
from observations import Observations, PerformanceSession

POLL_SECONDS = 5
MAX_RESPONSE = 2 * 1024 * 1024
MAX_WORKERS = 24
STALE_RETENTION = 90


@dataclass(frozen=True)
class WorkerTarget:
    marker: Path
    username: str


@dataclass(frozen=True)
class CommandTarget:
    key: str
    username: str
    pid: int
    port: int
    marker: Path


def read_port(marker):
    with marker.open(encoding='ascii') as file:
        value = file.read(32).strip()
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError('Invalid worker port')
    return int(value)


def get_status(port):
    return read_worker_json(port, '/api/status')


def read_worker_json(port, path):
    conn = HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        conn.request('GET', path, headers={'Accept': 'application/json'})
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != 'application/json':
            raise ValueError('Unexpected worker response')
        body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise ValueError('Worker response exceeded the size limit')
        return json.loads(body)
    finally:
        conn.close()


def public_status(data, expected_username):
    if not isinstance(data, dict) or not isinstance(data.get('script_logs'), list):
        raise ValueError('Payload does not match the inspected worker schema')
    username = data.get('username')
    if not isinstance(username, str) or not username.strip() or len(username) > 160:
        raise ValueError('Missing worker account')
    username = username.strip()
    if expected_username is not None and username.casefold() != expected_username.casefold():
        raise ValueError('Worker account does not match')
    for key in ('logged_in', 'playing', 'script_running', 'script_paused'):
        if type(data.get(key)) is not bool:
            raise ValueError('Missing worker state')

    def text(key):
        value = data.get(key)
        return value.strip()[:160] or None if isinstance(value, str) else None

    def count(key):
        value = data.get(key)
        return value if type(value) is int and 0 <= value <= 2**53 - 1 else None

    script_value = data.get('loaded_script')
    script = None
    if isinstance(script_value, str):
        script = script_value.replace('\\', '/').rsplit('/', 1)[-1].strip()[:160] or None
    script_state = ('paused' if data['script_paused'] else 'running') if data['script_running'] else ('loaded' if script else 'stopped')
    game_state = 'reported_online' if data['logged_in'] and data['playing'] else ('reported_logged_in' if data['logged_in'] else 'reported_offline')
    active_quests = []
    reported_quests = data.get('active_quests')
    if game_state == 'reported_online' and isinstance(reported_quests, list):
        seen = set()
        for quest in reported_quests[:64]:
            if not isinstance(quest, dict):
                continue
            quest_id, name = quest.get('id'), quest.get('name')
            if type(quest_id) is not int or not 0 < quest_id <= 2**31 - 1 or quest_id in seen:
                continue
            seen.add(quest_id)
            name = ' '.join(name.split())[:160] if isinstance(name, str) else ''
            active_quests.append(name if name and not LOG_SENSITIVE.search(name) else f'Quest #{quest_id}')
    return {
        'username': username, 'game_state': game_state, 'script_state': script_state,
        'script': script, 'server': text('server'), 'map': text('map'),
        'cell': text('cell'), 'gold': count('gold'), 'kills': count('kills'),
        'deaths': count('deaths'), 'class_name': text('current_class'),
        'class_rank': count('class_rank'), 'room_id': count('room_id'),
        'coins': count('coins'), 'relogins': count('relogins'), 'drops': count('drops'),
        'quests_completed': count('quests_completed'), 'uptime_seconds': count('uptime_seconds'),
        'active_quests': active_quests,
    }


LOG_SENSITIVE = re.compile(r'password|passwd|credential|webhook|authorization|bearer\s|https?://|(?:access|auth|refresh|api)[ _-]?(?:token|key)|secret|token\s*[:=]', re.I)


def logs_enabled():
    return os.getenv('VIBESKUA_SHOW_LOGS', '1') == '1'


def read_sample(port, expected_username):
    status = get_status(port)
    data = public_status(status, expected_username)
    if logs_enabled():
        lines = status['script_logs']
        data['_log_source'] = 'status'
        try:
            response = read_worker_json(port, '/api/logs/script')
            if isinstance(response, dict) and response.get('success') is True and isinstance(response.get('logs'), list):
                lines = response['logs']
                data['_log_source'] = 'dedicated'
                count = response.get('count')
                if type(count) is int and count >= 0:
                    data['_log_count'] = count
        except (OSError, ValueError, HTTPException):
            pass
        data['logs'] = ['[redacted]' if LOG_SENSITIVE.search(line) else line.strip()[:500]
                        for line in lines[-50:] if isinstance(line, str) and line.strip()]
    return data


class Monitor:
    def __init__(self, target):
        self.target = target
        self._lock = Lock()
        self._port = None
        self._client = None
        self._last_success = None
        self._failed = False
        self._observations = Observations()
        self._logs = LogBook()
        self._performance = PerformanceSession()

    def reset_performance(self):
        with self._lock:
            now = monotonic()
            samples = [(self._port, self._client)] if self._client is not None and not self._failed and now - self._last_success < 2 * POLL_SECONDS else []
            return self._performance.reset(samples, now)

    def reset_logs(self):
        with self._lock:
            self._logs.reset()

    def poll_once(self):
        if self.target is None:
            return
        try:
            port = read_port(self.target.marker)
            if self._port is not None and port != self._port:
                raise ValueError('Worker changed; explicit reselection required')
            client = read_sample(port, self.target.username)
            if read_port(self.target.marker) != port:
                raise ValueError('Worker marker changed during the request')
        except (OSError, ValueError, HTTPException):
            with self._lock:
                self._failed = True
                self._observations.miss(monotonic())
                if self._client is not None:
                    self._performance.miss(self._port, self._client)
            return
        with self._lock:
            self._port = port
            self._client = client
            self._last_success = monotonic()
            self._observations.observe(client, self._last_success)
            self._performance.observe(port, client, self._last_success)
            self._logs.observe(port, client)
            self._failed = False

    def snapshot(self):
        with self._lock:
            now = monotonic()
            age = None if self._last_success is None else now - self._last_success
            if self.target is None:
                state = 'unconfigured'
            elif age is None:
                state = 'unreachable' if self._failed else 'waiting'
            else:
                state = 'stale' if self._failed or age >= 2 * POLL_SECONDS else 'fresh'
            return {
                'state': state,
                'sample_age_seconds': None if age is None else int(age),
                'client': None if self._client is None else {**self._logs.public(self._client), **self._observations.details(now),
                          'performance': self._performance.details(self._port, self._client)},
                'performance_generation': self._performance.generation,
                **self._logs.summary(),
            }


def parse_windows_listeners(output):
    owners = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) != 5 or fields[0] != 'TCP' or fields[2] != '0.0.0.0:0':
            continue
        match = re.fullmatch(r'127\.0\.0\.1:([0-9]{1,5})', fields[1])
        if match and fields[-1].isascii() and fields[-1].isdigit():
            owners.add((int(fields[-1]), int(match[1])))
    return owners


def windows_listeners():
    command = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'netstat.exe'
    try:
        result = subprocess.run([str(command), '-a', '-n', '-o', '-p', 'tcp'], capture_output=True,
                                timeout=3, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.SubprocessError as error:
        raise OSError('Could not read Windows TCP listeners') from error
    return parse_windows_listeners(result.stdout.decode('ascii', errors='replace'))


class DiscoveryMonitor:
    def __init__(self, directory, listeners=windows_listeners):
        self.directory = directory
        self.listeners = listeners
        self._lock = Lock()
        self._records = {}
        self._command_ids = {}
        self._observations = {}
        self._accepted = set()
        self._duplicate_workers = set()
        self._availability = 'waiting'
        self._logs = LogBook()
        self._performance = PerformanceSession()

    def reset_performance(self):
        with self._lock:
            now = monotonic()
            samples = [(pair, data) for pair, (seen, data) in self._records.items() if pair in self._accepted and now - seen < 2 * POLL_SECONDS]
            return self._performance.reset(samples, now)

    def reset_logs(self):
        with self._lock:
            self._logs.reset()

    def command_target(self, key):
        with self._lock:
            for pair, command_id in self._command_ids.items():
                if command_id != key or pair not in self._accepted or pair in self._duplicate_workers:
                    continue
                seen, data = self._records[pair]
                if monotonic() - seen >= 2 * POLL_SECONDS:
                    return None
                pid, port = pair
                return CommandTarget(key,data['username'],pid,port,self.directory / f'{pid}.remote.txt')
        return None

    def _candidates(self):
        owners = self.listeners()
        result = {}
        for marker in self.directory.glob('*.remote.txt'):
            match = re.fullmatch(r'([1-9][0-9]{0,9})\.remote\.txt', marker.name)
            if not match:
                continue
            try:
                pair = (int(match[1]), read_port(marker))
            except (OSError, ValueError):
                continue
            if pair in owners:
                result[pair] = marker
                if len(result) >= MAX_WORKERS:
                    break
        return result

    @staticmethod
    def _read(pair, marker):
        try:
            data = read_sample(pair[1], None)
            if read_port(marker) == pair[1]:
                return data
        except (OSError, ValueError, HTTPException):
            pass
        return None

    def poll_once(self):
        accepted = {}
        availability = 'no_workers'
        try:
            candidates = self._candidates()
            if candidates:
                availability = 'unreachable'
                with ThreadPoolExecutor(max_workers=3) as pool:
                    pending = {pair: pool.submit(self._read, pair, marker) for pair, marker in candidates.items()}
                    results = {pair: job.result() for pair, job in pending.items()}
                owners = self.listeners()
                accepted = {pair: data for pair, data in results.items() if data is not None and pair in owners}
        except OSError:
            availability = 'discovery_error'

        now = monotonic()
        with self._lock:
            self._availability = availability
            by_name = {}
            for pair, data in accepted.items():
                by_name.setdefault(data['username'].casefold(), []).append(pair)
            chosen = {}
            duplicates = set()
            for pairs in by_name.values():
                rank = {'reported_online': 2, 'reported_logged_in': 1, 'reported_offline': 0}
                winner = max(pairs, key=lambda pair: (rank.get(accepted[pair]['game_state'], -1), pair in self._accepted, pair))
                chosen[winner] = accepted[winner]
                if len(pairs) > 1:
                    duplicates.add(winner)
            accepted = chosen
            for pair, data in accepted.items():
                previous = self._records.get(pair)
                if (pair not in self._accepted or previous is None or previous[1]['username'].casefold() != data['username'].casefold()
                        or (pair in duplicates) != (pair in self._duplicate_workers)):
                    self._command_ids[pair] = secrets.token_urlsafe(12)
            self._accepted = set(accepted)
            self._duplicate_workers = duplicates
            self._records.update({pair: (now, data) for pair, data in accepted.items()})
            for pair in self._records:
                observed = self._observations.setdefault(pair, Observations())
                if pair in accepted:
                    observed.observe(accepted[pair], now)
                    self._logs.observe(pair, accepted[pair])
                    self._performance.observe(pair, accepted[pair], now)
                else:
                    observed.miss(now)
                    self._performance.miss(pair, self._records[pair][1])
            fresh_names = {data['username'].casefold() for data in accepted.values()}
            expired = [pair for pair, (seen, data) in self._records.items()
                       if pair not in accepted and (now - seen >= STALE_RETENTION or data['username'].casefold() in fresh_names)]
            for pair in expired:
                del self._records[pair]
            newest = sorted(self._records, key=lambda pair: self._records[pair][0], reverse=True)[:2 * MAX_WORKERS]
            self._records = {pair: self._records[pair] for pair in newest}
            self._observations = {pair: self._observations[pair] for pair in newest}
            self._command_ids = {pair: self._command_ids[pair] for pair in newest}

    def snapshot(self):
        with self._lock:
            now = monotonic()
            clients = []
            for pair, (seen, data) in self._records.items():
                age = now - seen
                if age < STALE_RETENTION:
                    clients.append({'state': 'fresh' if pair in self._accepted and age < 2 * POLL_SECONDS else 'stale',
                                    'sample_age_seconds': int(age), 'worker_id': self._command_ids[pair],
                                    'duplicate_worker': pair in self._duplicate_workers,
                                    'client': {**self._logs.public(data), **self._observations[pair].details(now),
                                               'performance': self._performance.details(pair, data)}})
            clients.sort(key=lambda row: (row['state'] != 'fresh', row['client']['username'].casefold()))
            fresh = sum(row['state'] == 'fresh' for row in clients)
            state = 'fresh' if fresh == len(clients) and fresh else 'partial' if fresh else 'stale' if clients else self._availability
            return {'state': state, 'mode': 'automatic', 'clients': clients,
                    'sample_age_seconds': clients[0]['sample_age_seconds'] if clients else None,
                    'client': clients[0]['client'] if len(clients) == 1 else None,
                    'performance_generation': self._performance.generation,
                    **self._logs.summary()}
