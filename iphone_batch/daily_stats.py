"""Today's sent/replied number statistics for the device list footer."""
import json
from datetime import date, datetime
from pathlib import Path


def local_date(value):
    try:
        parsed = datetime.fromisoformat(str(value or ''))
    except (ValueError, TypeError):
        return None
    return parsed.astimezone().date() if parsed.tzinfo else parsed.date()


def sent_numbers_today(root, today=None):
    """Distinct phone numbers with a verified send today, task or manual."""
    from native_conversation import phone_key
    today = today or date.today()
    sent = set()
    for item_path in (Path(root) / 'workspace' / 'sms-tasks').glob('*/items/*.json'):
        try:
            item = json.loads(item_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if item.get('status') != 'sent_verified':
            continue
        sent_at = local_date(item.get('sent_at') or item.get('last_send_at'))
        if sent_at != today:
            continue
        number = phone_key(item.get('number') or '')
        if number:
            sent.add(number)
    for path in (Path(root) / 'workspace' / 'replies').glob('*.json'):
        try:
            record = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if record.get('status') != 'sent_verified':
            continue
        if local_date(record.get('sent_at')) != today:
            continue
        number = phone_key(record.get('phone_number') or '')
        if number:
            sent.add(number)
    return sent


def replied_numbers_today(root, devices, sent, today=None):
    """Among today's sent numbers, how many have a walled incoming reply."""
    from native_conversation import phone_key
    from message_archive import conversations
    replied = set()
    for device in devices:
        for record in conversations(device, Path(root) / 'diagnostics'):
            number = phone_key(record.get('phone_number') or record.get('contact') or '')
            if not number or number not in sent:
                continue
            if any(message.get('side') == 'incoming' for message in record.get('messages', [])):
                replied.add(number)
    return replied


def daily_stats(root, devices):
    today = date.today()
    sent = sent_numbers_today(root, today)
    replied = replied_numbers_today(root, devices, sent, today)
    return {'day': today.isoformat(), 'sent_today': len(sent), 'replied_today': len(replied)}
