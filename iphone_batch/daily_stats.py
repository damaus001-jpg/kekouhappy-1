"""Daily/windowed statistics for the stats dialog (day / natural week / natural month)."""
import json
import threading
from datetime import date, datetime, timedelta
from pathlib import Path


DETAILED_CHAT_KEYWORDS = ('signal', 'whatsapp')
DAILY_WINDOW = 14
WEEKLY_WINDOW = 12
MONTHLY_WINDOW = 12

_json_cache = {}
_json_lock = threading.Lock()
_JSON_CACHE_LIMIT = 1536


def _cached_json(path, stat):
    """Cache parsed JSON per (path, mtime, size) so repeated stat scans skip IO."""
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _json_lock:
        value = _json_cache.get(key)
    if value is None:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        with _json_lock:
            if len(_json_cache) >= _JSON_CACHE_LIMIT:
                _json_cache.clear()
            _json_cache[key] = value
    return value


def local_date(value):
    try:
        parsed = datetime.fromisoformat(str(value or ''))
    except (ValueError, TypeError):
        return None
    return parsed.astimezone().date() if parsed.tzinfo else parsed.date()


def sent_by_day(root):
    """Numbers with a verified send per local day, from tasks and manual replies."""
    from native_conversation import phone_key
    days = {}
    for item_path in (Path(root) / 'workspace' / 'sms-tasks').glob('*/items/*.json'):
        try:
            item = _cached_json(item_path, item_path.stat())
        except (OSError, ValueError):
            continue
        if item.get('status') != 'sent_verified':
            continue
        day = local_date(item.get('sent_at') or item.get('last_send_at'))
        number = phone_key(item.get('number') or '')
        if day and number:
            days.setdefault(day, set()).add(number)
    for path in (Path(root) / 'workspace' / 'replies').glob('*.json'):
        try:
            record = _cached_json(path, path.stat())
        except (OSError, ValueError):
            continue
        if record.get('status') != 'sent_verified':
            continue
        day = local_date(record.get('sent_at'))
        number = phone_key(record.get('phone_number') or '')
        if day and number:
            days.setdefault(day, set()).add(number)
    return days


def wall_scan(root, devices):
    """One pass over all wall files: numbers with any incoming bubble, plus
    keyword hits grouped by bubble date (legacy messages are anchored on demand)."""
    import re
    from native_conversation import phone_key
    from bubble_records import anchor_saved_messages
    pattern = re.compile('|'.join(DETAILED_CHAT_KEYWORDS), re.I)
    directory = Path(root) / 'diagnostics'
    replied = set()
    detailed = {}
    device_set = set(devices)
    for path in [*directory.glob('*-reading.json'), *directory.glob('*-translated.json')]:
        try:
            value = _cached_json(path, path.stat())
        except (OSError, ValueError):
            continue
        if value.get('device') not in device_set:
            continue
        number = phone_key(value.get('phone_number') or value.get('contact') or '')
        if not number:
            continue
        messages = value.get('messages', [])
        if messages and any(message.get('date') is None for message in messages):
            messages = anchor_saved_messages(messages, value.get('created'))
        for message in messages:
            if message.get('side') == 'incoming':
                replied.add(number)
                break
        for message in messages:
            day = message.get('date')
            if isinstance(day, str) and len(day) == 10 and pattern.search(message.get('text') or ''):
                try:
                    day = date.fromisoformat(day)
                except ValueError:
                    continue
                detailed.setdefault(day, set()).add(number)
    return replied, detailed


def walled_numbers_with_incoming(root, devices):
    """Numbers that have any walled incoming bubble, regardless of date."""
    return wall_scan(root, devices)[0]


def detailed_by_day(root, devices):
    """Numbers whose walled bubbles carry Signal/WhatsApp keywords, by bubble date."""
    return wall_scan(root, devices)[1]


def rates(sent, replied, detailed):
    return {'reply_rate': round(replied / sent, 4) if sent else 0.0,
            'detailed_rate': round(detailed / replied, 4) if replied else 0.0}


def point_for(day, sent_numbers, replied_numbers, detailed_numbers):
    sent = sent_numbers.get(day, set())
    replied = sent & replied_numbers
    detailed = detailed_numbers.get(day, set())
    return {'day': day.isoformat() if isinstance(day, date) else day,
            'sent': len(sent), 'replied': len(replied), 'detailed': len(detailed),
            **rates(len(sent), len(replied), len(detailed))}


def _aggregate(day_range, sent_numbers, replied_numbers, detailed_numbers):
    sent = set()
    detailed = set()
    for day in day_range:
        sent |= sent_numbers.get(day, set())
        detailed |= detailed_numbers.get(day, set())
    replied = sent & replied_numbers
    return {'sent': len(sent), 'replied': len(replied), 'detailed': len(detailed),
            **rates(len(sent), len(replied), len(detailed))}


def daily_series(today, sent_numbers, replied_numbers, detailed_numbers, days=DAILY_WINDOW):
    return [point_for(today - timedelta(days=back), sent_numbers, replied_numbers, detailed_numbers)
            for back in range(days - 1, -1, -1)]


def weekly_series(today, sent_numbers, replied_numbers, detailed_numbers, weeks=WEEKLY_WINDOW):
    monday = today - timedelta(days=today.weekday())
    series = []
    for back in range(weeks - 1, -1, -1):
        start = monday - timedelta(weeks=back)
        week_days = [start + timedelta(days=index) for index in range(7)]
        point = _aggregate(week_days, sent_numbers, replied_numbers, detailed_numbers)
        point.update({'start': start.isoformat(),
                      'label': f'{start.month}/{start.day}-{(start + timedelta(days=6)).month}/{(start + timedelta(days=6)).day}'})
        series.append(point)
    return series


def monthly_series(today, sent_numbers, replied_numbers, detailed_numbers, months=MONTHLY_WINDOW):
    series = []
    for back in range(months - 1, -1, -1):
        first = today.replace(day=1)
        for _ in range(back):
            first = (first - timedelta(days=1)).replace(day=1)
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        point = _aggregate([first + timedelta(days=index)
                            for index in range((last - first).days + 1)],
                           sent_numbers, replied_numbers, detailed_numbers)
        point.update({'start': first.isoformat(), 'label': f'{first.year}-{first.month:02d}'})
        series.append(point)
    return series


def warm_caches(root):
    """Pre-read all stat source files into the process cache (startup warm-up)."""
    for pattern in ('diagnostics/sms-live-*-reading.json', 'diagnostics/sms-live-*-translated.json',
                    'workspace/sms-tasks/*/items/*.json', 'workspace/replies/*.json'):
        for path in Path(root).glob(pattern):
            try:
                _cached_json(path, path.stat())
            except (OSError, ValueError):
                continue


def daily_stats(root, devices):
    today = date.today()
    sent_numbers = sent_by_day(root)
    replied_numbers, detailed_numbers = wall_scan(root, devices)
    today_point = point_for(today, sent_numbers, replied_numbers, detailed_numbers)
    return {'day': today.isoformat(),
            'sent_today': today_point['sent'], 'replied_today': today_point['replied'],
            'detailed_today': today_point['detailed'],
            'daily': daily_series(today, sent_numbers, replied_numbers, detailed_numbers),
            'weekly': weekly_series(today, sent_numbers, replied_numbers, detailed_numbers),
            'monthly': monthly_series(today, sent_numbers, replied_numbers, detailed_numbers)}
