"""Session-local observations; VibeSkua does not expose these timestamps."""

from collections import OrderedDict, deque
from statistics import median


class GoldRate:
    """Trailing full-minute net balance change, with a one-sample median filter."""

    def __init__(self):
        self.raw = deque(maxlen=3)
        self.points = deque(maxlen=64)

    def clear(self):
        self.raw.clear()
        self.points.clear()

    def observe(self, now, balance):
        if self.raw and now - self.raw[-1][0] >= 15:
            self.clear()
        # The source also uses zero when the avatar balance is not initialized.
        if type(balance) is not int or balance <= 0:
            return
        self.raw.append((now, balance))
        if len(self.raw) == 3:
            time = self.raw[1][0]
            self.points.append((time, median(value for _, value in self.raw)))
            while len(self.points) > 1 and self.points[1][0] <= time - 60:
                self.points.popleft()

    def rate(self):
        if len(self.points) < 2:
            return None
        start, balance = self.points[0]
        end, last = self.points[-1]
        if end - start < 60:
            return None
        later, next_balance = self.points[1]
        if later > start:
            balance += (next_balance - balance) * (end - 60 - start) / (later - start)
        return round(last - balance, 1)


class PerformanceSession:
    counters = ('kills', 'deaths', 'quests_completed', 'drops')

    def __init__(self):
        self.generation = 0
        self.started = None
        self.accounts = OrderedDict()

    def reset(self, samples, now):
        self.generation += 1
        self.started = now
        self.accounts.clear()
        for source, data in samples:
            self.observe(source, data, now)
        return self.generation

    def miss(self, source, data):
        entry = self.accounts.get(data['username'].casefold())
        if entry and entry['source'] == source:
            entry['previous'] = None
            entry['gold'].clear()

    def observe(self, source, data, now):
        if self.started is None:
            return
        name = data['username'].casefold()
        entry = self.accounts.get(name)
        if entry is None:
            entry = self.accounts[name] = dict(source=source, previous=None, started=now,
                                               totals={}, gold=GoldRate(), uptime=0, last=now)
        self.accounts.move_to_end(name)
        if len(self.accounts) > 48:
            self.accounts.popitem(last=False)
        previous = entry['previous'] if entry['source'] == source else None
        if previous and type(previous.get('uptime_seconds')) is int and type(data.get('uptime_seconds')) is int and data['uptime_seconds'] < previous['uptime_seconds']:
            previous = None
        online = data['game_state'] == 'reported_online'
        if not online or previous is None or previous.get('relogins') != data.get('relogins'):
            entry['gold'].clear()
        if online:
            entry['gold'].observe(now, data.get('gold'))
            for key in self.counters:
                current = data.get(key)
                if type(current) is int:
                    entry['totals'].setdefault(key, 0)
                    prior = previous.get(key) if previous else None
                    if type(prior) is int and current >= prior:
                        entry['totals'][key] += current - prior
            if previous:
                if now - entry['last'] < 15:
                    entry['uptime'] += now - entry['last']
        entry.update(source=source, previous=data if online else None, last=now)

    def details(self, source, data):
        entry = self.accounts.get(data['username'].casefold())
        if entry is None or entry['source'] != source:
            return None
        totals = entry['totals']
        elapsed = entry['last'] - entry['started']
        return {**{key: totals.get(key) for key in self.counters},
                'uptime_seconds': int(entry['uptime']),
                'net_gpm': entry['gold'].rate(),
                'kills_per_minute': round(totals['kills'] * 60 / elapsed, 1) if elapsed >= 10 and 'kills' in totals else None,
                'quests_per_minute': round(totals['quests_completed'] * 60 / elapsed, 1) if elapsed >= 10 and entry['previous'] and type(entry['previous'].get('quests_completed')) is int else None}


class Observations:
    def __init__(self):
        self.data = None
        self.last_sample = None
        self.offline_since = None
        self.unreachable_since = None
        self.status = None
        self.status_since = None
        self.last_death = None
        self.script_key = None
        self.last_drop = None
        self.script_started = None
        self.last_quest = None
        self.rates = deque(maxlen=32)
        self.gold_rate = GoldRate()

    def miss(self, now):
        if self.unreachable_since is None:
            self.unreachable_since = now
        self._status('unreachable', now)
        self.rates.clear()
        self.gold_rate.clear()

    def _status(self, status, now):
        if self.status != status:
            self.status = status
            self.status_since = now

    def observe(self, data, now):
        old = self.data or {}
        present = data['game_state'] != 'reported_offline'
        reset = any(type(data.get(key)) is int and type(old.get(key)) is int and data[key] < old[key]
                    for key in ('kills', 'deaths', 'relogins', 'uptime_seconds'))
        quests, previous_quests = data.get('quests_completed'), old.get('quests_completed')
        both_quest_counts = type(quests) is int and type(previous_quests) is int
        if both_quest_counts and quests < previous_quests:
            self.rates = deque(((t,g,k,None) for t,g,k,_ in self.rates), maxlen=32)
            self.last_quest = None
        account_changed = bool(old) and old['username'].casefold() != data['username'].casefold()
        relogged = bool(old) and old.get('relogins') != data.get('relogins')
        continuous = (bool(old) and not account_changed and not relogged
                      and self.unreachable_since is None and old['game_state'] != 'reported_offline'
                      and now - self.last_sample < 15 and not reset)
        self.unreachable_since = None
        if present:
            self.offline_since = None
        elif self.offline_since is None:
            self.offline_since = now
        if not continuous:
            self.rates.clear()
            self.gold_rate.clear()
            self.last_quest = None
        if reset or account_changed:
            self.last_death = None
        if account_changed:
            self.status = None
            self.last_drop = None
        status = ('logged-out' if not present else
                  'working' if data['game_state'] == 'reported_online' and data['script_state'] == 'running' else 'standby')
        self._status(status, now)
        if present and continuous and type(data.get('deaths')) is int and type(old.get('deaths')) is int and data['deaths'] > old['deaths']:
            self.last_death = now
        if continuous and data['game_state'] == old['game_state'] == 'reported_online':
            if both_quest_counts and quests > previous_quests:
                self.last_quest = now
            drops, previous_drops = data.get('drops'), old.get('drops')
            if type(drops) is int and type(previous_drops) is int and drops > previous_drops:
                self.last_drop = now
        script_active = present and data['script_state'] in ('running', 'paused')
        if not script_active:
            self.script_started = None
        elif not continuous or self.script_key != data['script'] or self.script_started is None:
            self.script_started = now
        self.script_key = data['script']
        if data['game_state'] == 'reported_online':
            self.gold_rate.observe(now, data.get('gold'))
        else:
            self.gold_rate.clear()
        if present:
            self.rates.append((now, data.get('gold'), data.get('kills'), data.get('quests_completed')))
            while self.rates and now - self.rates[0][0] > 60:
                self.rates.popleft()
        else:
            self.rates.clear()
        self.data = data
        self.last_sample = now

    def details(self, now):
        def age(start, end=now):
            return None if start is None else max(0, int(end - start))

        def rate(index):
            if len(self.rates) < 2:
                return None
            first, last = self.rates[0], self.rates[-1]
            if index == 3:
                if last[index] is None:
                    return None
                for sample in reversed(self.rates):
                    if sample[index] is None:
                        break
                    first = sample
            elapsed = last[0] - first[0]
            if elapsed < 10 or first[index] is None or last[index] is None:
                return None
            return round((last[index] - first[index]) * 60 / elapsed, 1)

        return {
            'offline_age_seconds': age(self.offline_since),
            'unreachable_age_seconds': age(self.unreachable_since),
            'worker_status': self.status,
            'worker_status_age_seconds': age(self.status_since),
            'last_death_age_seconds': age(self.last_death),
            'last_drop_age_seconds': age(self.last_drop),
            'last_quest_age_seconds': age(self.last_quest),
            'script_run_seconds': age(self.script_started, self.last_sample),
            'net_gpm': self.gold_rate.rate(),
            'kills_per_minute': rate(2),
            'quests_per_minute': rate(3),
        }
