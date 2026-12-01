"""Archive and read original conversations without translation or phone access."""
import json
import threading
from pathlib import Path
from bubble_records import anchor_saved_messages
from bubble_status import enrich_saved


_archive_cache = {}
_archive_lock = threading.Lock()
_ARCHIVE_CACHE_LIMIT = 768


def archive_reading(source):
    source = Path(source)
    value = json.loads(source.read_text(encoding='utf-8-sig'))
    for message in value.get('messages', []):
        message.pop('translation_zh', None)
    value.pop('translation', None)
    value['translation_enabled'] = False
    output = source.with_name(source.stem+'-reading.json')
    output.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'output': str(output), 'messages': len(value.get('messages', [])),
            'translation_enabled': False, 'api_requests': 0}


def _cached(path, stat, loader):
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _archive_lock:
        cached = _archive_cache.get(key)
    if cached is None:
        cached = loader()
        with _archive_lock:
            if len(_archive_cache) >= _ARCHIVE_CACHE_LIMIT:
                _archive_cache.clear()
            _archive_cache[key] = cached
    return cached


def persist_anchored(path):
    """Backfill relative dates in one saved wall file and write them back once.

    Returns True when the file was rewritten with date_anchored set.
    """
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        return False
    if value.get('date_anchored') is True:
        return False
    value['messages'] = anchor_saved_messages(value.get('messages', []), value.get('created'))
    value['date_anchored'] = True
    try:
        temp = path.with_suffix('.anchor-tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
        return True
    except OSError:
        return False


def conversations(device, directory=None):
    directory = Path(directory) if directory else Path(__file__).resolve().parent / '.device-data' / 'diagnostics'
    results = []
    paths = [*directory.glob('*-reading.json'), *directory.glob('*-translated.json')]
    for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            stat = path.stat()
            value = _cached(path, stat, lambda path=path: json.loads(path.read_text(encoding='utf-8-sig')))
        except (OSError, ValueError, TypeError):
            continue
        if value.get('device') != device or not value.get('contact'):
            continue
        if value.get('bounded_complete') is False and (value.get('incremental') or {}).get('overlap_confirmed') is False:
            reading = value.get('reading_messages')
            rounds = (value.get('traversal') or {}).get('rounds', [])
            if not reading and rounds:
                from reading_progress import visible_messages
                first = rounds[0]
                reading = visible_messages(first.get('node_checks', []), first.get('messages', []),
                                           reverse=first.get('summary', {}).get('direction') == 'up')
            if reading and len(reading) >= len(value.get('messages', [])):
                value['messages'] = reading
        enrich_saved(value)
        if value.get('date_anchored') is not True:
            value['messages'] = anchor_saved_messages(value.get('messages', []), value.get('created'))
        results.append({'id': path.stem, 'contact': value['contact'], 'created': value.get('created'),
                        'source': value.get('source', 'saved'), 'phone_number': value.get('phone_number'),
                        'context_fingerprint': value.get('context_fingerprint'),
                        'native_context': value.get('native_context'),
                        'scope': value.get('scope'),
                        'history_complete': value.get('history_complete', False),
                        'baseline_complete': value.get('baseline_complete', False),
                        'incremental': value.get('incremental'),
                        'messages': [{key: m.get(key) for key in (
                            'sequence', 'side', 'time', 'date', 'date_label', 'date_precision',
                            'date_year', 'date_source', 'element_id', 'text', 'kind', 'translation_zh',
                            'message_id', 'guid', 'database_id', 'transport', 'is_read', 'record_source',
                            'has_attachments', 'decode_error', 'bubble_status', 'reading_pending')}
                            for m in value.get('messages', [])]})
    return results
