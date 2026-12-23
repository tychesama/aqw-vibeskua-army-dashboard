"""Bounded, resettable observations of a worker's rolling log window."""

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class AccountLog:
    entries: deque = field(default_factory=lambda: deque(maxlen=50))
    baseline: tuple | None = None
    total: int = 0
    gaps: int = 0


class LogBook:
    def __init__(self):
        self.accounts = OrderedDict()
        self.since = self._now()
        self.last_reset = None
        self.total = 0
        self.gaps = 0

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec='seconds')

    def reset(self):
        self.accounts.clear()
        self.total = 0
        self.gaps = 0
        self.since = self._now()
        self.last_reset = datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _overlap(old, new):
        return next((n for n in range(min(len(old), len(new)), 0, -1) if old[-n:] == new[:n]), 0)

    def _gap(self, record):
        record.gaps += 1
        self.gaps += 1

    def observe(self, worker, data):
        if 'logs' not in data:
            return
        name = data['username'].casefold()
        record = self.accounts.setdefault(name, AccountLog())
        self.accounts.move_to_end(name)
        if len(self.accounts) > 48:
            self.accounts.popitem(last=False)
        count = data.get('_log_count')
        lines = tuple(data['logs'])
        signature = (worker, data.get('_log_source'))
        previous = record.baseline
        record.baseline = (signature, count, lines)
        if previous is None:
            return  # Don't import pre-existing lines on startup or after Reset.
        old_signature, old_count, old = previous
        if signature != old_signature or (count is not None and old_count is not None and count < old_count):
            self._gap(record)
            return
        delta = count - old_count if count is not None and old_count is not None and count > old_count else None
        overlap = self._overlap(old, lines)
        if not lines:
            if old:
                self._gap(record)
            return
        if delta and delta >= len(lines):
            added = lines
            if delta > len(lines):
                self._gap(record)
        elif delta and tuple(lines[:len(lines)-delta]) == old[-(len(lines)-delta):]:
            added = lines[-delta:]
        else:
            if old and (not overlap or (delta and len(lines) - overlap != delta)):
                self._gap(record)
            added = lines[overlap:]
        if added:
            seen = self._now()
            record.entries.extend((seen, line) for line in added)
            record.total += len(added)
            self.total += len(added)

    def public(self, data):
        result = {key: value for key, value in data.items() if not key.startswith('_')}
        if 'logs' not in result:
            return result
        record = self.accounts.get(data['username'].casefold())
        entries = list(record.entries) if record else []
        result['logs'] = [line for _, line in entries]
        result['log_seen_at'] = [seen for seen, _ in entries]
        result['log_total'] = record.total if record else 0
        result['log_gaps'] = record.gaps if record else 0
        return result

    def summary(self):
        return {'log_total': self.total,
                'log_gaps': self.gaps,
                'log_since': self.since, 'logs_reset_at': self.last_reset}
