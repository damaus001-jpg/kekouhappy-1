"""Append-only timing log for the wall-the-bubbles pipeline.

Records one JSON line per measured stage (识别号码 / 读取 / 保存上墙) into
``workspace/timings/wall-timing.jsonl`` so every session can be analysed
without touching the live backend.  The file rotates once it grows past
``MAX_BYTES`` (the previous file is kept with a ``.1`` suffix).
"""
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024


class WallTiming:
    def __init__(self, root):
        self.path = Path(root) / 'workspace' / 'timings' / 'wall-timing.jsonl'
        self.lock = threading.Lock()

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
