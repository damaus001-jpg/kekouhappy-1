"""Parse each AX occurrence, keeping pictures and explicit date separators."""
import calendar
from datetime import date, datetime, timedelta
import re
from sms_collect import parse_records
from bubble_status import parse_status, update_status

MONTHS = {name: index for index, name in enumerate(
    ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
ENGLISH_DATE = re.compile(r'^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?'
    r'(?P<month>Jan[a-z]*|Feb[a-z]*|Mar[a-z]*|Apr[a-z]*|May|Jun[a-z]*|Jul[a-z]*|Aug[a-z]*|Sep[a-z]*|Oct[a-z]*|Nov[a-z]*|Dec[a-z]*)'
    r'\s+(?P<day>\d{1,2})(?:,?\s+(?P<year>\d{4}))?(?:\s+at\s+\d{1,2}:\d{2}(?:\s*[AP]M)?)?$', re.I)
CHINESE_DATE = re.compile(r'^(?:(?P<year>\d{4})年)?(?P<month>\d{1,2})月(?P<day>\d{1,2})[日号](?:\s+.*)?$')
ISO_DATE = re.compile(r'^(?P<year>\d{4})[-/](?P<month>\d{1,2})[-/](?P<day>\d{1,2})(?:\s+.*)?$')
RELATIVE_DATE = re.compile(r'^(Today|Yesterday|今天|昨天|前天|(?:星期|周)[一二三四五六日天]|Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)(?:\s+(?:at\s+)?\d{1,2}:\d{2}(?:\s*[AP]M)?)?$', re.I)


def date_separator(caption, anchor_date=None):
    text = caption.strip().strip('\u200e\u200f').strip()
    match = ENGLISH_DATE.fullmatch(text)
    month = MONTHS[match['month'][:3].lower()] if match else None
    if match is None:
        match = CHINESE_DATE.fullmatch(text) or ISO_DATE.fullmatch(text)
        month = int(match['month']) if match else None
    if match:
        year = int(match['year']) if match['year'] else None
        day = int(match['day'])
        if not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(year or 2000, month)[1]:
            return None
        return {'date': f'{year:04d}-{month:02d}-{day:02d}' if year else f'{month:02d}-{day:02d}',
                'date_label': text, 'date_year': year, 'date_source': 'ui_separator',
                'date_precision': 'day' if year else 'month-day'}
    if RELATIVE_DATE.fullmatch(text):
        separator = {'date': None, 'date_label': text, 'date_year': None,
                     'date_source': 'ui_separator', 'date_precision': 'relative-label'}
        if anchor_date is not None:
            resolved = relative_date(text, anchor_date)
            if resolved is not None:
                # The phone rolls its relative separators every midnight.
                # Anchor them to an absolute date at capture time so saved
                # bubbles can keep rolling (今天/昨天/x月x日) while displayed.
                separator.update(date=resolved.isoformat(), date_year=resolved.year,
                                 date_anchor='capture')
        return separator
    return None


def relative_date(text, anchor_date):
    """Resolve a phone relative separator to an absolute date.

    ``anchor_date`` is the phone-local date of the capture. iOS shows
    weekday names only for earlier-this-week messages, so the most recent
    matching weekday before the anchor is the correct resolution.
    """
    if not isinstance(anchor_date, date) or isinstance(anchor_date, datetime):
        return None
    day = re.sub(r'\s+(?:at\s+)?\d{1,2}:\d{2}(?:\s*[APap][Mm])?$', '', text.strip()).strip()
    key = day.lower()
    if key in ('today', '今天'):
        return anchor_date
    if key in ('yesterday', '昨天'):
        return anchor_date - timedelta(days=1)
    if key == '前天':
        return anchor_date - timedelta(days=2)
    weekdays = {'mon': 0, 'monday': 0, 'tue': 1, 'tuesday': 1, 'wed': 2, 'wednesday': 2,
                'thu': 3, 'thursday': 3, 'fri': 4, 'friday': 4, 'sat': 5, 'saturday': 5,
                'sun': 6, 'sunday': 6}
    chinese_weekdays = {'一': 0, '二': 1, '三': 2, '四': 3, '五': 4, '六': 5, '日': 6, '天': 6}
    chinese = re.fullmatch(r'(?:星期|周)([一二三四五六日天])', day)
    target = chinese_weekdays[chinese[1]] if chinese else weekdays.get(key)
    if target is None:
        return None
    back = (anchor_date.weekday() - target) % 7
    if back == 0:
        # A weekday separator never labels the anchor day itself; iOS would
        # have shown "Today"/"昨天". Same weekday means one week earlier.
        back = 7
    return anchor_date - timedelta(days=back)


def parse_bubbles(records, contact, anchor_date=None):
    header = {'caption': contact + ', Show Conversation Details, Button'}
    messages, unknown, date = [], [], {}
    status_target = None
    for record in records:
        caption = record.get('caption') or ''
        status = parse_status(caption)
        if status:
            if status_target is not None:
                update_status(status_target, status)
            continue
        if caption.strip() in ('Send failure, Button', '发送失败, 按钮'):
            continue
        _, parsed, unclassified = parse_records([header, record])
        if parsed:
            message = dict(parsed[0])
        elif 'Includes picture' in caption:
            side = ('outgoing' if caption.startswith(('Your iMessage,', 'Your Message,', 'Your SMS,', 'Your Text Message,'))
                    else 'incoming' if caption.startswith(contact + ', ') else 'unknown')
            message = {'side': side, 'kind': 'attachment', 'text': '[图片：未读取图片内容]',
                       'time': None, 'element_id': record.get('platform_identifier'), 'raw_caption': caption}
        else:
            status_target = None
            separator = date_separator(caption, anchor_date)
            if separator:
                date = separator
            # Link-preview summaries can use the same Message prefix as the
            # composer, without exposing sender or timestamp. Preserve them for
            # review instead of silently losing content or inventing a bubble.
            if caption.startswith('Message, ') and caption not in (
                    'Message, iMessage', 'Message, Text Message', 'Message, Text Message, SMS'):
                if not unclassified:
                    unclassified = [record]
            unknown.extend(unclassified)
            continue
        message.update(date)
        message['sequence'] = len(messages) + 1
        messages.append(message)
        status_target = message
    return messages, unknown


def _clock_minutes(value):
    match = re.fullmatch(r'(\d{1,2}):(\d{2})\s*([ap]m)?', (value or '').strip(), re.I)
    if not match:
        return None
    hour = int(match[1])
    if match[3] and match[3].lower() == 'pm':
        hour = hour % 12 + 12
    return hour * 60 + int(match[2])


def anchor_saved_messages(messages, created):
    """Best-effort repair of saved bubbles whose relative labels went stale.

    Relative separators ("Today 10:26") stored before date anchoring existed
    are resolved against the record's save date. A "Today" group whose clock
    is later than the save moment cannot belong to the save day: the label
    survived from an earlier capture, so it is pushed back to the following
    group's date (or the day before when nothing follows it).
    """
    if not messages:
        return list(messages)
    try:
        saved_at = datetime.fromisoformat(str(created or ''))
        anchor = saved_at.date()
    except (ValueError, TypeError):
        saved_at = None
        anchor = None
    rows = [dict(message) for message in messages]
    stale_today = set()
    if anchor is not None:
        for index, message in enumerate(rows):
            if message.get('date') or message.get('date_source') != 'ui_separator':
                continue
            absolute = relative_date(message.get('date_label') or '', anchor)
            if absolute is None:
                continue
            message['date'] = absolute.isoformat()
            message['date_year'] = absolute.year
            message['date_anchor'] = message.get('date_anchor') or 'backfill'
            if saved_at is not None and (message.get('date_label') or '').strip().lower().startswith(('today', '今天')):
                clock = _clock_minutes(message.get('time'))
                if clock is not None and clock > saved_at.hour * 60 + saved_at.minute:
                    stale_today.add(index)
        for index in range(len(rows) - 1, -1, -1):
            if index not in stale_today:
                continue
            following_date = rows[index + 1].get('date') if index + 1 < len(rows) else None
            current = rows[index]
            if following_date:
                current['date'] = following_date
                current['date_year'] = int(following_date[:4])
            elif current.get('date'):
                previous = anchor - timedelta(days=1)
                current['date'] = previous.isoformat()
                current['date_year'] = previous.year
    return rows
