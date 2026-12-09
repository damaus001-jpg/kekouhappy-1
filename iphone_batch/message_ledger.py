"""Preserve occurrences; only append after a unique contiguous overlap."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

DATE_FIELDS = ('date_label', 'date', 'date_precision', 'date_year', 'date_source')


def normalize_time(value):
    """Compare AX timestamps without invisible space-width differences."""
    if not isinstance(value, str):
        return value
    import re
    return re.sub(r'[\u202f\u200f\u200e\u00a0\u2009\u200a\u200b]', ' ', value).strip()


def key(message):
    return (message.get('side'), message.get('text'), message.get('kind', 'text'))


def window_overlaps(history, window):
    """True when the window shares any contiguous key suffix with history."""
    old, new = list(map(key, history)), list(map(key, window))
    return any(old[-size:] == new[i:i + size]
               for size in range(1, min(len(old), len(new), 8) + 1)
               for i in range(len(new) - size + 1))


def append_window(history, window):
    if not history:
        return deepcopy(window), True
    if any(m.get('date_source') == 'ui_separator' for m in window):
        refreshed, aligned = append_verified_window(history, window, skip_known_attachments=False)
        if aligned:
            return refreshed, True
    old, new = list(map(key, history)), list(map(key, window))
    for size in range(min(len(old), len(new), 8), 0, -1):
        if size < 2 and len(old) > 1:
            break
        anchor = old[-size:]
        positions = [i for i in range(len(new)-size+1) if new[i:i+size] == anchor]
        if not positions:
            continue
        previous = [i for i in range(len(old)-size+1) if old[i:i+size] == anchor]
        if len(positions) != 1 or len(previous) != 1:
            return deepcopy(history), False
        refreshed = deepcopy(history)
        for saved, observed in zip(refreshed[-size:], window[positions[0]:positions[0]+size]):
            if observed.get('bubble_status'):
                from bubble_status import update_status
                update_status(saved, observed['bubble_status'])
        return refreshed + deepcopy(window[positions[0]+size:]), True
    return deepcopy(history), False


def append_verified_window(history, window, *, skip_known_attachments=True):
    """Match the entire visible overlap against a unique history suffix.

    Database photo bodies and AX photo descriptions differ. They represent one
    attachment occurrence, not a text match. Ambiguous occurrences require a
    fresh database snapshot instead of guessing where to append.
    """
    def comparable(message):
        side, text, kind = key(message)
        return side, '' if kind == 'attachment' else text, kind
    old, new = list(map(comparable, history)), list(map(comparable, window))
    def unmatched():
        # Some AX windows omit photo elements entirely. Already backed-up
        # attachment occurrences remain in history; never skip a missing text.
        if (skip_known_attachments and history and history[-1].get('kind') != 'attachment'
                and any(m.get('kind') == 'attachment' for m in history)
                and not any(m.get('kind') == 'attachment' for m in window)):
            visible = [m for m in history if m.get('kind') != 'attachment']
            merged, aligned = append_verified_window(visible, window, skip_known_attachments=False)
            if aligned:
                refreshed = iter(merged[:len(visible)])
                return [deepcopy(m) if m.get('kind') == 'attachment' else next(refreshed)
                        for m in history] + merged[len(visible):], True
        return deepcopy(history), False
    if not old or not new:
        return unmatched()
    minimum = 1 if len(old) == 1 else 2
    # 2026-12-03 上墙评审指出：旧上限 8 会让 9/10/12 条等更长且唯一的
    # 重叠判为不衔接（从 8 开始试时锚点在更长重叠里不唯一）。放开到
    # 完整长度：先试最长的重叠，锚点唯一性、顺序核对与重复歧义保护
    # 均保留，不引入猜测。
    for size in range(min(len(old), len(new)), minimum-1, -1):
        anchor = old[-size:]
        positions = [i for i in range(len(new)-size+1) if new[i:i+size] == anchor]
        if not positions:
            continue
        if len(positions) != 1 or sum(old[i:i+size] == anchor for i in range(len(old)-size+1)) != 1:
            return unmatched()
        end = positions[0]+size
        if end > len(old) or old[-end:] != new[:end]:
            return unmatched()
        # 用户于 2026-12-02 指出重复上墙：窗口前插段里只要出现墙上已有
        # 的消息，就说明本次窗口含重复读取，拒绝合并（挂起核对），
        # 绝不把重复气泡再前插上墙。
        if any(entry in old for entry in new[:positions[0]]):
            return unmatched()
        for before, after in zip(history[-end:], window[:end]):
            # AX times can verify subsequent AX occurrences. Database times are
            # UTC and must not be compared with an assumed phone timezone.
            timestamp = before.get('time')
            if timestamp and 'T' not in timestamp and normalize_time(timestamp) != normalize_time(after.get('time')):
                return unmatched()
        refreshed = deepcopy(history)
        for saved, observed in zip(refreshed[-end:], window[:end]):
            if observed.get('bubble_status'):
                from bubble_status import update_status
                update_status(saved, observed['bubble_status'])
            if observed.get('date_source') == 'ui_separator' and observed.get('date_label'):
                for field in DATE_FIELDS:
                    saved[field] = observed.get(field)
        return refreshed + deepcopy(window[end:]), True
    return unmatched()


def _same_verified_occurrence(saved, observed):
    clock = normalize_time(saved.get('time'))
    if (key(saved) != key(observed) or not isinstance(clock, str)
            or not clock or 'T' in clock or clock != normalize_time(observed.get('time'))):
        return False
    old_date, new_date = saved.get('date'), observed.get('date')
    if old_date and new_date and old_date != new_date:
        return False
    return bool((old_date and old_date == new_date)
                or (saved.get('element_id') and saved['element_id'] == observed.get('element_id')))


def prepend_anchored_window(history, window):
    """Extend a one-bubble AX baseline when its timed element is seen again."""
    if len(history) != 1 or not history[0].get('element_id'):
        return None
    anchor = history[0]
    positions = [i for i, row in enumerate(window)
                 if row.get('element_id') == anchor['element_id']]
    if len(positions) != 1 or positions[0] == 0 or positions[0] != len(window) - 1:
        return None
    start = positions[0]
    if not _same_verified_occurrence(anchor, window[start]):
        return None
    merged, aligned = append_verified_window(history, window[start:])
    return deepcopy(window[:start]) + merged if aligned else None


def history_backfill_offset(history, window):
    """Find a single ordered placement of the saved history after an earlier prefix."""
    if not history or len(window) <= len(history):
        return None
    old, new = list(map(key, history)), list(map(key, window))
    positions = [i for i in range(len(new) - len(old) + 1) if new[i:i + len(old)] == old]
    if len(positions) != 1 or positions[0] == 0:
        return None
    start = positions[0]
    if start + len(old) == len(new) or any(entry in old for entry in new[:start]):
        return None
    return start


def backfill_verified_window(history, window):
    """Extend both ends when verified occurrences cover the entire saved history."""
    start = history_backfill_offset(history, window)
    if start is None:
        return None
    if len(history) == 1:
        day = history[0].get('date')
        if not isinstance(day, str) or len(day) != 10 or day != window[start].get('date'):
            return None
    if not all(_same_verified_occurrence(saved, observed) for saved, observed in zip(history, window[start:])):
        return None
    merged, aligned = append_verified_window(history, window[start:])
    if not aligned:
        return None
    for saved, observed in zip(history, merged):
        if saved.get('date') and not observed.get('date'):
            for field in DATE_FIELDS:
                observed[field] = saved.get(field)
    return deepcopy(window[:start]) + merged


def unresolved_windows(pending, messages):
    """Retain observations that have no single matching position in the saved timeline."""
    unresolved = []
    for item in pending:
        rows = item.get('messages') or []
        matches = sum(all(_same_verified_occurrence(saved, observed)
                          for saved, observed in zip(messages[i:i + len(rows)], rows))
                      for i in range(len(messages) - len(rows) + 1)) if rows else 0
        if matches != 1:
            unresolved.append(item)
    return unresolved


class MessageLedger:
    def __init__(self, root):
        self.directory = Path(root) / 'workspace' / 'message-ledger'

    def path(self, device, contact):
        name = hashlib.sha256(json.dumps([device, contact]).encode()).hexdigest()
        return self.directory / (name + '.json')

    def load(self, device, contact):
        path = self.path(device, contact)
        if not path.exists():
            return None
        value = json.loads(path.read_text(encoding='utf-8'))
        if value['device'] != device or value['contact'] != contact:
            raise ValueError('消息记录的设备或会话不一致')
        return value

    def commit(self, device, contact, history, window, aligned, snapshot=None, pending=None,
               *, baseline_complete=False, conversation_id=None):
        messages = deepcopy(history)
        for index, message in enumerate(messages, 1):
            message.setdefault('message_id', 'ui:' + uuid.uuid4().hex)
            message.setdefault('record_source', 'native-ui')
            message['sequence'] = index
        value = {'device': device, 'contact': contact, 'messages': messages,
                 'last_window': deepcopy(window), 'overlap_confirmed': aligned,
                 'snapshot': snapshot, 'pending_windows': pending or [],
                 'updated': datetime.now(timezone.utc).isoformat(), 'history_complete': False,
                 'baseline_complete': baseline_complete, 'conversation_id': conversation_id}
        path = self.path(device, contact)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
        return value
