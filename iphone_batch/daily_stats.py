"""Daily/windowed statistics for the stats dialog (day / natural week / natural month)."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path


DETAILED_CHAT_KEYWORDS = ('signal', 'whatsapp')
DAILY_WINDOW = 14
WEEKLY_WINDOW = 12
MONTHLY_WINDOW = 12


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
            item = json.loads(item_path.read_text(encoding='utf-8-sig'))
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
            record = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if record.get('status') != 'sent_verified':
            continue
        day = local_date(record.get('sent_at'))
        number = phone_key(record.get('phone_number') or '')
        if day and number:
            days.setdefault(day, set()).add(number)
    return days


def walled_numbers_with_incoming(root, devices):
    """Numbers that have any walled incoming bubble, regardless of date."""
    from native_conversation import phone_key
    from message_archive import conversations
    replied = set()
    for device in devices:
        for record in conversations(device, Path(root) / 'diagnostics'):
            number = phone_key(record.get('phone_number') or record.get('contact') or '')
            if number and any(message.get('side') == 'incoming' for message in record.get('messages', [])):
                replied.add(number)
    return replied


def detailed_by_day(root, devices):
    """Numbers whose walled bubbles carry Signal/WhatsApp keywords, by bubble date."""
    import re
    from native_conversation import phone_key
    from message_archive import conversations
    pattern = re.compile('|'.join(DETAILED_CHAT_KEYWORDS), re.I)
    days = {}
    for device in devices:
        for record in conversations(device, Path(root) / 'diagnostics'):
            number = phone_key(record.get('phone_number') or record.get('contact') or '')
            if not number:
                continue
            for message in record.get('messages', []):
                day = message.get('date')
                if isinstance(day, str) and len(day) == 10 and pattern.search(message.get('text') or ''):
                    try:
                        day = date.fromisoformat(day)
                    except ValueError:
                        continue
                    days.setdefault(day, set()).add(number)
    return days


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


def daily_stats(root, devices):
    today = date.today()
    sent_numbers = sent_by_day(root)
    replied_numbers = walled_numbers_with_incoming(root, devices)
    detailed_numbers = detailed_by_day(root, devices)
    today_point = point_for(today, sent_numbers, replied_numbers, detailed_numbers)
    return {'day': today.isoformat(),
            'sent_today': today_point['sent'], 'replied_today': today_point['replied'],
            'detailed_today': today_point['detailed'],
            'daily': daily_series(today, sent_numbers, replied_numbers, detailed_numbers),
            'weekly': weekly_series(today, sent_numbers, replied_numbers, detailed_numbers),
            'monthly': monthly_series(today, sent_numbers, replied_numbers, detailed_numbers)}
