"""Append-only timing log for the wall-the-bubbles pipeline.

Records one JSON line per measured stage (识别号码 / 读取 / 保存上墙) into
``workspace/timings/wall-timing.jsonl`` so every session can be analysed
without touching the live backend.  The file rotates once it grows past
``MAX_BYTES`` (the previous file is kept with a ``.1`` suffix).
"""
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
MAX_PRESENTATION_MS = 300_000
PRESENTATION_SOURCES = ('progress', 'saved', 'unconfirmed')
PRESENTATION_OUTCOMES = ('presented', 'not_found', 'busy', 'error', 'paused',
                         'cancelled', 'timeout', 'trust_required')


def wall_attempt_id(value):
    if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value):
        return value
    return None


class WallTiming:
    def __init__(self, root):
        self.path = Path(root) / 'workspace' / 'timings' / 'wall-timing.jsonl'
        self.lock = threading.Lock()

    def record_presentation(self, device, payload):
        """Record a browser outcome using an opaque ID and durations only."""
        attempt_id = wall_attempt_id(payload.get('attempt_id'))
        outcome = payload.get('outcome')
        elapsed_ms = payload.get('elapsed_ms')
        source = payload.get('source')
        if (attempt_id is None or outcome not in PRESENTATION_OUTCOMES or type(elapsed_ms) is not int
                or not 0 <= elapsed_ms <= MAX_PRESENTATION_MS):
            raise ValueError('上墙计时参数无效')
        if (outcome == 'presented' and source not in PRESENTATION_SOURCES
                or outcome != 'presented' and source is not None):
            raise ValueError('上墙计时来源无效')
        fields = {'device': device, 'attempt_id': attempt_id, 'outcome': outcome, 'elapsed_ms': elapsed_ms}
        if source is not None:
            fields['source'] = source
        self.record(event='browser_wall', **fields)

    def record(self, **fields):
        entry = {'ts': round(time.time(), 3),
                 'iso': datetime.now(timezone.utc).isoformat(timespec='milliseconds')}
        entry.update(fields)
        line = json.dumps(entry, ensure_ascii=False) + '\n'
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if self.path.exists() and self.path.stat().st_size >= MAX_BYTES:
                        backup = self.path.with_suffix('.jsonl.1')
                        backup.unlink(missing_ok=True)
                        self.path.replace(backup)
                except OSError:
                    pass
                with self.path.open('a', encoding='utf-8') as stream:
                    stream.write(line)
            except OSError:
                # Timing is observational only; never disturb the wall pipeline.
                pass
