"""Cancellable foreground reads, independent of background notification scans."""
from dataclasses import dataclass, field
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from message_archive import conversations
from message_ledger import (append_verified_window, history_backfill_offset, key,
                            prepend_anchored_window, window_overlaps)
from pairing_patch import PhoneTrustRequired
from wall_timing import WallTiming, wall_attempt_id


class ReadingCancelled(Exception):
    pass


def run_native(root, device, action, base, options, cancelled):
    directory = Path(root)/'workspace'/'foreground'
    directory.mkdir(parents=True, exist_ok=True)
    record = directory/(uuid.uuid4().hex + '.json')
    cancel_record = record.with_suffix('.cancel')
    process = None
    try:
        if cancelled():
            raise ReadingCancelled()
        record.write_text(json.dumps({**options, 'cancel_path': str(cancel_record)}, ensure_ascii=False), encoding='utf-8')
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('native_workspace.py')),
            '--device', device, '--action', action, '--base', base, '--record', str(record)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding='utf-8', creationflags=0x08000000 if sys.platform == 'win32' else 0)
        deadline = time.monotonic() + 70
        while True:
            if cancelled():
                raise ReadingCancelled()
            if time.monotonic() >= deadline:
                raise TimeoutError('自动读取超时，已有历史已保留')
            try:
                output, _ = process.communicate(timeout=.05)
                break
            except subprocess.TimeoutExpired:
                continue
        if cancelled():
            raise ReadingCancelled()
        result = json.loads(output.strip().splitlines()[-1])
        if process.returncode or result.get('error'):
            raise ValueError(result.get('error') or '手机读取未完成')
        return result
    finally:
        if process is not None and process.poll() is None:
            cancel_record.touch()
            try:
                process.communicate(timeout=.3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
        record.unlink(missing_ok=True)
        cancel_record.unlink(missing_ok=True)


@dataclass
class ReadingState:
    generation: int
    device: str
    cancelled: threading.Event = field(default_factory=threading.Event)
    probe_consumed: bool = False
    number: str | None = None
    contact: str | None = None
    needs_read: bool = True
    fingerprint: str | None = None
    recover_first: bool = False
    retry_at: float = 0
    verified_at: float = 0
    expand: bool = False
    attempts: int = 0
    fill_retries: int = 0
    first_tail_done: bool = False
    unconfirmed_fingerprint: str | None = None
    unconfirmed_window: list = field(default_factory=list)


class ForegroundReader:
    def __init__(self, service, eligible, native=None, clock=time.monotonic):
        self.service, self.eligible, self.clock = service, eligible, clock
        self._native_injected = native is not None
        self.native = native or (lambda device, action, base, options, cancelled:
                                run_native(service.root, device, action, base, options, cancelled))
        self.timing = WallTiming(self.service.root)
        self.lock = threading.RLock()
        self.states, self.cancelled_generations = {}, {}
        self._session_lock = threading.RLock()
        self._session = None
        self._session_device = None
        self._session_client = None
        self._session_generation = -1
        self._empty_probe = None

    def _ensure_session(self, client, device, generation, cancelled):
        if self._native_injected:
            return None
        from foreground_ax_session import ForegroundAXSession
        with self._session_lock:
            if cancelled():
                raise ReadingCancelled()
            if self._session is not None and self._session_device == device and self._session_client == client:
                if self._session.thread.is_alive() and not self._session.error:
                    self._session_generation = generation
                    return self._session
                self._close_session_locked()
            self._close_session_locked()
            if cancelled():
                raise ReadingCancelled()
            self._session = ForegroundAXSession(self.service.root, device)
            self._session_device, self._session_client = device, client
            self._session_generation = generation
            if cancelled():
                self._close_session_locked()
                raise ReadingCancelled()
            return self._session

    def _close_session_locked(self, client=None, device=None):
        if self._session is None:
            return
        if client is not None and self._session_client != client:
            return
        if device is not None and self._session_device != device:
            return
        session, self._session = self._session, None
        self._session_device = self._session_client = None
        session.close()

    def release(self, body):
        client, generation = self.identity(body)
        self.cancel(body)
        device = body.get('device')
        with self._session_lock:
            if self._session_generation <= generation:
                self._close_session_locked(client=client, device=device if isinstance(device, str) else None)
        return {'phase': 'released'}

    def close(self):
        with self._session_lock:
            self._close_session_locked()

    def prepare(self, body, device, *, rebuild=False):
        client, generation = self.identity(body)
        try:
            state = self._state(body, device)
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        cancelled = lambda: state.cancelled.is_set() or not self.eligible(device)
        if cancelled():
            return {'phase': 'cancelled'}
        acquired_phone = (self.service.phone_lock.acquire(timeout=2) if rebuild
                          else self.service.phone_lock.acquire(blocking=False))
        if not acquired_phone:
            return {'phase': 'busy'}
        operation_lock = self.service.device_lock(device)
        acquired = operation_lock.acquire(blocking=False)
        try:
            if not acquired or not self.eligible(device):
                return {'phase': 'busy'}
            if rebuild:
                with self._session_lock:
                    if cancelled():
                        raise ReadingCancelled()
                    self._close_session_locked(device=device)
                self._empty_probe = None
            self._ensure_session(client, device, generation, cancelled)
            return {'phase': 'prepared'}
        except PhoneTrustRequired as error:
            return {'phase': 'cancelled'} if cancelled() else {'phase': 'trust_required', 'message': str(error)}
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        except Exception as error:
            if cancelled():
                return {'phase': 'cancelled'}
            return {'phase': 'error', 'message': str(error)}
        finally:
            if acquired:
                operation_lock.release()
            self.service.phone_lock.release()

    @staticmethod
    def identity(body):
        client, generation = body.get('client'), body.get('generation')
        if (not isinstance(client, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', client)
                or type(generation) is not int or not 0 <= generation <= 2**53):
            raise ValueError('自动读取任务标记无效')
        return client, generation

    def cancel(self, body):
        client, generation = self.identity(body)
        with self.lock:
            self.cancelled_generations[client] = max(generation, self.cancelled_generations.get(client, -1))
            state = self.states.get(client)
            if state and state.generation <= generation:
                state.cancelled.set()
            self._trim()
        return {'phase': 'cancelled'}

    def _trim(self):
        while len(self.states) > 32:
            self.states.pop(next(iter(self.states))).cancelled.set()
        while len(self.cancelled_generations) > 64:
            self.cancelled_generations.pop(next(iter(self.cancelled_generations)))

    def _state(self, body, device):
        client, generation = self.identity(body)
        with self.lock:
            previous = self.states.get(client)
            if (generation <= self.cancelled_generations.get(client, -1)
                    or previous and previous.generation > generation):
                raise ReadingCancelled()
            if previous and previous.generation == generation and previous.device != device:
                raise ValueError('自动读取设备标记不一致')
            if previous is None or previous.generation != generation:
                if previous:
                    previous.cancelled.set()
                previous = self.states[client] = ReadingState(generation, device)
            self._trim()
            return previous

    def _records(self, device, number, preferred=None):
        from native_conversation import phone_key
        records = [record for record in conversations(device, self.service.root/'diagnostics')
                   if isinstance(record.get('phone_number') or record.get('contact'), str)
                   and phone_key(record.get('phone_number') or record.get('contact') or '') == number]
        if preferred is None:
            ledger = self.service.ledger.load(device, number) or {}
            preferred = ledger.get('conversation_id')
        if preferred:
            return [record for record in records if record['id'] == preferred][:1]
        return records[:1]

    def _prior(self, device, number):
        prior = self.service.ledger.load(device, number)
        if prior is not None:
            return prior
        cached = self._records(device, number)
        return {'messages': cached[0]['messages'], 'conversation_id': cached[0]['id']} if cached else None

    def progress(self, body, device):
        self.identity(body)
        from reading_progress import load_progress
        value = load_progress(device, self.service.root) if self.eligible(device) else None
        return {'phase': 'reading_progress', 'progress': value}

    def probe(self, body, device, base):
        """Run one of up to three client-scheduled probes for a completed tap."""
        attempt_id = wall_attempt_id(body.get('attempt_id'))
        trace = {'attempt_id': attempt_id} if attempt_id else {}
        attempt = body.get('probe_attempt', 1)
        if type(attempt) is not int or not 1 <= attempt <= 3:
            raise ValueError('号码识别次数无效')
        options = {'recover_first': attempt > 1}
        try:
            state = self._state(body, device)
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        with self.lock:
            if state.probe_consumed:
                return {'phase': 'awaiting_tap'}
            state.probe_consumed = True
        cancelled = lambda: state.cancelled.is_set() or not self.eligible(device)
        if cancelled():
            return {'phase': 'cancelled'}
        if not self.service.phone_lock.acquire(blocking=False):
            return {'phase': 'busy'}
        operation_lock = self.service.device_lock(device)
        acquired = operation_lock.acquire(blocking=False)
        try:
            if not acquired:
                return {'phase': 'busy'}
            if cancelled():
                raise ReadingCancelled()
            client, generation = self.identity(body)
            previous_empty = self._empty_probe
            self._empty_probe = None
            reconnecting = (attempt == 3 and body.get('reconnect_after_countdown') is True
                            and attempt_id is not None
                            and previous_empty == (client, device, attempt_id, 2)
                            and not self._native_injected)
            if reconnecting:
                with self._session_lock:
                    if cancelled():
                        raise ReadingCancelled()
                    self._close_session_locked(client=client, device=device)
                self.timing.record(event='identify', device=device, phase='ax_reconnect', **trace)
            identify_started = self.clock()
            if self._native_injected:
                result = self.native(device, 'auto_probe', base, options, cancelled)
            else:
                result = self._ensure_session(client, device, generation, cancelled).call(
                    'auto_probe', options, cancelled)
            identify_elapsed = self.clock() - identify_started
            if cancelled():
                raise ReadingCancelled()
            if not result.get('found'):
                elements_checked = result.get('elements_checked', 0)
                no_elements = result.get('reason') == 'timeout' and elements_checked == 0
                reconnect_pending = (no_elements and attempt == 2 and attempt_id is not None
                                     and previous_empty == (client, device, attempt_id, 1)
                                     and not self._native_injected)
                if (no_elements and attempt == 1 and attempt_id is not None) or reconnect_pending:
                    self._empty_probe = (client, device, attempt_id, attempt)
                if attempt_id:
                    self.timing.record(event='identify', device=device, phase='not_found',
                                       reason=result.get('reason'), elements_checked=elements_checked,
                                       probe_attempt=attempt, seconds=round(identify_elapsed, 3),
                                       ax_reconnect_pending=reconnect_pending, **trace)
                response = {'phase': 'not_found', 'elements_checked': elements_checked}
                if reconnect_pending:
                    response['reconnect_pending'] = True
                if no_elements and reconnecting:
                    response['message'] = '短信读取暂未恢复，请再次点击短信会话重试。'
                return response
            state.number = result['phone_number']
            state.contact = result.get('contact') or state.number
            state.needs_read = True
            state.expand, state.attempts, state.unconfirmed_fingerprint = False, 0, None
            state.first_tail_done = False
            state.fill_retries = 0
            prior = self.service.ledger.load(device, state.number) or {}
            can_retry_anchor = (not prior.get('baseline_complete') and prepend_anchored_window(
                prior.get('messages', []), prior.get('last_window') or []) is not None)
            if (prior.get('overlap_confirmed') is False and prior.get('pending_windows')
                    and prior.get('last_window') and not can_retry_anchor):
                state.unconfirmed_window = [dict(m) for m in prior['last_window']]
                state.attempts = 2
                # A previously read window surrounding a short incomplete ledger
                # merits a fresh full capture before falling back to tail watching.
                state.needs_read = (not prior.get('baseline_complete') and
                                    history_backfill_offset(prior.get('messages', []), prior['last_window']) is not None)
            self.timing.record(event='identify', device=device, number=state.number,
                               phase='identified', elements_checked=result.get('elements_checked', 0),
                               probe_attempt=attempt, seconds=round(identify_elapsed, 3), **trace)
            return {'phase': 'identified', 'phone_number': state.number,
                    'conversations': self._records(device, state.number), 'next_seconds': .3,
                    'timings': {'identify_seconds': round(identify_elapsed, 3)}}
        except PhoneTrustRequired as error:
            return {'phase': 'cancelled'} if cancelled() else {'phase': 'trust_required', 'message': str(error)}
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        except Exception as error:
            if cancelled():
                return {'phase': 'cancelled'}
            return {'phase': 'error', 'message': str(error)}
        finally:
            if acquired:
                operation_lock.release()
            self.service.phone_lock.release()

    def verify_sent(self, body, device, base):
        """Read-only confirmation of a new outgoing occurrence after user input."""
        from native_conversation import phone_key
        number = phone_key(body.get('phone_number') or '')
        expected = body.get('expected_text')
        if not number or (expected is not None and not isinstance(expected, str)):
            raise ValueError('发送核验参数无效')
        try:
            state = self._state(body, device)
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        cancelled = lambda: state.cancelled.is_set() or not self.eligible(device)
        if cancelled():
            return {'phase': 'cancelled'}
        if not self.service.phone_lock.acquire(blocking=False):
            return {'phase': 'send_pending'}
        lock = self.service.device_lock(device)
        acquired = lock.acquire(blocking=False)
        try:
            if not acquired:
                return {'phase': 'send_pending'}
            prior = self._prior(device, number)
            history = (prior or {}).get('messages', [])
            options = {'phone_number': number, 'history': history[-80:], 'expected_text': expected}
            client, generation = self.identity(body)
            read_started = self.clock()
            if self._native_injected:
                result = self.native(device, 'auto_sent_tail', base, options, cancelled)
            else:
                result = self._ensure_session(client, device, generation, cancelled).call(
                    'auto_sent_tail', options, cancelled)
            read_elapsed = self.clock() - read_started
            if cancelled():
                raise ReadingCancelled()
            if result.get('changed') or result.get('phone_number') != number:
                # The phone screen now shows a different conversation. Report
                # the actual number so the page can detach the pending bubble
                # from the stale conversation instead of leaving it there.
                return {'phase': 'send_changed', 'phone_number': result.get('phone_number'),
                        'expected_number': number}
            window = result.get('messages') or []
            merged, aligned = append_verified_window(history, window)
            added = merged[len(history):] if aligned and history else []
            outgoing = [m for m in added if m.get('side') == 'outgoing' and
                        (expected is None or m.get('text') == expected)]
            if (not outgoing or not result.get('composer_empty') or not result.get('bottom_confirmed') or result.get('input_active')
                    or result.get('unclassified') or not result.get('bounded_complete')):
                return {'phase': 'send_pending'}
            with self.lock:
                if cancelled():
                    raise ReadingCancelled()
                saved = self.service._save_visible_capture(device, number,
                    {'phone_number': number, 'contact': result.get('contact') or number},
                    result, prior)
                state.number = number
                state.contact = result.get('contact') or number
                state.needs_read = False
                state.fingerprint = result.get('fingerprint')
                state.verified_at = self.clock()
            if cancelled():
                raise ReadingCancelled()
            save_timings = (saved.get('timings') or {}) if isinstance(saved, dict) else {}
            self.timing.record(event='send_save', device=device, number=number,
                               read_seconds=round(read_elapsed, 3), save=save_timings)
            return {'phase': 'send_saved', 'phone_number': number, 'after_send': True,
                    'conversations': self._records(device, number, saved['conversation_id']),
                    'timings': {'read_seconds': round(read_elapsed, 3), 'save': save_timings}}
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        except PhoneTrustRequired as error:
            return {'phase': 'trust_required', 'message': str(error)}
        finally:
            if acquired:
                lock.release()
            self.service.phone_lock.release()

    def tick(self, body, device, base):
        attempt_id = wall_attempt_id(body.get('attempt_id'))
        trace = {'attempt_id': attempt_id} if attempt_id else {}
        try:
            state = self._state(body, device)
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        cancelled = lambda: state.cancelled.is_set() or not self.eligible(device)
        if cancelled():
            return {'phase': 'cancelled'}
        if state.number is None:
            return {'phase': 'awaiting_tap'}
        if not self.service.phone_lock.acquire(blocking=False):
            return {'phase': 'busy', 'next_seconds': 1}
        operation_lock = self.service.device_lock(device)
        acquired = operation_lock.acquire(blocking=False)
        try:
            if not acquired:
                return {'phase': 'busy', 'next_seconds': 1}
            if cancelled():
                raise ReadingCancelled()
            prior = self._prior(device, state.number)
            history = (prior or {}).get('messages', [])
            reading = state.needs_read and self.clock() >= state.retry_at
            pending_windows = bool((prior or {}).get('pending_windows'))
            anchored_pending = (pending_windows and not prior.get('baseline_complete')
                                and prepend_anchored_window(history, prior.get('last_window') or []) is not None)
            # 老会话首轮短尾读：重新核准号码 + 底部窗口 + 底部核验，只有与
            # 历史唯一衔接才保存首批；歧义/短窗不够则转完整读取（2026-12-03
            # 协作分工）。职责与 quick（新会话）和普通 tail 轮询分离。
            # “首轮”只指 probe 之后第一次读取：任何一轮 reading=True 都
            # 消耗该标记，后续补读/重试一律走完整读取或 tail。
            first_tail = (reading and not state.first_tail_done and history
                          and (anchored_pending or (not pending_windows and prior.get('overlap_confirmed') is True))
                          and not state.expand and state.attempts == 0 and state.fill_retries == 0)
            if reading:
                state.first_tail_done = True
            action = 'auto_first_tail' if first_tail else ('auto_read' if reading else 'auto_tail')
            options = {'phone_number': state.number, 'contact': state.contact or state.number,
                       'history': history[-80:], 'allow_overlap_stop': not state.expand and not pending_windows}
            # A brand-new conversation has nothing to reconcile: wall the two
            # visible bubbles with the quick bottom pass first, then schedule
            # the complete capture for the next tick.
            if reading and not history and not pending_windows:
                options['quick'] = True
            if not reading and state.attempts >= 2 and state.unconfirmed_window:
                options['tail_limit'] = 1
            client, generation = self.identity(body)
            read_started = self.clock()
            if self._native_injected:
                result = self.native(device, action, base, options, cancelled)
            else:
                result = self._ensure_session(client, device, generation, cancelled).call(action, options, cancelled)
            read_elapsed = self.clock() - read_started
            if cancelled():
                raise ReadingCancelled()
            if result.get('input_active'):
                return {'phase': 'input_paused', 'phone_number': state.number, 'next_seconds': 2}
            if result.get('changed') or result.get('phone_number') != state.number:
                state.number, state.fingerprint, state.needs_read = None, None, True
                state.retry_at = 0
                state.first_tail_done = False
                return {'phase': 'seeking', 'clear_conversation': True, 'next_seconds': .5}
            if first_tail:
                state.first_tail_done = True
                messages = result.get('messages') or []
                merged, aligned = append_verified_window(history, messages) if messages else ([], False)
                anchored_prefix = (not aligned and not prior.get('baseline_complete')
                                   and prepend_anchored_window(history, messages) is not None)
                eligible = ((aligned or anchored_prefix) and result.get('bottom_confirmed') and result.get('context_fingerprint')
                            and not result.get('unclassified') and result.get('bounded_complete'))
                if not eligible:
                    # 歧义或短窗不够：不改墙上数据，立即转完整读取。
                    state.needs_read = True
                    state.retry_at = 0
                    self.timing.record(event='wall', device=device, action=action, phase='fallback',
                                       first_tail=True, read_seconds=round(read_elapsed, 3), **trace)
                    return {'phase': 'waiting', 'phone_number': state.number,
                            'message': '短尾窗口未唯一衔接，转为完整读取', 'next_seconds': .5}
                with self.lock:
                    if cancelled():
                        raise ReadingCancelled()
                    saved = self.service._save_visible_capture(device, state.number,
                        {'contact': state.number, 'phone_number': state.number}, dict(result), prior,
                        allow_anchored_prefix=anchored_prefix)
                    persisted = self.service.ledger.load(device, state.number) or {}
                    confirmed = persisted.get('overlap_confirmed') is True
                    state.attempts = 0
                    state.unconfirmed_window = []
                    state.fill_retries = 0
                    state.expand = False
                    added = len((persisted or {}).get('messages', [])) - len(history)
                    if added > 0:
                        # 首批已上墙，完整历史后台补齐（与 quick 同节奏）。
                        state.needs_read = True
                        state.retry_at = self.clock() + 5
                        state.fingerprint = None
                    else:
                        state.needs_read = False
                        state.fingerprint = result.get('fingerprint')
                        state.retry_at = self.clock() + 2
                    state.verified_at = self.clock()
                if cancelled():
                    raise ReadingCancelled()
                save_timings = (saved.get('timings') or {}) if isinstance(saved, dict) else {}
                self.timing.record(event='wall', device=device, number=state.number, action=action,
                                   phase='saved' if confirmed else 'unconfirmed', first_tail=True,
                                   read_seconds=round(read_elapsed, 3), save=save_timings, **trace)
                response = {'phase': 'saved' if confirmed else 'unconfirmed', 'phone_number': state.number,
                            'scope': saved['scope'], 'next_seconds': 2,
                            'conversations': self._records(device, state.number),
                            'timings': {'read_seconds': round(read_elapsed, 3), 'save': save_timings}}
                return response
            messages = result.get('messages') or []
            if not messages:
                if attempt_id:
                    self.timing.record(event='wall', device=device, action=action, phase='waiting',
                                       read_seconds=round(read_elapsed, 3), **trace)
                return {'phase': 'waiting', 'phone_number': state.number,
                        'message': '当前未读到气泡，等待会话更新', 'next_seconds': 2}
            if not reading:
                merged, aligned = append_verified_window(history, messages)
                date_refresh = (aligned and len(merged) == len(history) and merged != history
                                and result.get('bounded_complete') and not result.get('unclassified')
                                and bool(result.get('context_fingerprint')))
                if not date_refresh and state.attempts >= 2:
                    # Compare against the unresolved full window before the old
                    # short history can mistakenly reset the retry counter.
                    observed = state.unconfirmed_window or (prior or {}).get('last_window') or history
                    expanded, matched = append_verified_window(observed, messages)
                    latest_changed = (len(messages) == 1 and observed and result.get('bounded_complete')
                                      and not result.get('unclassified') and messages[0].get('time')
                                      and observed[-1].get('time') and tuple(messages[0].get(k) for k in
                                      ('side', 'text', 'time', 'kind')) != tuple(observed[-1].get(k) for k in
                                      ('side', 'text', 'time', 'kind')))
                    if not latest_changed and (not matched or len(expanded) <= len(observed)):
                        state.needs_read = False
                        return {'phase': 'unconfirmed', 'phone_number': state.number,
                                'conversations': self._records(device, state.number), 'next_seconds': 5}
                if (aligned and merged == history and result.get('bounded_complete')
                        and not result.get('unclassified')):
                    if state.unconfirmed_window:
                        # A healthy three-row tail does not resolve an earlier
                        # longer window or grant another unlimited retry budget.
                        return {'phase': 'unconfirmed', 'phone_number': state.number,
                                'conversations': self._records(device, state.number), 'next_seconds': 5}
                    # Only establish a checkpoint against already persisted history.
                    state.fingerprint = result['fingerprint']
                    state.needs_read = False
                    state.attempts = 0
                    repeated = len(set(map(key, messages))) != len(messages)
                    if repeated and self.clock() - state.verified_at >= 15:
                        state.needs_read = True
                    return {'phase': 'waiting', 'phone_number': state.number, 'next_seconds': 2}
                if state.attempts >= 2:
                    state.attempts = 0
                if (result.get('fingerprint') != state.fingerprint or self.clock() - state.verified_at >= 15
                        or result.get('unclassified') or not result.get('bounded_complete')):
                    state.needs_read = True
                if not date_refresh:
                    return {'phase': 'changed' if state.needs_read else 'waiting',
                            'phone_number': state.number, 'next_seconds': 2}
            with self.lock:
                if cancelled():
                    raise ReadingCancelled()
                current = dict(result)
                quick_bottom = (result.get('quick') and result.get('bottom_confirmed') and not history
                                and not (prior or {}).get('pending_windows'))
                reason = None if result.get('bounded_complete') or quick_bottom else '本轮达到读取上限，衔接尚未确认'
                saved = self.service._save_visible_capture(device, state.number,
                    {'contact': state.number, 'phone_number': state.number}, current, prior, reason)
                # Storage and archive must both succeed before waiting for changes.
                persisted = self.service.ledger.load(device, state.number) or {}
                confirmed = persisted.get('overlap_confirmed') is True
                state.expand = not confirmed
                state.attempts = 0 if confirmed else state.attempts + 1
                state.unconfirmed_fingerprint = None if confirmed else result.get('fingerprint')
                state.unconfirmed_window = [] if confirmed else [dict(m) for m in messages]
                if confirmed:
                    # A confirmed overlap is a checkpoint; stop refilling.
                    state.fill_retries = 0
                    state.needs_read = False
                elif (state.fill_retries > 0 or result.get('quick') or not history
                      or (not (persisted or {}).get('overlap_confirmed')
                          and not window_overlaps(history, messages))):
                    # Fill-up phase: the quick pass walled only the visible
                    # bubbles, or the ledger lost contact with the phone
                    # (no overlapping keys at all). Retry the complete read a
                    # few times with a growing backoff; repeated/overlapping
                    # windows are rejected by the ledger, so stop after three
                    # attempts instead of spinning. (User 2026-12-02/03.)
                    state.fill_retries += 1
                    state.needs_read = state.fill_retries < 3
                else:
                    # Existing unresolved-window behaviour: one expanded retry
                    # and then fall back to tail waiting.
                    state.needs_read = True
                    if state.attempts >= 2:
                        state.needs_read = False
                state.retry_at = self.clock() + (0 if confirmed else min(45, 5 + 5 * max(state.fill_retries, state.attempts)))
                state.verified_at = self.clock()
                state.fingerprint = None
                if result.get('quick'):
                    # The quick pass already walled the visible bubbles; follow
                    # up with the complete two-pass capture shortly after so
                    # the saved history catches up without blocking the wall.
                    state.needs_read = True
                    state.retry_at = self.clock() + 5
            if cancelled():
                raise ReadingCancelled()
            save_timings = (saved.get('timings') or {}) if isinstance(saved, dict) else {}
            self.timing.record(event='wall', device=device, number=state.number, action=action,
                               phase='saved' if confirmed else 'unconfirmed',
                               quick=bool(result.get('quick')),
                               read_seconds=round(read_elapsed, 3), save=save_timings, **trace)
            response = {'phase': 'saved' if confirmed else 'unconfirmed', 'phone_number': state.number,
                        'scope': saved['scope'], 'next_seconds': 2,
                        'timings': {'read_seconds': round(read_elapsed, 3), 'save': save_timings}}
            if confirmed or not history:
                response['conversations'] = self._records(device, state.number)
            elif (prior or {}).get('conversation_id'):
                records = self._records(device, state.number)
                if records:
                    response['conversations'] = records
            if saved.get('visible_window'):
                response['visible_window'] = saved['visible_window']
            return response
        except PhoneTrustRequired as error:
            return {'phase': 'cancelled'} if cancelled() else {'phase': 'trust_required', 'message': str(error)}
        except ReadingCancelled:
            return {'phase': 'cancelled'}
        except Exception as error:
            if cancelled():
                return {'phase': 'cancelled'}
            return {'phase': 'error', 'message': str(error), 'next_seconds': 3}
        finally:
            if acquired:
                operation_lock.release()
            self.service.phone_lock.release()
