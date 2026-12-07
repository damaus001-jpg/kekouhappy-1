"""Read-only lookup of a phone number across walled bubbles and send records.

The workspace only reads files the backend already saved.  This module never
touches a phone, so querying a number cannot change a conversation, send a
message, or block automatic sending.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta
import json
import re
import threading
from pathlib import Path

from bubble_records import anchor_saved_messages
from bubble_status import enrich_saved


CACHE_LIMIT = 2048
MESSAGE_LIMIT = 500
SEND_LIMIT = 200

_ISO_DATE = re.compile(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$')
_SHORT_DATE = re.compile(r'^(\d{1,2})[-/](\d{1,2})$')
_ISO_TIME = re.compile(r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?')
_CLOCK = re.compile(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap]m)?$', re.I)

_cache = {}
_cache_lock = threading.Lock()


def digits(value):
    return re.sub(r'\D', '', str(value or ''))


def matches(value, target):
    """Match a stored contact/number against the typed query.

    A full match is preferred.  Ten-digit US-style input also matches a stored
    number that carries a country code (and vice versa), which is how numbers
    are usually pasted by users.
    """
    got = digits(value)
    if not got or not target:
        return False
    if got == target:
        return True
    if len(target) >= 10 and len(got) >= 10 and got[-10:] == target[-10:]:
        return True
    if len(target) >= 7 and (got.endswith(target) or target.endswith(got)):
        return True
    return False


def _cached_json(path):
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        value = _cache.get(key)
    if value is None:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        with _cache_lock:
            if len(_cache) >= CACHE_LIMIT:
                _cache.clear()
            _cache[key] = value
    return value


def _fallback_day(created):
    try:
        parsed = datetime.fromisoformat(str(created or ''))
    except (ValueError, TypeError):
        return None
    # Ledger updates are UTC; wall captures are naive phone-local time.  Use
    # the workstation's local day for aware timestamps so relative labels do
    # not shift across midnight.
    return parsed.astimezone().date() if parsed.tzinfo is not None else parsed.date()


def _date_from_value(value, fallback):
    if not isinstance(value, str):
        return None
    text = value.strip()
    match = _ISO_DATE.match(text)
    if match:
        try:
            return date(int(match[1]), int(match[2]), int(match[3])).isoformat()
        except ValueError:
            return None
    match = _SHORT_DATE.match(text)
    if match and fallback is not None:
        month, day = int(match[1]), int(match[2])
        try:
            candidate = date(fallback.year, month, day)
        except ValueError:
            return None
        # A month-day stored in November can legitimately be from October,
        # but it cannot be from next December.  Keep captures in the past.
        if candidate > fallback + timedelta(days=1):
            try:
                candidate = date(fallback.year - 1, month, day)
            except ValueError:
                return None
        return candidate.isoformat()
    return None


def _day_for(message, fallback):
    day = _date_from_value(message.get('date'), fallback)
    if day:
        return day
    time = message.get('time')
    if isinstance(time, str):
        match = _ISO_TIME.match(time)
        if match:
            return f'{match[1]}-{match[2]}-{match[3]}'
    # Only a separator label justifies borrowing the capture day.  A lone
    # clock or body must not invent a date, or two identical undated bubbles
    # captured on different days would collapse into one.
    if message.get('date_label') and fallback is not None:
        return fallback.isoformat()
    return None


def _clock_text(value):
    if not isinstance(value, str):
        return ''
    match = _ISO_TIME.match(value)
    if match:
        return f'{match[4]}:{match[5]}:{match[6] or "00"}'
    match = _CLOCK.match(value.strip())
    if match:
        hour = int(match[1])
        if match[4]:
            hour = hour % 12 + (12 if match[4].lower() == 'pm' else 0)
        return f'{hour:02d}:{match[2]}:{match[3] or "00"}'
    return ''


def _clock_minutes(value):
    text = _clock_text(value)
    if not text:
        return -1
    return int(text[:2]) * 60 + int(text[3:5])


def _content_key(message, day):
    return (message.get('side'), message.get('kind', 'text'), message.get('text'),
            day, _clock_text(message.get('time')))


def _message_identity(message, day, occurrence=0):
    identifier = message.get('message_id') or message.get('guid') or message.get('database_id')
    if identifier:
        return ('id', str(identifier))
    # Repeated identical bubbles inside one snapshot are real occurrences, not
    # one row seen twice.  The per-snapshot occurrence number keeps them apart
    # while still allowing the same row to merge across later snapshots.
    return ('row', *_content_key(message, day), occurrence)


def _backfill_dates(messages):
    """Use another snapshot's copy to date a bubble whose own separator is gone."""
    dated = {}
    for message in messages:
        day = message.get('date')
        if not day:
            continue
        key = (message.get('side'), message.get('kind', 'text'),
               message.get('text'), _clock_text(message.get('time')))
        dated.setdefault(key, set()).add(day)
    for message in messages:
        if message.get('date'):
            continue
        key = (message.get('side'), message.get('kind', 'text'),
               message.get('text'), _clock_text(message.get('time')))
        days = dated.get(key)
        if not days and message.get('side') not in ('incoming', 'outgoing'):
            # An unknown side is a parsing weakness, not a different bubble.
            # Borrow a date only when the body and clock identify exactly one
            # date across the whole number history.
            found = set()
            for (side, kind, text, clock), values in dated.items():
                if (kind == key[1] and text == key[2] and clock == key[3]):
                    found |= values
            days = found
        if days and len(days) == 1:
            message['date'] = next(iter(days))


def _consolidate_messages(messages):
    """Merge duplicate copies of one bubble gathered from different snapshots.

    Wall files can contain the same bubble from the SMS database (no
    ``message_id``) and from the native UI (stable ``ui:`` id).  Content plus
    occurrence is the only common identity, so prefer the id-keyed copy and
    fold its duplicate rows into it.  Unknown-side copies are folded into a
    single known-side copy when body, date and clock are unambiguous.
    """
    index = {}
    for identity, message in messages.items():
        index.setdefault(_content_key(message, message.get('date')), []).append((identity, message))
    for entries in index.values():
        identified = [entry for entry in entries if entry[0][0] == 'id']
        rows = [entry for entry in entries if entry[0][0] == 'row']
        if len(identified) != 1 or not rows:
            continue
        target = identified[0][1]
        target_occurrence = target.get('_history_occurrence', 0)
        for identity, message in rows:
            if message.get('_history_occurrence', 0) != target_occurrence:
                continue
            _merge_message(target, message)
            messages.pop(identity, None)
    # Fold messages whose side could not be parsed into the matching known-side
    # bubble.  Do not guess when both incoming and outgoing share the body.
    side_index = {}
    for identity, message in messages.items():
        side_index.setdefault((message.get('kind', 'text'), message.get('text'),
                               message.get('date'), _clock_text(message.get('time'))), []).append((identity, message))
    for entries in side_index.values():
        known = [entry for entry in entries if entry[1].get('side') in ('incoming', 'outgoing')]
        unknown = [entry for entry in entries if entry[1].get('side') not in ('incoming', 'outgoing')]
        if len(known) != 1 or not unknown:
            continue
        target = known[0][1]
        target_occurrence = target.get('_history_occurrence', 0)
        for identity, message in unknown:
            if message.get('_history_occurrence', 0) != target_occurrence:
                continue
            _merge_message(target, message)
            messages.pop(identity, None)


def _merge_message(saved, observed):
    for field in ('side', 'kind', 'text', 'time', 'date_label', 'date_precision',
                  'date_source', 'element_id', 'message_id', 'guid', 'database_id',
                  'record_source', 'raw_caption'):
        if not saved.get(field) and observed.get(field):
            saved[field] = observed.get(field)
    observed_day = observed.get('date')
    saved_day = saved.get('date')
    if observed_day and (not saved_day or len(str(observed_day)) > len(str(saved_day))):
        saved['date'] = observed_day
        for field in ('date_year', 'date_precision', 'date_source', 'date_label'):
            if observed.get(field) is not None:
                saved[field] = observed.get(field)
    status = observed.get('bubble_status')
    if status:
        merged = dict(saved.get('bubble_status') or {})
        merged.update(status)
        saved['bubble_status'] = merged
    if observed.get('reading_pending') is False:
        saved.pop('reading_pending', None)


def _prepared_messages(value):
    raw = value.get('messages')
    if not isinstance(raw, list) or not raw:
        return []
    rows = [deepcopy(message) for message in raw if isinstance(message, dict)]
    if not rows:
        return []
    if any(not message.get('date') for message in rows):
        rows = anchor_saved_messages(rows, value.get('created') or value.get('updated'))
    holder = {'messages': rows, 'traversal': value.get('traversal') or {}}
    try:
        enrich_saved(holder)
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return rows


def _wall_paths(root):
    directory = Path(root) / 'diagnostics'
    if not directory.is_dir():
        return []
    paths = [*directory.glob('*-reading.json'), *directory.glob('*-translated.json')]
    try:
        return sorted(paths, key=lambda path: path.stat().st_mtime)
    except OSError:
        return sorted(paths)


def _group_for(groups, device, number_digits, phone, contact):
    key = (device, number_digits)
    group = groups.get(key)
    if group is None:
        group = groups[key] = {
            'device': device,
            'phone_number': phone or contact or '',
            'contact': contact or phone or '',
            'snapshots': 0,
            'last_captured': None,
            'messages': {},
        }
    elif phone and not group.get('phone_number'):
        group['phone_number'] = phone
    if contact and contact != group.get('contact') and group.get('contact') in (None, '', phone):
        group['contact'] = contact
    return group


def _add_source(group, value, fallback, captured):
    group['snapshots'] += 1
    if isinstance(captured, str) and captured:
        current = group.get('last_captured')
        if current is None or captured > current:
            group['last_captured'] = captured
    occurrences = {}
    current_day = None
    for message in _prepared_messages(value):
        day = _day_for(message, fallback)
        if day:
            current_day = day
        elif current_day:
            # A bubble without its own separator belongs to the date group
            # above it in this source.  Never borrow a date from a later
            # group, which would move an older bubble forward.
            day = current_day
        if day:
            message['date'] = day
        content = _content_key(message, day)
        occurrence = occurrences.get(content, 0)
        occurrences[content] = occurrence + 1
        message['_history_occurrence'] = occurrence
        identity = _message_identity(message, day, occurrence)
        saved = group['messages'].get(identity)
        if saved is None:
            group['messages'][identity] = message
        else:
            _merge_message(saved, message)


def _load_groups(root, target):
    groups = {}
    matched_files = 0
    matched_stems = {}
    for path in _wall_paths(root):
        try:
            value = _cached_json(path)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(value, dict):
            continue
        contact = value.get('contact')
        phone = value.get('phone_number')
        if not (matches(phone, target) or matches(contact, target)):
            continue
        device = str(value.get('device') or '')
        if not device:
            continue
        matched_files += 1
        created = value.get('created')
        number_digits = digits(phone) or digits(contact)
        group = _group_for(groups, device, number_digits, phone, contact)
        matched_stems[path.stem] = (device, number_digits, phone or contact or '')
        _add_source(group, value, _fallback_day(created), created)
    # The merged ledger can retain a bubble after its individual reading file
    # was pruned, so it is a second source for the same wall.
    ledger_dir = Path(root) / 'workspace' / 'message-ledger'
    if ledger_dir.is_dir():
        for path in sorted(ledger_dir.glob('*.json')):
            try:
                value = _cached_json(path)
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(value, dict):
                continue
            contact = value.get('contact')
            phone = value.get('phone_number')
            device = str(value.get('device') or '')
            if not device:
                continue
            if matches(phone, target) or matches(contact, target):
                number_digits = digits(phone) or digits(contact)
                number = phone or contact or ''
            else:
                mapped = matched_stems.get(value.get('conversation_id'))
                if mapped is None or mapped[0] != device:
                    continue
                device, number_digits, number = mapped
            matched_files += 1
            group = _group_for(groups, device, number_digits, number, contact)
            captured = value.get('updated') or value.get('created')
            _add_source(group, value, _fallback_day(captured), captured)
    for group in groups.values():
        values = list(group['messages'].values())
        _backfill_dates(values)
        rebuilt = {}
        for message in values:
            identity = _message_identity(message, message.get('date'),
                                         message.get('_history_occurrence', 0))
            saved = rebuilt.get(identity)
            if saved is None:
                rebuilt[identity] = message
            else:
                _merge_message(saved, message)
        _consolidate_messages(rebuilt)
        for message in rebuilt.values():
            message.pop('_history_occurrence', None)
        group['messages'] = rebuilt
    return groups, matched_files


def _sort_messages(messages):
    def key(message):
        day = message.get('date')
        known = isinstance(day, str) and len(day) == 10
        if not known:
            day = ''
        # Keep the dated timeline in order; bubbles whose separator was lost
        # follow at the end with an explicit unknown-date label instead of
        # appearing before months of history.
        return (0 if known else 1), day, _clock_minutes(message.get('time'))
    return sorted(messages, key=key)


def _display_number(target):
    if len(target) == 11 and target.startswith('1'):
        return f'+1 ({target[1:4]}) {target[4:7]}-{target[7:]}'
    if len(target) == 10:
        return f'({target[:3]}) {target[3:6]}-{target[6:]}'
    return '+' + target if target else ''


def _send_rows(root, target):
    rows = []
    task_dir = Path(root) / 'workspace' / 'sms-tasks'
    if task_dir.is_dir():
        for path in sorted(task_dir.glob('*.json')):
            try:
                job = _cached_json(path)
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(job, dict):
                continue
            items = job.get('items')
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or not matches(item.get('number'), target):
                    continue
                rows.append({
                    'source': 'task',
                    'status': item.get('status'),
                    'device': item.get('device') or '',
                    'number': item.get('number') or '',
                    'text': item.get('text') or '',
                    'sent_at': item.get('last_send_at') or item.get('sent_at'),
                    'created_at': job.get('created_at'),
                    'task_id': job.get('id'),
                    'task_name': job.get('name') or '',
                    'error': item.get('error'),
                })
    reply_dir = Path(root) / 'workspace' / 'replies'
    if reply_dir.is_dir():
        for path in sorted(reply_dir.glob('*.json')):
            try:
                value = _cached_json(path)
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(value, dict):
                continue
            number = value.get('phone_number') or value.get('contact')
            if not matches(number, target):
                continue
            rows.append({
                'source': 'manual',
                'status': value.get('status'),
                'device': value.get('device') or '',
                'number': number or '',
                'text': value.get('text') or '',
                'sent_at': value.get('sent_at'),
                'created_at': value.get('created'),
                'task_id': None,
                'task_name': '',
                'error': value.get('error'),
            })
    rows.sort(key=lambda row: str(row.get('sent_at') or row.get('created_at') or ''), reverse=True)
    return rows


def check_number(value):
    target = digits(value)
    if len(target) < 7 or len(target) > 15:
        raise ValueError('请输入 7–15 位号码')
    return target


def lookup(root, number):
    """Return walled conversations and send records for one phone number."""
    target = check_number(number)
    root = Path(root)
    groups, matched_files = _load_groups(root, target)
    conversations = []
    truncated = False
    for group in groups.values():
        rows = _sort_messages(group['messages'].values())
        total = len(rows)
        if total > MESSAGE_LIMIT:
            rows = rows[-MESSAGE_LIMIT:]
            truncated = True
        conversations.append({
            'device': group['device'],
            'phone_number': group.get('phone_number') or '',
            'contact': group.get('contact') or '',
            'snapshots': group.get('snapshots') or 0,
            'last_captured': group.get('last_captured'),
            'message_count': total,
            'truncated': total > len(rows),
            'messages': rows,
        })
    conversations.sort(key=lambda value: str(value.get('last_captured') or ''), reverse=True)
    sends = _send_rows(root, target)
    all_sends = len(sends)
    summary = {'total': all_sends, 'sent': 0, 'failed': 0, 'uncertain': 0, 'other': 0}
    for row in sends:
        status = row.get('status')
        if status == 'sent_verified':
            summary['sent'] += 1
        elif status == 'failed':
            summary['failed'] += 1
        elif status == 'uncertain':
            summary['uncertain'] += 1
        else:
            summary['other'] += 1
    if all_sends > SEND_LIMIT:
        sends = sends[:SEND_LIMIT]
        truncated = True
    return {
        'number': _display_number(target),
        'digits': target,
        'query': str(number or '').strip(),
        'conversations': conversations,
        'sends': sends,
        'send_summary': summary,
        'scanned_files': len(_wall_paths(root)),
        'matched_files': matched_files,
        'truncated': truncated,
    }
