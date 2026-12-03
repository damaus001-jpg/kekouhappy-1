"""Persist per-device status marks (待解IM / 待换卡 / 待跟进) server-side.

These marks used to live only in the browser localStorage, so an installer
upgrade, a different browser entry point or a webview storage partition
rebuild could silently drop them.  The dashboard now mirrors them into
``.device-data/workspace/device-marks.json`` and keeps localStorage as a
local cache only.
"""
import json
import threading
from pathlib import Path

MAX_LABEL_NUMBER_CHARS = 16
MAX_BODY_BYTES = 1 << 20  # 1 MiB safety ceiling


def _clean_label(value):
    if not isinstance(value, dict):
        return None
    cleaned = {}
    number = value.get('number')
    if isinstance(number, str):
        number = number.strip()[:MAX_LABEL_NUMBER_CHARS]
        if number:
            cleaned['number'] = number
    for key in ('pending_im', 'pending_card', 'followup'):
        if isinstance(value.get(key), bool):
            cleaned[key] = value[key]
    if value.get('remark') == '待跟进':
        cleaned.setdefault('followup', True)
    return cleaned if cleaned else None


class DeviceMarks:
    """Thread-safe JSON snapshot store for device status marks."""

    def __init__(self, root):
        self.path = Path(root) / 'workspace' / 'device-marks.json'
        self.lock = threading.Lock()

    def _empty(self):
        return {'version': 1, 'labels': {}, 'followups': {}}

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return self._empty()

    def snapshot(self):
        with self.lock:
            return self._read()

    def replace(self, body):
        """Validate and atomically persist the full labels/followups snapshot."""
        if not isinstance(body, dict):
            raise ValueError('请求内容无效')
        labels_body = body.get('labels') or {}
        followups_body = body.get('followups') or {}
        if not isinstance(labels_body, dict) or not isinstance(followups_body, dict):
            raise ValueError('请求内容无效')
        labels = {}
        for udid, value in labels_body.items():
            if not isinstance(udid, str) or not udid.strip():
                continue
            cleaned = _clean_label(value)
            if cleaned is not None:
                labels[udid.strip()] = cleaned
        followups = {}
        for udid, value in followups_body.items():
            if not isinstance(udid, str) or not udid.strip():
                continue
            if isinstance(value, dict):
                followups[udid.strip()] = value
        data = {'version': 1, 'labels': labels, 'followups': followups}
        payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
        if len(payload) > MAX_BODY_BYTES:
            raise ValueError('标记数据过大，保存失败')
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_bytes(payload)
            tmp.replace(self.path)
        return data
