"""Durable scheduler for explicitly submitted bulk SMS tasks.

The scheduler never retries a unit after its sender has persisted send_requested:
the phone may have accepted the message even when the host did not get a receipt.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
import random
import re
import threading
import time
import uuid
from pathlib import Path

from send_policy import validate_send_text


TASK_ID = re.compile(r"^[a-f0-9]{32}$")
PHONE = re.compile(r"^\+[1-9][0-9]{6,14}$")
TERMINAL = {"completed", "completed_with_errors", "failed", "uncertain", "cancelled"}
MAX_IN_FLIGHT = 3


class SmsTaskWait(RuntimeError):
    """The task is valid but the assigned device is temporarily unavailable."""


def _iso_now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def _epoch(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.timestamp() if parsed.tzinfo is not None else 0
    except (TypeError, ValueError):
        return 0


def _phone_key(value):
    """Normalise a phone number for reply matching (keeps a leading +)."""
    digits = re.sub(r"\D", "", str(value or ""))
    return "+" + digits if digits else ""


def _scheduled_epoch(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("定时开始时间无效")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("定时开始时间无效") from None
    if dt.tzinfo is None:
        raise ValueError("定时开始时间必须包含时区")
    epoch = dt.timestamp()
    if epoch <= time.time():
        raise ValueError("请选择未来的定时开始时间")
    return epoch


SCHEDULE_ALIASES = {
    "windowStart": "window_start", "windowEnd": "window_end",
    "intervalMean": "interval_mean", "perHour": "per_hour", "startDate": "start_date",
}


def _validate_schedule(body):
    """Validate the daily-window block: window, lognormal pace, per-hour guard.

    The per-hour limit is a guard rail, not a throughput target: the actual
    pace comes from ``interval_mean`` drawn from a lognormal distribution.
    """
    schedule = body.get("schedule")
    if not isinstance(schedule, dict):
        raise ValueError("每日窗口参数无效")
    # 兼容旧前端提交的驼峰键（windowStart 等）：v0.1.38 起前端与后端字段名
    # 不一致，导致每日窗口任务一直报“参数无效”（用户 2026-12-04 实机发现）。
    schedule = {SCHEDULE_ALIASES.get(name, name): value for name, value in schedule.items()}
    if set(schedule) - {"window_start", "window_end",
                        "interval_mean", "sigma", "per_hour", "start_date"}:
        raise ValueError("每日窗口参数无效")
    window_start = schedule.get("window_start")
    window_end = schedule.get("window_end")
    if not isinstance(window_start, str) or not isinstance(window_end, str):
        raise ValueError("每日窗口时间无效")
    try:
        start = datetime.strptime(window_start, "%H:%M")
        end = datetime.strptime(window_end, "%H:%M")
    except ValueError:
        raise ValueError("每日窗口时间格式无效") from None
    if start >= end:
        raise ValueError("每日窗口结束时间必须晚于开始时间（暂不支持跨零点窗口）")
    start_date = schedule.get("start_date")
    if start_date is not None:
        if not isinstance(start_date, str):
            raise ValueError("每日窗口开始日期无效")
        try:
            first_day = datetime.strptime(start_date, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("每日窗口开始日期格式无效") from None
        if first_day < datetime.fromtimestamp(time.time()).astimezone().date():
            raise ValueError("每日窗口开始日期不能早于今天")
    else:
        start_date = datetime.fromtimestamp(time.time()).astimezone().date().isoformat()
    interval_mean = schedule.get("interval_mean")
    if type(interval_mean) is not int or not 30 <= interval_mean <= 7200:
        raise ValueError("平均间隔须为 30–7200 秒")
    sigma = schedule.get("sigma")
    if isinstance(sigma, bool) or not isinstance(sigma, (int, float)) or not 0.05 <= sigma <= 1.5:
        raise ValueError("间隔波动 σ 须在 0.05–1.5 之间")
    per_hour = schedule.get("per_hour")
    if type(per_hour) is not int or not 1 <= per_hour <= 60:
        raise ValueError("每小时最多条数须为 1–60")
    return {"window_start": window_start, "window_end": window_end,
            "interval_mean": interval_mean, "sigma": float(sigma), "per_hour": per_hour,
            "start_date": start_date}


class SmsTaskRunner:
    def __init__(self, root, device_lookup, deliver, stopping, *, max_workers=20, device_activity=None,
                 publish_input_blocks=None):
        self.root = Path(root) / "workspace" / "sms-tasks"
        self.root.mkdir(parents=True, exist_ok=True)
        self.device_lookup = device_lookup
        self.deliver = deliver
        self.stopping = stopping
        self.device_activity = device_activity or (lambda device, busy: None)
        self.max_workers = max(1, min(int(max_workers), MAX_IN_FLIGHT))
        self.slots = threading.BoundedSemaphore(self.max_workers)
        self.lock = threading.RLock()
        self.jobs = {}
        self.active_id = None
        self.halt = threading.Event()
        self.in_flight = set()
        self.resuming = set()
        self.publish_input_blocks = publish_input_blocks or (lambda devices: None)
        self.input_blocks = None
        self._reply_cache = (0.0, set())
        self._load()
        self._publish_input_blocks()

    def _path(self, identifier):
        if not isinstance(identifier, str) or not TASK_ID.fullmatch(identifier):
            raise ValueError("短信任务编号无效")
        return self.root / (identifier + ".json")

    def _unit_path(self, identifier, index):
        if type(index) is not int or not 0 <= index < 10000:
            raise ValueError("短信任务号码序号无效")
        return self.root / identifier / "items" / (f"{index:05d}.json")

    def _write_unit(self, identifier, item, *, status="ready", error=None):
        path = self._unit_path(identifier, item["index"])
        path.parent.mkdir(parents=True, exist_ok=True)
        value = {"version": 1, "task_id": identifier, "index": item["index"],
                 "device": item["device"], "number": item["number"], "text": item["text"],
                 "status": status, "updated_at": _iso_now(), "error": error}
        value['next_delay_seconds'] = item.get('next_delay_seconds')
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        return path

    @staticmethod
    def write_unit_status(path, value, status, *, error=None, sent_at=None):
        value.update(status=status, updated_at=_iso_now(), error=error)
        if sent_at:
            value["sent_at"] = sent_at
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        return value

    def unit_path(self, identifier, index):
        return self._unit_path(identifier, index)

    @staticmethod
    def _read_unit(path):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, job):
        job["updated_at"] = _iso_now()
        path = self._path(job["id"])
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def _load(self):
        for path in self.root.glob("[0-9a-f]" * 32 + ".json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(job, dict) or job.get("id") != path.stem:
                    continue
                job['concurrency'] = min(MAX_IN_FLIGHT, job.get('concurrency', 1))
                if job.get("status") in ("running", "paused"):
                    was_paused = job.get("status") == "paused"
                    for item in job.get("items", []):
                        unit = self._read_unit(self._unit_path(job["id"], item.get("index")))
                        recovery = unit.get('list_recovery', {}).get('outcome')
                        if item.get('status') == 'sending' and recovery in ('started', 'failed'):
                            job['paused_devices'] = sorted(set(job.get('paused_devices', ())) | {item['device']})
                        if unit.get("status") == "sent_verified":
                            item["status"] = "sent_verified"
                            item["last_send_at"] = unit.get("sent_at")
                            continue
                        if unit.get("status") == "send_requested" or item.get("status") in ("send_requested", "uncertain"):
                            item["status"] = "uncertain"
                            item["send_requested"] = True
                            item["error"] = "工作台在发送期间关闭；请核对手机，系统不会自动重发"
                        elif item.get("status") == "sending":
                            if recovery:
                                item.update(status='failed', phase='failed',
                                            error='发送前失败，工作台在记录结果时关闭')
                            else:
                                item["status"] = "queued"
                                item["error"] = None
                    uncertain = any(item.get("status") == "uncertain" for item in job.get("items", []))
                    if was_paused:
                        job["status"] = "paused"
                        job["error"] = ("已暂停；存在发送结果不明的号码，需人工核对后继续"
                                        if uncertain else "已暂停：剩余号码未发送，可点“全部开始”恢复")
                    else:
                        job["status"] = "uncertain" if uncertain else "queued"
                        job["error"] = ("存在发送结果不明的号码，需人工核对；未自动重试"
                                        if uncertain else None)
                        if job.get('navigation_failed') and not uncertain:
                            job['status'] = 'failed'
                            job['error'] = '已发送，返回短信列表失败；该设备已停止，其余设备继续发送'
                    self._save(job)
                self.jobs[job["id"]] = job
            except (OSError, ValueError, TypeError):
                continue

    def create(self, body):
        if not isinstance(body, dict):
            raise ValueError("短信任务格式无效")
        if set(body) - {"name", "numbers", "texts", "devices", "concurrency", "startMode",
                        "startAt", "timezone", "schedule"}:
            raise ValueError("短信任务包含不支持的字段")
        name = body.get("name", "")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ValueError("任务名称须为 1–80 个字符")
        numbers = body.get("numbers")
        if not isinstance(numbers, list) or not numbers or len(numbers) > 10000:
            raise ValueError("号码数量须为 1–10000")
        normalized = []
        seen = set()
        for number in numbers:
            if not isinstance(number, str) or not PHONE.fullmatch(number):
                raise ValueError("号码必须是已规范化的国际号码")
            if number in seen:
                raise ValueError("号码列表存在重复号码，请重新导入")
            seen.add(number)
            normalized.append(number)
        texts = body.get("texts")
        if not isinstance(texts, list) or not texts or len(texts) > 1000:
            raise ValueError("短信正文至少一条，最多 1000 条")
        texts = [validate_send_text(text) for text in texts]
        if sum(len(text.encode("utf-8")) for text in texts) > 2 * 1024 * 1024:
            raise ValueError("短信正文总量超过 2 MB")
        devices = body.get("devices")
        if not isinstance(devices, dict) or not devices or len(devices) > 20:
            raise ValueError("请至少选择一台、最多 20 台设备")
        mode = body.get("startMode")
        if mode not in ("immediate", "scheduled", "daily_window"):
            raise ValueError("执行时间模式无效")
        schedule = None
        if mode == "daily_window":
            schedule = _validate_schedule(body)
        elif body.get("schedule") is not None:
            raise ValueError("非每日窗口任务不应包含窗口参数")
        # 用户于 2026-12-03 指定：每日窗口任务是常用的当日唯一模式——
        # 当天已有活动中的每日窗口任务时，当日不允许再创建其它任务。
        today_window = datetime.now().astimezone().date()
        active_states = ("queued", "scheduled", "waiting_for_device", "running", "paused")
        for existing in self.jobs.values():
            existing_schedule = existing.get("schedule")
            if not existing_schedule or existing.get("status") not in active_states:
                continue
            try:
                start_day = datetime.strptime(existing_schedule.get("start_date") or "", "%Y-%m-%d").date()
            except ValueError:
                start_day = datetime.fromisoformat((existing.get("created_at") or "")[:10]).date() \
                    if len(existing.get("created_at") or "") >= 10 else today_window
            if start_day <= today_window:
                raise ValueError('当日已有每日窗口任务「' + str(existing.get("name") or "未命名") +
                                 '」正在活动；当天只能运行这一个任务。请先取消该任务，或等它完成后，再创建其它任务')
        selected = []
        current = self.device_lookup()
        for udid, interval in devices.items():
            if not isinstance(udid, str) or udid not in current:
                raise ValueError("所选设备已不存在，请刷新后重试")
            if not isinstance(interval, dict) or set(interval) - {"min", "max"}:
                raise ValueError("设备发送间隔无效")
            if mode == "daily_window":
                # Daily-window jobs share the task-level lognormal pace; the
                # per-device min/max fields are ignored for this mode.
                selected.append({"udid": udid, "window_offset": None, "recent_sends": []})
                continue
            low, high = interval.get("min"), interval.get("max")
            if (type(low) is not int or type(high) is not int or low < 1 or high < low or high > 86400):
                raise ValueError("设备发送间隔须为 1–86400 秒，最大值不能小于最小值")
            selected.append({"udid": udid, "min": low, "max": high})
        if len({row["udid"] for row in selected}) != len(selected):
            raise ValueError("设备列表存在重复项")
        concurrency = body.get("concurrency")
        if type(concurrency) is not int or not 1 <= concurrency <= min(MAX_IN_FLIGHT, len(selected)):
            raise ValueError("在途自动发送同时最多 3 台，且不能超过所选设备数")
        start_at = None
        due_at = time.time()
        if mode == "scheduled":
            start_at = body.get("startAt")
            due_at = _scheduled_epoch(start_at)
        elif body.get("startAt") is not None:
            raise ValueError("立即发送或每日窗口任务不应包含定时时间")
        zone = body.get("timezone")
        if zone is not None and (not isinstance(zone, str) or len(zone) > 100):
            raise ValueError("本地时区标识无效")

        identifier = uuid.uuid4().hex
        # Never re-send numbers already confirmed today by any task. The
        # user may intentionally follow up on older days, so the check is
        # limited to tasks created on the same local day.
        today = datetime.now().astimezone().date().isoformat()
        sent_today = {item['number'] for job in self.jobs.values()
                      if (job.get('created_at') or '')[:10] == today
                      for item in job.get('items', [])
                      if item.get('status') == 'sent_verified'}
        removed_duplicates = [number for number in normalized if number in sent_today]
        normalized = [number for number in normalized if number not in sent_today]
        if not normalized:
            raise ValueError('名单中所有号码今天都已发送过，未创建任务')
        items = []
        for index, number in enumerate(normalized):
            owner = selected[index % len(selected)]
            items.append({"index": index, "number": number, "text": texts[index % len(texts)],
                          "task_id": identifier, "device": owner["udid"], "status": "queued", "attempts": 0,
                          "last_send_at": None, "error": None})
        now = _iso_now()
        job = {"version": 1, "id": identifier, "name": name.strip(), "created_at": now,
               "updated_at": now, "start_mode": mode, "start_at": start_at, "due_at": due_at,
               "timezone": zone, "schedule": schedule,
               "concurrency": concurrency, "devices": selected, "texts": texts,
               "status": "queued" if mode != "scheduled" else "scheduled",
               "removed_duplicates": removed_duplicates,
               "paused_devices": [], "cancelled_devices": [],
               "items": items, "cancel_requested": False, "error": None}
        with self.lock:
            self._save(job)
            self.jobs[identifier] = job
        return self.snapshot(identifier)

    def snapshot(self, identifier):
        with self.lock:
            job = self.jobs.get(identifier)
            if not job:
                raise ValueError("短信任务不存在")
            return self._public(job)

    def list(self, limit=20):
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda row: row.get("created_at", ""), reverse=True)
            return [self._public(job) for job in jobs[:max(1, min(int(limit), 100))]]

    def _reply_index(self):
        """(device, 号码) 集合：短信账本里存在 incoming 消息的会话。

        用户于 2026-12-05 指定任务列表显示回复数与回复率。回复数按号码去重，
        数据源为 message-ledger 中 side=incoming 的消息；扫描结果缓存 60 秒，
        避免每次刷新任务列表都重读全部账本。
        """
        now = time.monotonic()
        cached_at, cached = self._reply_cache
        if cached_at and now - cached_at < 60:
            return cached
        directory = self.root.parent / 'message-ledger'
        incoming = set()
        if directory.is_dir():
            for path in directory.glob('*.json'):
                try:
                    value = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                device = value.get('device')
                contact = _phone_key(value.get('contact'))
                if not device or not contact:
                    continue
                if any(message.get('side') == 'incoming' for message in value.get('messages') or []):
                    incoming.add((device, contact))
        self._reply_cache = (now, incoming)
        return incoming

    def daily_summary(self, day=None):
        with self.lock:
            jobs=[job for job in self.jobs.values() if
                  (job.get('created_at','')[:10] == day if day else True)]
            incoming = self._reply_index()
            rows=[]
            for job in jobs:
                items=job.get('items',[])
                sent=[item for item in items if item.get('status')=='sent_verified']
                failed=[item for item in items if item.get('status') in ('failed','uncertain','skipped') or item.get('phase')=='return_failed']
                detailed=sum(bool(item.get('had_existing_conversation')) for item in sent)
                replied=len({_phone_key(item.get('number')) for item in sent
                             if (item.get('device'), _phone_key(item.get('number'))) in incoming})
                reply_rate=round(replied/len(sent)*100, 1) if sent else 0.0
                rows.append({'id':job['id'],'name':job.get('name',''),'date':job.get('created_at','')[:10],
                    'status':job.get('status'),'created_at':job.get('created_at'),
                    'due_at':job.get('due_at'),'total':len(items),'sent':len(sent),'failed':len(failed),
                    'replied':replied,'reply_rate':reply_rate,
                    'detailed':detailed,'new':len(sent)-detailed,
                    'failed_numbers':[{'number':i.get('number'),'device':i.get('device'),'error':i.get('error')} for i in failed]})
        # 用户于 2026-12-02 指定：任务列表按创建日期倒序，最新任务排最上。
        rows.sort(key=lambda row: -_epoch(row.get('created_at')))
        return rows

    @staticmethod
    def _public(job):
        counts = {}
        for item in job.get("items", []):
            counts[item.get("status", "unknown")] = counts.get(item.get("status", "unknown"), 0) + 1
        paused_devices = set(job.get("paused_devices") or ())
        cancelled_devices = set(job.get("cancelled_devices") or ())
        device_rows=[]
        for device in job.get('devices', []):
            assigned=[item for item in job.get('items', []) if item.get('device')==device.get('udid')]
            device_rows.append({'udid':device['udid'], 'total':len(assigned),
                'sent':sum(item.get('status')=='sent_verified' for item in assigned),
                'remaining':sum(item.get('status') not in ('sent_verified','cancelled','skipped') for item in assigned),
                'failed':sum(item.get('status') in ('failed','uncertain','skipped') or item.get('phase')=='return_failed' for item in assigned),
                'paused':device['udid'] in paused_devices,
                'cancelled':device['udid'] in cancelled_devices,
                'failure':next((item.get('error') for item in assigned if item.get('error')),None)})
        public_devices = [{key: value for key, value in row.items()
                           if key not in ("recent_sends", "window_offset")}
                          for row in job.get("devices", [])]
        return {key: value for key, value in job.items() if key not in ("texts", "items", "devices")} | {
            "devices": public_devices,
            "total": len(job.get("items", [])), "counts": counts, "device_progress":device_rows,
            'in_flight': len({item['device'] for item in job.get('items', []) if item.get('status') == 'sending'}),
            'waiting_window': len({item['device'] for item in job.get('items', [])
                if item.get('status') == 'queued' and item.get('phase') == 'waiting_window'}),
            'waiting_next_compose': len({item['device'] for item in job.get('items', [])
                if item.get('status') == 'queued' and item.get('phase') == 'waiting_next_compose'}),
            "items": [{key: item.get(key) for key in
                       ("index", "number", "device", "status", "phase", "last_send_at", "next_compose_at", "error")}
                      for item in job.get("items", [])]}

    def cancel(self, identifier):
        with self.lock:
            job = self.jobs.get(identifier)
            if not job:
                raise ValueError("短信任务不存在")
            if job.get("status") in TERMINAL:
                return self._public(job)
            job["cancel_requested"] = True
            if job.get("status") != "running":
                job["status"] = "cancelled"
                for item in job.get("items", []):
                    if item.get("status") == "queued":
                        item["status"] = "cancelled"
            self._save(job)
            if self.active_id == identifier:
                self.halt.set()
            self._publish_input_blocks()
            return self._public(job)

    def pause(self, identifier):
        """Pause before the next number; every queued number stays resumable.

        An in-flight unit finishes and records its real result. Pausing a job
        that is not the one currently running must not disturb the running job.
        """
        with self.lock:
            job = self.jobs.get(identifier)
            if not job:
                raise ValueError("短信任务不存在")
            if job.get("status") in TERMINAL or job.get("status") == "paused":
                return self._public(job)
            job["paused"] = True
            job["status"] = "paused"
            job["error"] = "已暂停：剩余号码未发送，可点“全部开始”恢复"
            self._save(job)
            if self.active_id == identifier:
                self.halt.set()
            self._publish_input_blocks()
            return self._public(job)

    def _job_device(self, identifier, udid):
        job = self.jobs.get(identifier)
        if not job:
            raise ValueError("短信任务不存在")
        if udid not in {row["udid"] for row in job.get("devices", [])}:
            raise ValueError("任务中不存在该设备")
        return job

    def pause_device(self, identifier, udid):
        with self.lock:
            job = self._job_device(identifier, udid)
            paused = set(job.get("paused_devices") or ())
            if udid not in paused:
                job["paused_devices"] = sorted(paused | {udid})
                try:
                    self._save(job)
                except OSError:
                    job['paused_devices'] = sorted(paused)
                    raise
                self._publish_input_blocks()
            return self._public(job)

    def resume_device(self, identifier, udid, verify=None):
        with self.lock:
            job = self._job_device(identifier, udid)
            if udid not in job.get("paused_devices", ()):
                return self._public(job)
            if udid in self.in_flight or udid in self.resuming:
                raise ValueError('此设备正在完成交接，请稍候')
            self.resuming.add(udid)
        try:
            with self.lock:
                self._publish_input_blocks()
            if verify is not None:
                verify()
            with self.lock:
                job = self._job_device(identifier, udid)
                if job.get('status') in TERMINAL or udid in job.get('cancelled_devices', ()):
                    raise ValueError('该设备的发送任务已结束')
                job['paused_devices'] = sorted(set(job.get('paused_devices', ())) - {udid})
                try:
                    self._save(job)
                except OSError:
                    job['paused_devices'] = sorted(set(job['paused_devices']) | {udid})
                    raise
                return self._public(job)
        finally:
            with self.lock:
                self.resuming.discard(udid)
                self._publish_input_blocks()

    def cancel_device(self, identifier, udid):
        with self.lock:
            job = self._job_device(identifier, udid)
            cancelled = set(job.get("cancelled_devices") or ())
            changed = udid not in cancelled
            if changed:
                job["cancelled_devices"] = sorted(cancelled | {udid})
                for item in job.get("items", []):
                    if item.get("device") == udid and item.get("status") == "queued":
                        item["status"] = "cancelled"
                        item["error"] = "已取消此设备的剩余号码"
            self._save(job)
            self._publish_input_blocks()
            return self._public(job)

    def _pending_devices(self, job):
        return ({item['device'] for item in job['items'] if item['status'] in ('queued', 'sending')}
                - set(job.get('cancelled_devices', ())))

    def _paused_devices(self):
        devices = set()
        for job in self.jobs.values():
            paused = set(job.get('paused_devices', ()))
            if paused and job['status'] not in TERMINAL:
                devices |= paused & self._pending_devices(job)
        return devices

    def _publish_input_blocks(self):
        automatic = set()
        for job in self.jobs.values():
            if self._owns_send_queue(job):
                automatic |= self._pending_devices(job)
        blocked = (automatic - self._paused_devices()) | self.in_flight | self.resuming
        if self.input_blocks != blocked:
            self.publish_input_blocks(blocked)
            self.input_blocks = blocked

    def _owns_send_queue(self, job):
        return (job['status'] == 'waiting_for_device'
                or (job['id'] == self.active_id and job['status'] == 'running'
                    and not job.get('cancel_requested')))

    def active_device_status(self):
        """Return the task and handover state for each affected phone."""
        with self.lock:
            states = {}
            for job in self.jobs.values():
                if job['status'] in TERMINAL:
                    continue
                paused = set(job.get('paused_devices', ()))
                active = self._owns_send_queue(job)
                running = job['id'] == self.active_id
                if not (active or paused or running):
                    continue
                pending = self._pending_devices(job)
                for row in job['devices']:
                    udid = row['udid']
                    busy = running and udid in self.in_flight
                    old = states.get(udid, {})
                    if busy or (udid in pending and (active or udid in paused)
                                and not old.get('busy') and (udid in paused or not old)):
                        states[udid] = {'id': job['id'], 'paused': udid in paused,
                                        'busy': busy, 'resuming': udid in self.resuming}
            return states

    def active_identifier(self):
        with self.lock:
            job = self.jobs.get(self.active_id) if self.active_id else None
            if not job or job.get("status") not in ("running", "waiting_for_device"):
                return None
            return job.get("id")

    def resume_paused(self, identifier):
        """Resume a paused task: keep receipts and uncertain markers, queue the rest."""
        with self.lock:
            original = self.jobs.get(identifier)
            if not original or original.get("status") != "paused":
                raise ValueError("只能继续已暂停的任务")
            if self.active_id is not None:
                raise ValueError("请等待当前发送任务停止后再继续")
            job = deepcopy(original)
            for item in job["items"]:
                path = self._unit_path(identifier, item["index"])
                unit = self._read_unit(path)
                if path.exists() and (not unit or any(unit.get(key) != item.get(key)
                        for key in ("task_id", "index", "device", "number", "text"))):
                    raise ValueError("任务发送记录不匹配，不能继续")
                if unit.get("status") == "sent_verified":
                    item.update(status="sent_verified", phase="finished",
                                last_send_at=unit.get("sent_at"), error=None)
                    continue
                if item.get("status") == "cancelled":
                    continue
                if item.get("status") in ("uncertain", "skipped"):
                    item.update(status="skipped", phase="skipped",
                                error="发送结果不明，已跳过且未重发；请核对手机")
                    continue
                if (unit.get("send_requested_at") or unit.get("status") == "send_requested"
                        or item.get("status") in ("sending", "send_requested")):
                    raise ValueError("存在发送结果未确认的号码，禁止自动重发")
                if item.get("status") == "failed":
                    # Resume continues only the unsent queue; previously failed
                    # numbers stay failed until the owner uses 重发失败号码.
                    continue
                if item.get("status") != "queued":
                    raise ValueError("任务中存在不能自动继续的号码")
                item.update(status="queued", phase="waiting_slot", error=None)
            job.update(status="queued", due_at=time.time(), retry_at=0,
                       paused=False, cancel_requested=False,
                       navigation_failed=False, error=None)
            self._save(job)
            self.jobs[identifier] = job
            return self._public(job)

    def resume_unsent(self, identifier, include_uncertain=False):
        """Explicit recovery only; preserve receipts and reject any uncertain send.

        ``include_uncertain`` is an explicit, user-confirmed exception: the
        owner has checked the phone and states the uncertain numbers were not
        sent, so they may be replayed once.
        """
        with self.lock:
            original = self.jobs.get(identifier)
            if not original or original.get('status') not in ('failed', 'uncertain', 'completed_with_errors'):
                raise ValueError('只能继续失败、待核对或部分完成的任务')
            if self.active_id is not None:
                raise ValueError('请等待当前发送任务停止后再继续')
            job = deepcopy(original)
            for item in job['items']:
                path = self._unit_path(identifier, item['index'])
                unit = self._read_unit(path)
                if path.exists() and (not unit or any(unit.get(key) != item.get(key)
                        for key in ('task_id', 'index', 'device', 'number', 'text'))):
                    raise ValueError('任务发送记录不匹配，不能继续')
                if unit.get('status') == 'sent_verified':
                    item.update(status='sent_verified', phase='finished',
                                last_send_at=unit.get('sent_at'), error=None)
                    continue
                if item.get('status') in ('uncertain', 'skipped'):
                    if include_uncertain:
                        # Explicitly confirmed unsent by the owner. Clear the
                        # durable marker and re-queue this one number only.
                        item.update(status='queued', phase='waiting_slot', error=None)
                        self._write_unit(identifier, item)
                        continue
                    # An uncertain send may already have reached the phone.
                    # Skipping it keeps the durable send_requested marker intact.
                    item.update(status='skipped', phase='skipped',
                                error='发送结果不明，已跳过且未重发；请核对手机')
                    continue
                if (unit.get('send_requested_at') or unit.get('status') == 'send_requested'
                        or item.get('status') in ('sent_verified', 'sending', 'uncertain', 'send_requested')):
                    raise ValueError('存在发送结果未确认的号码，禁止自动重发')
                if item.get('status') not in ('failed', 'queued') or unit.get('status') not in (None, 'ready'):
                    raise ValueError('任务中存在不能自动继续的号码')
                item.update(status='queued', phase='waiting_slot', error=None)
            job.update(status='queued', due_at=time.time(), retry_at=0,
                       cancel_requested=False, navigation_failed=False, error=None)
            self._save(job)
            self.jobs[identifier] = job
            return self._public(job)

    def run(self):
        while not self.stopping.wait(.5):
            due = None
            try:
                with self.lock:
                    if self.active_id is not None:
                        continue
                    due = next((job for job in sorted(self.jobs.values(), key=lambda row: row.get("created_at", ""))
                                if job.get("status") in ("queued", "scheduled", "waiting_for_device") and
                                job.get("due_at", 0) <= time.time() and job.get("retry_at", 0) <= time.time()), None)
                    if due is None:
                        continue
                    self.active_id = due["id"]
                    self.halt.clear()
                    due["status"] = "running"
                    self._save(due)
                    self._publish_input_blocks()
                self._run_job(due["id"])
            finally:
                if due is not None:
                    with self.lock:
                        self.active_id = None
                        self._publish_input_blocks()

    def _get(self, identifier):
        with self.lock:
            return self.jobs[identifier]

    def _update_item(self, identifier, index, **changes):
        with self.lock:
            job = self.jobs[identifier]
            item = job["items"][index]
            item.update(changes)
            self._save(job)

    def _wait_interval(self, seconds, *, identifier=None, device=None):
        deadline = time.monotonic() + seconds
        while not self.halt.is_set() and not self.stopping.is_set():
            if identifier is not None and device is not None:
                job = self._get(identifier)
                if device in job.get("paused_devices", ()):
                    return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            self.halt.wait(min(.5, remaining))
        return False

    def _await_device(self, identifier, device):
        """Wait while this device is individually paused; False means stop this queue."""
        while True:
            if self.stopping.is_set() or self.halt.is_set():
                return False
            job = self._get(identifier)
            if job.get("cancel_requested") or device in job.get("cancelled_devices", ()):
                return False
            with self.lock:
                if device not in self._paused_devices():
                    return True
            self.halt.wait(.5)

    def _run_device(self, identifier, device):
        self._run_device_queue(identifier, device)

    def _window_epochs(self, schedule, now=None):
        """Today's [start, end] and the next window start in local wall-clock time.

        A window with a future ``start_date`` waits until that date; the
        first window is ``start_date``'s own [start, end] pair.
        """
        local = datetime.fromtimestamp(time.time() if now is None else now).astimezone()
        try:
            first_day = datetime.strptime(schedule.get("start_date") or "", "%Y-%m-%d").date()
        except ValueError:
            first_day = local.date()
        day = max(local.date(), first_day)

        def day_epoch(target, hhmm):
            hour, minute = map(int, hhmm.split(":"))
            return datetime.combine(target, datetime.strptime(hhmm, "%H:%M").time()).astimezone().timestamp()

        return (day_epoch(day, schedule["window_start"]),
                day_epoch(day, schedule["window_end"]),
                day_epoch(day + timedelta(days=1), schedule["window_start"]))

    def _lognormal_delay(self, schedule):
        """Sample one interval from a lognormal with the configured mean and sigma."""
        mean = schedule["interval_mean"]
        sigma = schedule["sigma"]
        mu = math.log(mean) - sigma * sigma / 2
        return max(1, int(round(random.lognormvariate(mu, sigma))))

    def _device_due(self, identifier, device, now=None):
        """Earliest compose time for one device, honouring window and rate guard."""
        job = self._get(identifier)
        schedule = job.get("schedule")
        current = time.time() if now is None else now
        if not schedule:
            return self._next_compose_at(identifier, device)
        row = next(row for row in job["devices"] if row["udid"] == device)
        window_start, window_end, tomorrow_start = self._window_epochs(schedule, current)
        offset = row.get("window_offset")
        if offset is None:
            # The first message of a window should not fire exactly on the hour.
            offset = random.uniform(0, 300)
            row["window_offset"] = offset
        if current < window_start:
            return window_start + offset
        if current >= window_end:
            return tomorrow_start + offset
        due = self._next_compose_at(identifier, device)
        if due < window_start:
            due = window_start + offset
        elif due > window_end:
            due = tomorrow_start + offset
        # Sliding 60-minute guard rail. The lognormal pace normally stays well
        # below the limit; this only postpones a burst that would exceed it.
        recent = [at for at in row.get("recent_sends", []) if at > current - 3600]
        row["recent_sends"] = recent
        if len(recent) >= schedule["per_hour"]:
            rate_ok = recent[0] + 3600
            if rate_ok > due:
                due = rate_ok
        if due > window_end:
            due = tomorrow_start + offset
        return due

    def _next_compose_at(self, identifier, device):
        """Persisted send-action clock; receipt and return navigation consume the gap."""
        job = self._get(identifier)
        interval = next(row for row in job['devices'] if row['udid'] == device)
        # One device's assigned queue is sequential. Only its latest known send
        # can constrain the next compose; avoid rereading every old unit file.
        for item in reversed(job['items']):
            if item['device'] != device or item.get('status') != 'sent_verified':
                continue
            unit = self._read_unit(self._unit_path(identifier, item['index']))
            anchor = _epoch(unit.get('send_requested_at')) or _epoch(unit.get('sent_at')) or _epoch(item.get('last_send_at'))
            delay = unit.get('next_delay_seconds') or item.get('next_delay_seconds') or interval.get('max') or 0
            return max(item.get('next_compose_at', 0), anchor + delay if anchor else 0)
        return 0

    def _run_device_queue(self, identifier, device):
        job = self._get(identifier)
        interval = next(row for row in job["devices"] if row["udid"] == device)
        schedule = job.get("schedule")
        indices = [item["index"] for item in job["items"] if item["device"] == device]
        for index in indices:
            if self.stopping.is_set() or self.halt.is_set():
                return
            job = self._get(identifier)
            if job.get("cancel_requested") or job.get("paused"):
                return
            if device in job.get("cancelled_devices", ()):
                return
            if not self._await_device(identifier, device):
                return
            item = job["items"][index]
            if item.get("status") != "queued":
                if item.get("status") == "uncertain":
                    # An uncertain send may already have reached the phone.
                    # Skip it in place and keep sending later numbers; the
                    # durable send_requested marker is never touched.
                    self._update_item(identifier, index, status='skipped', phase='skipped',
                                      error='发送结果不明，已跳过且未重发；请核对手机')
                continue
            due = self._device_due(identifier, device)
            while due > time.time():
                self._update_item(identifier, index,
                                  phase='waiting_window' if schedule else 'waiting_next_compose',
                                  next_compose_at=due)
                if not self._wait_interval(due - time.time(), identifier=identifier, device=device):
                    if not self._await_device(identifier, device):
                        return
                    due = self._device_due(identifier, device)
                    continue
                break
            self._update_item(identifier, index, phase='waiting_slot')
            while True:
                if not self._await_device(identifier, device):
                    return
                if not self.slots.acquire(timeout=.2):
                    continue
                with self.lock:
                    job = self.jobs[identifier]
                    if (not self.stopping.is_set() and not self.halt.is_set()
                            and not job.get('cancel_requested')
                            and device not in job.get('cancelled_devices', ())
                            and device not in self._paused_devices()):
                        self.in_flight.add(device)
                        break
                self.slots.release()
            try:
                self.device_activity(device, True)
                if schedule:
                    delay = self._lognormal_delay(schedule)
                else:
                    delay = random.randint(interval['min'], interval['max'])
                self._update_item(identifier, index, status='sending', attempts=1, error=None,
                                  next_delay_seconds=delay, phase='in_flight')
                unit_path = self._write_unit(identifier, self._get(identifier)['items'][index])
                try:
                    result = self.deliver(device, self._get(identifier),
                                          self._get(identifier)['items'][index], unit_path)
                    unit = self._read_unit(unit_path)
                    if result != 'sent_verified' or unit.get('status') != 'sent_verified':
                        raise RuntimeError('手机未确认发送结果')
                except SmsTaskWait as exc:
                    self._update_item(identifier, index, status='queued', phase='waiting_device', error=None)
                    with self.lock:
                        job = self.jobs[identifier]
                        if job.get('paused'):
                            job.update(status='paused', retry_at=0,
                                       error='已暂停：剩余号码未发送，可点“全部开始”恢复')
                        else:
                            job.update(status='waiting_for_device', retry_at=time.time() + 5,
                                       error=str(exc)[:300])
                        self._save(job)
                    self.halt.set()
                    return
                except Exception as exc:
                    unit = self._read_unit(unit_path)
                    recovery = unit.get('list_recovery', {})
                    blocked = recovery.get('outcome') in ('started', 'failed')
                    if not recovery and unit.get('preparation_stage'):
                        blocked = True  # The native worker exited before it could verify recovery.
                    reason = str(exc)[:300]
                    if blocked:
                        reason += '；未确认返回短信列表'
                        if recovery.get('error'):
                            reason += '：' + recovery['error']
                    if unit.get('status') == 'sent_verified':
                        self._update_item(identifier, index, status='sent_verified', phase='return_failed',
                            last_send_at=unit.get('sent_at'), error='已发送，返回短信列表失败：' + reason)
                        if not blocked:
                            with self.lock:
                                job = self.jobs[identifier]
                                job['navigation_failed'] = True
                                job['error'] = '已发送，返回短信列表失败；该设备已停止，其余设备继续发送'
                                self._save(job)
                            return
                    else:
                        requested = unit.get('status') == 'send_requested'
                        status = 'skipped' if requested else 'failed'
                        if requested:
                            reason = '发送结果不明，已跳过且未重发；请核对手机' + ('；' + reason if blocked else '')
                        self._update_item(identifier, index, status=status, phase=status, error=reason)
                    if blocked and device in self._pending_devices(self._get(identifier)):
                        self.pause_device(identifier, device)
                    continue
                sent_at = unit.get('sent_at') or _iso_now()
                anchor = _epoch(unit.get('send_requested_at')) or _epoch(sent_at)
                if schedule:
                    # Keep the persisted clock inside the daily window: a send
                    # whose interval would land after the window end waits for
                    # the next window instead of firing at night.
                    _, window_end, tomorrow_start = self._window_epochs(schedule, anchor)
                    next_at = anchor + delay
                    if next_at > window_end:
                        row = next(row for row in self._get(identifier)["devices"] if row["udid"] == device)
                        next_at = tomorrow_start + (row.get("window_offset") or 0)
                    self._update_item(identifier, index, status='sent_verified', last_send_at=sent_at,
                        send_requested=False, phase='finished', error=None, next_compose_at=next_at)
                    with self.lock:
                        job = self.jobs[identifier]
                        row = next(row for row in job["devices"] if row["udid"] == device)
                        row.setdefault("recent_sends", []).append(anchor)
                        row["recent_sends"] = [at for at in row["recent_sends"] if at > anchor - 3600]
                        self._save(job)
                else:
                    self._update_item(identifier, index, status='sent_verified', last_send_at=sent_at,
                        send_requested=False, phase='finished', error=None, next_compose_at=anchor + delay)
            finally:
                try:
                    self.device_activity(device, False)
                finally:
                    try:
                        with self.lock:
                            self.in_flight.discard(device)
                            self._publish_input_blocks()
                    finally:
                        self.slots.release()

    def _run_job(self, identifier):
        job = self._get(identifier)
        devices = list(dict.fromkeys(item["device"] for item in job["items"]))
        errors = []
        self.slots = threading.BoundedSemaphore(min(job['concurrency'], self.max_workers, MAX_IN_FLIGHT))
        # Waiting out a device's interval must not reserve an in-flight slot.
        with ThreadPoolExecutor(max_workers=len(devices),
                                thread_name_prefix="sms-device") as pool:
            futures = [pool.submit(self._run_device, identifier, device) for device in devices]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as exc:
                    errors.append(str(exc)[:500])
                    self.halt.set()
        with self.lock:
            job = self.jobs[identifier]
            if job.get("paused"):
                job["status"] = "paused"
                job["error"] = "已暂停：剩余号码未发送，可点“全部开始”恢复"
                self._save(job)
                return
            states = {item.get("status") for item in job["items"]}
            if "uncertain" in states:
                job["status"] = "uncertain"
                job["error"] = "存在发送结果不明的号码；核对手机后再处理，系统不会自动重发"
            elif job.get('navigation_failed'):
                job['status'] = 'failed'
            elif all(item.get("status") in ("sent_verified", "skipped", "failed")
                     for item in job["items"]) and ("failed" in states or "skipped" in states):
                job["status"] = "completed_with_errors"
                failure = next((item.get("error") for item in job["items"]
                                if item.get("status") == "failed"), None)
                skipped = sum(item.get("status") == "skipped" for item in job["items"])
                failed = sum(item.get("status") == "failed" for item in job["items"])
                parts = []
                if skipped:
                    parts.append(f"已跳过 {skipped} 个发送结果不明的号码（未重发）")
                if failed:
                    parts.append(f"{failed} 个号码发送失败，可用“重发失败号码”重试" + (f"：{failure}" if failure else ""))
                job["error"] = "；".join(parts)
            elif job.get("cancel_requested"):
                for item in job["items"]:
                    if item.get("status") == "queued":
                        item["status"] = "cancelled"
                job["status"] = "cancelled"
            elif job.get("cancelled_devices") and "cancelled" in states:
                job["status"] = "cancelled"
                job["error"] = "已取消所选设备的剩余号码；其余号码已按结果记录"
            elif job.get("status") == "waiting_for_device":
                pass
            elif self.stopping.is_set() and any(item.get("status") == "queued" for item in job["items"]):
                job["status"] = "queued"
                job["error"] = None
            elif all(item.get("status") == "sent_verified" for item in job["items"]):
                job["status"] = "completed"
                job["error"] = None
            else:
                job["status"] = "failed"
                job["error"] = errors[0] if errors else "任务未完整执行"
            self._save(job)
