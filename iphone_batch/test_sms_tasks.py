import json
from pathlib import Path
import statistics
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from sms_tasks import SmsTaskRunner, SmsTaskWait, _iso_now


class SmsTaskRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.devices = {"phone-a": {}, "phone-b": {}}
        self.stopping = threading.Event()
        self.deliveries = []
        self.runner = SmsTaskRunner(
            self.temp.name, lambda: self.devices,
            self.deliver, self.stopping, max_workers=2,
        )

    def deliver(self, device, job, item, path):
        self.deliveries.append((device, item["number"], item["text"]))
        SmsTaskRunner.write_unit_status(path, json.loads(path.read_text(encoding="utf-8")),
                                        "sent_verified", sent_at="2026-11-22T12:00:00+00:00")
        return "sent_verified"

    def body(self, **overrides):
        value = {
            "name": "Test campaign",
            "numbers": ["+15550000001", "+15550000002", "+15550000003"],
            "texts": ["First", "Second"],
            "devices": {"phone-a": {"min": 1, "max": 2}, "phone-b": {"min": 1, "max": 2}},
            "concurrency": 2,
            "startMode": "immediate",
        }
        value.update(overrides)
        return value

    def test_immediate_task_assigns_each_number_once_and_verifies_completion(self):
        task = self.runner.create(self.body())
        self.assertEqual(task["status"], "queued")
        self.runner._run_job(task["id"])
        result = self.runner.snapshot(task["id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["counts"], {"sent_verified": 3})
        self.assertEqual(sorted(number for _, number, _ in self.deliveries), sorted(self.body()["numbers"]))
        self.assertEqual(len({number for _, number, _ in self.deliveries}), 3)
        self.assertEqual([row[2] for row in sorted(self.deliveries, key=lambda row: row[1])],
                         ["First", "Second", "First"])

    def test_recovered_failure_continues_with_next_number_on_same_phone(self):
        def deliver(device, job, item, path):
            if item['index'] == 0:
                record = json.loads(path.read_text(encoding='utf-8'))
                record['list_recovery'] = {'outcome': 'verified'}
                SmsTaskRunner.write_unit_status(path, record, 'ready')
                raise ValueError('收件号码未确认')
            return self.deliver(device, job, item, path)

        self.runner.deliver = deliver
        task = self.runner.create(self.body(concurrency=1, devices={'phone-a': {'min': 1, 'max': 1}}))
        self.runner._run_job(task['id'])
        result = self.runner.snapshot(task['id'])
        self.assertEqual(result['status'], 'completed_with_errors')
        self.assertEqual(result['counts'], {'failed': 1, 'sent_verified': 2})
        self.assertEqual([number for _, number, _ in self.deliveries], self.body()['numbers'][1:])

    def test_failed_recovery_pauses_only_its_phone_until_resumed(self):
        paused = threading.Event()
        other_sent = threading.Event()

        def deliver(device, job, item, path):
            if item['index'] == 0:
                record = json.loads(path.read_text(encoding='utf-8'))
                record['list_recovery'] = {'outcome': 'failed'}
                SmsTaskRunner.write_unit_status(path, record, 'ready')
                raise ValueError('收件号码未确认')
            result = self.deliver(device, job, item, path)
            if device == 'phone-b':
                other_sent.set()
            return result

        def pause_after_recovery(identifier, device):
            result = pause_device(identifier, device)
            paused.set()
            return result

        self.runner.deliver = deliver
        pause_device = self.runner.pause_device
        task = self.runner.create(self.body())
        identifier = task['id']
        worker = threading.Thread(target=self.runner._run_job, args=(identifier,), daemon=True)
        with patch.object(self.runner, 'pause_device', side_effect=pause_after_recovery):
            worker.start()
            try:
                self.assertTrue(paused.wait(3))
                self.assertTrue(other_sent.wait(3))
                self.assertEqual(self.runner.snapshot(identifier)['paused_devices'], ['phone-a'])
                self.assertFalse(any(device == 'phone-a' for device, _, _ in self.deliveries))
                self.runner.resume_device(identifier, 'phone-a')
                worker.join(3)
                self.assertFalse(worker.is_alive())
                self.assertEqual(self.runner.snapshot(identifier)['counts'], {'failed': 1, 'sent_verified': 2})
            finally:
                self.stopping.set()
                worker.join(3)

    def test_takeover_waits_for_in_flight_and_failed_resume_preserves_pause(self):
        began = threading.Event()
        finish = threading.Event()
        handover_ready = threading.Event()

        def deliver(*args):
            began.set()
            if not finish.wait(5):
                raise RuntimeError('Test delivery did not complete')
            return self.deliver(*args)

        def publish(blocked):
            if not blocked:
                handover_ready.set()

        self.runner = SmsTaskRunner(self.temp.name, lambda: self.devices, deliver,
                                    self.stopping, publish_input_blocks=publish)
        task = self.runner.create(self.body(concurrency=1, devices={'phone-a': {'min': 1, 'max': 1}}))
        identifier = task['id']
        thread = threading.Thread(target=self.runner.run, daemon=True)
        thread.start()
        try:
            self.assertTrue(began.wait(4))
            handover_ready.clear()
            self.runner.pause_device(identifier, 'phone-a')
            state = self.runner.active_device_status()['phone-a']
            self.assertTrue(state['paused'])
            self.assertTrue(state['busy'])
            self.assertIn('phone-a', self.runner.input_blocks)
            with self.assertRaises(ValueError):
                self.runner.resume_device(identifier, 'phone-a')
            finish.set()
            self.assertTrue(handover_ready.wait(4))
            self.assertFalse(self.runner.active_device_status()['phone-a']['busy'])

            def draft_is_open():
                self.assertIn('phone-a', self.runner.input_blocks)
                raise ValueError('Draft is open')

            with self.assertRaisesRegex(ValueError, 'Draft is open'):
                self.runner.resume_device(identifier, 'phone-a', draft_is_open)
            self.assertTrue(self.runner.active_device_status()['phone-a']['paused'])
            self.assertNotIn('phone-a', self.runner.input_blocks)
            self.assertEqual(len(self.deliveries), 1)
            self.runner.resume_device(identifier, 'phone-a', lambda: None)
            self.assertFalse(self.runner.active_device_status()['phone-a']['paused'])
            self.assertIn('phone-a', self.runner.input_blocks)
        finally:
            finish.set()
            self.stopping.set()
            thread.join(5)

    def test_scheduled_task_is_persisted_without_sending_early(self):
        from datetime import datetime, timedelta, timezone
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        task = self.runner.create(self.body(startMode="scheduled", startAt=future))
        self.assertEqual(task["status"], "scheduled")
        self.assertEqual(task["start_at"], future)
        self.assertEqual(self.deliveries, [])
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver,
                                 self.stopping, max_workers=2)
        self.assertEqual(restored.snapshot(task["id"])["status"], "scheduled")

    def test_explicit_resume_reconciles_receipt_and_sends_only_remaining_numbers(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task['id']]
        first = job['items'][0]
        path = self.runner._write_unit(task['id'], first)
        unit = json.loads(path.read_text(encoding='utf-8'))
        SmsTaskRunner.write_unit_status(path, unit, 'sent_verified', sent_at='2026-11-22T12:00:00+00:00')
        first['status'] = 'failed'
        job['status'] = 'failed'
        result = self.runner.resume_unsent(task['id'])
        self.assertEqual(result['counts'], {'sent_verified': 1, 'queued': 2})
        self.runner._run_job(task['id'])
        self.assertEqual(self.runner.snapshot(task['id'])['counts'], {'sent_verified': 3})
        self.assertEqual({r[1] for r in self.deliveries}, set(self.body()['numbers'][1:]))

    def test_explicit_resume_rejects_send_marker_even_when_unit_still_ready(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task['id']]
        job.update(status='failed')
        first = job['items'][0]
        first['status'] = 'failed'
        path = self.runner._write_unit(task['id'], first)
        unit = json.loads(path.read_text(encoding='utf-8'))
        unit['send_requested_at'] = '2026-11-22T12:00:00+00:00'
        path.write_text(json.dumps(unit), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '禁止自动重发'):
            self.runner.resume_unsent(task['id'])
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(first['status'], 'failed')

    def test_explicit_resume_rejects_receipt_for_different_recipient(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task['id']]
        job['status'] = 'failed'
        path = self.runner._write_unit(task['id'], job['items'][0])
        unit = json.loads(path.read_text(encoding='utf-8'))
        unit.update(number='+15559999999', status='sent_verified')
        path.write_text(json.dumps(unit), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '不匹配'):
            self.runner.resume_unsent(task['id'])

    def test_scheduled_task_runs_once_when_due(self):
        from datetime import datetime, timedelta, timezone
        import time
        future = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        task = self.runner.create(self.body(
            numbers=["+15550000001"], texts=["Scheduled"],
            devices={"phone-a": {"min": 1, "max": 1}}, concurrency=1,
            startMode="scheduled", startAt=future))
        worker = threading.Thread(target=self.runner.run, daemon=True)
        worker.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.runner.snapshot(task["id"])["status"] == "completed":
                break
            time.sleep(.05)
        self.stopping.set()
        worker.join(timeout=2)
        result = self.runner.snapshot(task["id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["counts"], {"sent_verified": 1})
        self.assertEqual(self.deliveries, [("phone-a", "+15550000001", "Scheduled")])

    def test_duplicate_number_and_unzoned_schedule_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "重复"):
            self.runner.create(self.body(numbers=["+15550000001", "+15550000001"]))
        with self.assertRaisesRegex(ValueError, "时区"):
            self.runner.create(self.body(startMode="scheduled", startAt="2027-01-01T10:00:00"))

    def test_pre_send_temporary_device_loss_keeps_unit_queued(self):
        def wait_for_device(*_args):
            raise SmsTaskWait("device unavailable")
        self.runner.deliver = wait_for_device
        task = self.runner.create(self.body(numbers=["+15550000001"]))
        self.runner._run_job(task["id"])
        result = self.runner.snapshot(task["id"])
        self.assertEqual(result["status"], "waiting_for_device")
        self.assertEqual(result["counts"], {"queued": 1})

    def test_send_requested_failure_is_skipped_and_never_retried_after_restart(self):
        def uncertain(*_args):
            raise RuntimeError("connection lost after tap")
        self.runner.deliver = uncertain
        task = self.runner.create(self.body(numbers=["+15550000001"]))
        item = self.runner.snapshot(task["id"])["items"][0]
        path = self.runner.unit_path(task["id"], item["index"])

        def mark_then_fail(device, job, item, unit_path):
            SmsTaskRunner.write_unit_status(unit_path, json.loads(unit_path.read_text(encoding="utf-8")),
                                            "send_requested")
            raise RuntimeError("connection lost after tap")
        self.runner.deliver = mark_then_fail
        self.runner._run_job(task["id"])
        self.assertEqual(self.runner.snapshot(task["id"])["status"], "completed_with_errors")
        self.assertEqual(self.runner.snapshot(task["id"])["counts"], {"skipped": 1})
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, uncertain,
                                 self.stopping, max_workers=2)
        self.assertEqual(restored.snapshot(task["id"])["status"], "completed_with_errors")
        self.assertEqual(restored.snapshot(task["id"])["counts"], {"skipped": 1})
        self.assertEqual(self.deliveries, [])

    def test_restart_reclassifies_running_send_requested_unit_as_uncertain(self):
        task = self.runner.create(self.body(numbers=["+15550000001"]))
        job = self.runner.jobs[task["id"]]
        job["status"] = "running"
        job["items"][0].update(status="sending")
        path = self.runner._write_unit(task["id"], job["items"][0])
        unit = json.loads(path.read_text(encoding="utf-8"))
        SmsTaskRunner.write_unit_status(path, unit, "send_requested")
        self.runner._save(job)
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver,
                                 self.stopping, max_workers=2)
        self.assertEqual(restored.snapshot(task["id"])["status"], "uncertain")
        self.assertEqual(restored.snapshot(task["id"])["counts"], {"uncertain": 1})

    def test_uncertain_number_does_not_stop_later_numbers(self):
        task = self.runner.create(self.body())
        first_number = self.body()["numbers"][0]

        def fail_first_then_send(device, job, item, unit_path):
            if item["number"] == first_number and item.get("attempts") == 1:
                SmsTaskRunner.write_unit_status(
                    unit_path, json.loads(unit_path.read_text(encoding="utf-8")),
                    "send_requested")
                raise RuntimeError("connection lost after tap")
            return self.deliver(device, job, item, unit_path)
        self.runner.deliver = fail_first_then_send
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "completed_with_errors")
        self.assertEqual(final["counts"], {"sent_verified": 2, "skipped": 1})
        self.assertEqual({r[1] for r in self.deliveries}, set(self.body()["numbers"][1:]))

    def test_failed_number_does_not_stop_later_numbers(self):
        task = self.runner.create(self.body())
        first_number = self.body()["numbers"][0]

        def fail_first(device, job, item, unit_path):
            if item["number"] == first_number and item.get("attempts") == 1:
                raise RuntimeError("network error before send")
            return self.deliver(device, job, item, unit_path)
        self.runner.deliver = fail_first
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "completed_with_errors")
        self.assertEqual(final["counts"], {"sent_verified": 2, "failed": 1})
        self.assertEqual({r[1] for r in self.deliveries}, set(self.body()["numbers"][1:]))

    def test_resume_completed_with_errors_requeues_failed_and_keeps_skipped(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task["id"]]
        first, second = job["items"][0], job["items"][1]
        path = self.runner._write_unit(task["id"], first)
        first.update(status="failed", error="network error")
        path2 = self.runner._write_unit(task["id"], second)
        unit2 = json.loads(path2.read_text(encoding="utf-8"))
        unit2["send_requested_at"] = "2026-11-22T12:00:00+00:00"
        SmsTaskRunner.write_unit_status(path2, unit2, "send_requested")
        second.update(status="skipped", error="发送结果不明，已跳过且未重发；请核对手机")
        job["status"] = "completed_with_errors"
        self.runner._save(job)
        result = self.runner.resume_unsent(task["id"])
        self.assertEqual(result["counts"], {"skipped": 1, "queued": 2})
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "completed_with_errors")
        self.assertEqual(final["counts"], {"sent_verified": 2, "skipped": 1})
        self.assertEqual({r[1] for r in self.deliveries}, {first["number"], self.body()["numbers"][2]})

    def test_resume_include_uncertain_requeues_skipped_number_after_owner_check(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task["id"]]
        first = job["items"][0]
        path = self.runner._write_unit(task["id"], first)
        unit = json.loads(path.read_text(encoding="utf-8"))
        unit["send_requested_at"] = "2026-11-22T12:00:00+00:00"
        SmsTaskRunner.write_unit_status(path, unit, "send_requested")
        first.update(status="skipped", error="发送结果不明，已跳过且未重发；请核对手机")
        job["status"] = "completed_with_errors"
        self.runner._save(job)
        result = self.runner.resume_unsent(task["id"], include_uncertain=True)
        self.assertEqual(result["counts"], {"queued": 3})
        requeued_unit = self.runner._read_unit(self.runner._unit_path(task["id"], first["index"]))
        self.assertEqual(requeued_unit["status"], "ready")
        self.assertNotIn("send_requested_at", requeued_unit)

    def test_resume_uncertain_skips_unknown_number_and_sends_remaining(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task['id']]
        first = job['items'][0]
        path = self.runner._write_unit(task['id'], first)
        unit = json.loads(path.read_text(encoding='utf-8'))
        unit['send_requested_at'] = '2026-11-22T12:00:00+00:00'
        SmsTaskRunner.write_unit_status(path, unit, 'send_requested')
        first['status'] = 'uncertain'
        first['error'] = '发送结果不明，请核对手机；禁止自动重发'
        job['status'] = 'uncertain'
        self.runner._save(job)
        result = self.runner.resume_unsent(task['id'])
        self.assertEqual(result['counts'], {'skipped': 1, 'queued': 2})
        skipped = next(i for i in result['items'] if i['status'] == 'skipped')
        self.assertEqual(skipped['number'], self.body()['numbers'][0])
        self.runner._run_job(task['id'])
        final = self.runner.snapshot(task['id'])
        self.assertEqual(final['status'], 'completed_with_errors')
        self.assertEqual(final['counts'], {'sent_verified': 2, 'skipped': 1})
        self.assertEqual({r[1] for r in self.deliveries}, set(self.body()['numbers'][1:]))
        # The durable send marker for the skipped number is untouched.
        skipped_unit = self.runner._read_unit(self.runner._unit_path(task['id'], skipped['index']))
        self.assertEqual(skipped_unit['status'], 'send_requested')
        self.assertEqual(skipped_unit['send_requested_at'], '2026-11-22T12:00:00+00:00')

    def test_resume_rejects_tasks_that_are_not_failed_or_uncertain(self):
        task = self.runner.create(self.body())
        with self.assertRaisesRegex(ValueError, '失败、待核对或部分完成'):
            self.runner.resume_unsent(task['id'])

    def test_create_removes_numbers_already_sent_today_by_earlier_task(self):
        first = self.runner.create(self.body())
        self.runner._run_job(first["id"])
        second = self.runner.create(self.body(numbers=["+15550000001", "+15559999999"]))
        self.assertEqual(second["total"], 1)
        self.assertEqual(second["removed_duplicates"], ["+15550000001"])
        self.assertEqual(second["counts"], {"queued": 1})

    def test_create_rejects_list_fully_sent_today(self):
        first = self.runner.create(self.body())
        self.runner._run_job(first["id"])
        with self.assertRaisesRegex(ValueError, "今天都已发送过"):
            self.runner.create(self.body())

    def test_create_keeps_numbers_sent_on_earlier_days(self):
        from datetime import timedelta
        first = self.runner.create(self.body())
        self.runner._run_job(first["id"])
        job = self.runner.jobs[first["id"]]
        job["created_at"] = (datetime.now(timezone.utc).astimezone() - timedelta(days=1)).isoformat()
        self.runner._save(job)
        second = self.runner.create(self.body())
        self.assertEqual(second["total"], 3)
        self.assertEqual(second["removed_duplicates"], [])

    def test_navigation_failure_stops_only_that_device(self):
        numbers = ["+15550000001", "+15550000002", "+15550000003"]
        task = self.runner.create(self.body(numbers=numbers))

        def return_fail(device, job, item, path):
            self.deliver(device, job, item, path)
            if device == "phone-a":
                raise RuntimeError("return navigation failed")
            return "sent_verified"
        self.runner.deliver = return_fail
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "failed")
        self.assertIn("该设备已停止", final["error"])
        self.assertEqual(final["counts"], {"sent_verified": 2, "queued": 1})
        self.assertEqual({r[1] for r in self.deliveries}, {numbers[0], numbers[1]})

    def test_gap_starts_at_send_action_and_receipt_time_is_included(self):
        clock = [1000.0]
        calls, waits = [], []
        def deliver(device, job, item, path):
            calls.append(clock[0])
            unit = json.loads(path.read_text())
            unit['send_requested_at'] = datetime.fromtimestamp(clock[0], timezone.utc).isoformat()
            clock[0] += 20  # receipt verification and navigation back to list
            SmsTaskRunner.write_unit_status(path, unit, 'sent_verified',
                sent_at=datetime.fromtimestamp(clock[0], timezone.utc).isoformat())
            return 'sent_verified'
        def wait(seconds, identifier=None, device=None):
            waits.append(seconds)
            snapshot = self.runner.snapshot(task['id'])
            self.assertEqual(snapshot['waiting_next_compose'], 1)
            self.assertEqual(snapshot['in_flight'], 0)
            clock[0] += seconds
            return True
        self.runner.deliver = deliver
        task = self.runner.create(self.body(numbers=['+15550000001', '+15550000002'],
            devices={'phone-a': {'min': 30, 'max': 30}}, concurrency=1))
        with patch('sms_tasks.time.time', side_effect=lambda: clock[0]), \
                patch.object(self.runner, '_wait_interval', side_effect=wait):
            self.runner._run_job(task['id'])
        self.assertEqual(calls, [1000, 1030])
        self.assertEqual(waits, [10])

    def test_slow_receipt_does_not_add_another_full_interval(self):
        clock = [1000.0]
        def deliver(device, job, item, path):
            unit = json.loads(path.read_text())
            unit['send_requested_at'] = datetime.fromtimestamp(clock[0], timezone.utc).isoformat()
            clock[0] += 40
            SmsTaskRunner.write_unit_status(path, unit, 'sent_verified',
                sent_at=datetime.fromtimestamp(clock[0], timezone.utc).isoformat())
            return 'sent_verified'
        self.runner.deliver = deliver
        task = self.runner.create(self.body(numbers=['+15550000001', '+15550000002'],
            devices={'phone-a': {'min': 30, 'max': 30}}, concurrency=1))
        with patch('sms_tasks.time.time', side_effect=lambda: clock[0]), \
                patch.object(self.runner, '_wait_interval') as wait:
            self.runner._run_job(task['id'])
        wait.assert_not_called()

    def test_waiting_next_compose_does_not_reserve_slot_for_other_devices(self):
        entered_wait = threading.Event()
        other_sent = threading.Event()
        def deliver(device, job, item, path):
            self.deliver(device, job, item, path)
            if device == 'phone-b':
                other_sent.set()
            return 'sent_verified'
        def wait(_seconds, identifier=None, device=None):
            entered_wait.set()
            self.assertTrue(other_sent.wait(2), 'second device was starved by the first device interval')
            return True
        self.runner.deliver = deliver
        task = self.runner.create(self.body(concurrency=1))
        # Use current action timestamps so device A genuinely has an interval to wait.
        def delivery(device, job, item, path):
            result = deliver(device, job, item, path)
            unit = json.loads(path.read_text())
            unit['send_requested_at'] = datetime.now(timezone.utc).isoformat()
            path.write_text(json.dumps(unit))
            return result
        self.runner.deliver = delivery
        with patch.object(self.runner, '_wait_interval', side_effect=wait):
            self.runner._run_job(task['id'])
        self.assertTrue(entered_wait.is_set())
        self.assertEqual(self.runner.snapshot(task['id'])['status'], 'completed')

    def test_api_and_legacy_tasks_never_exceed_three_in_flight(self):
        self.devices.update({'phone-c': {}, 'phone-d': {}})
        devices = {device: {'min': 1, 'max': 1} for device in self.devices}
        with self.assertRaisesRegex(ValueError, '3'):
            self.runner.create(self.body(devices=devices, concurrency=4))
        task = self.runner.create(self.body(devices=devices, concurrency=3,
            numbers=['+15550000001', '+15550000002', '+15550000003', '+15550000004']))
        self.runner.jobs[task['id']]['concurrency'] = 20  # legacy persisted configuration
        self.runner._save(self.runner.jobs[task['id']])
        runner = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver, self.stopping, max_workers=20)
        self.assertEqual(runner.max_workers, 3)
        active = [0, 0]
        lock = threading.Lock()
        barrier = threading.Barrier(3)
        def deliver(device, job, item, path):
            with lock:
                active[0] += 1
                active[1] = max(active)
            try:
                if item['index'] < 3:
                    barrier.wait(timeout=3)
                return self.deliver(device, job, item, path) or 'sent_verified'
            finally:
                with lock:
                    active[0] -= 1
        runner.deliver = deliver
        runner._run_job(task['id'])
        self.assertEqual(active[1], 3)
        self.assertEqual(runner.snapshot(task['id'])['status'], 'completed')

    def test_known_send_then_return_failure_stops_without_reclassifying_or_replaying_send(self):
        def deliver(device, job, item, path):
            self.deliver(device, job, item, path)
            raise RuntimeError('return navigation failed')
        self.runner.deliver = deliver
        task = self.runner.create(self.body(numbers=['+15550000001']))
        self.runner._run_job(task['id'])
        result = self.runner.snapshot(task['id'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['counts'], {'sent_verified': 1})
        self.assertIn('返回短信列表失败', result['error'])
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver, self.stopping)
        self.assertEqual(restored.snapshot(task['id'])['status'], 'failed')
        self.assertEqual(len(self.deliveries), 1)

    def test_restart_keeps_send_action_interval_for_next_unsent_number(self):
        task = self.runner.create(self.body(numbers=['+15550000001', '+15550000002'],
            devices={'phone-a': {'min': 30, 'max': 30}}, concurrency=1))
        job = self.runner.jobs[task['id']]
        job['status'] = 'running'
        job['items'][0].update(status='sending', next_delay_seconds=30)
        path = self.runner._write_unit(task['id'], job['items'][0])
        unit = json.loads(path.read_text())
        unit['send_requested_at'] = datetime.fromtimestamp(1000, timezone.utc).isoformat()
        SmsTaskRunner.write_unit_status(path, unit, 'sent_verified',
            sent_at=datetime.fromtimestamp(1020, timezone.utc).isoformat())
        self.runner._save(job)
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver, self.stopping)
        waits = []
        with patch('sms_tasks.time.time', return_value=1020), \
                patch.object(restored, '_wait_interval', side_effect=lambda delay, **kwargs: waits.append(delay) or True):
            restored._run_job(task['id'])
        self.assertEqual(waits, [10])
        self.assertEqual(len(self.deliveries), 1)


    def test_pause_task_keeps_queued_numbers_and_resume_continues(self):
        task = self.runner.create(self.body())
        paused = self.runner.pause(task["id"])
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["counts"], {"queued": 3})
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver,
                                 self.stopping, max_workers=2)
        self.assertEqual(restored.snapshot(task["id"])["status"], "paused")
        resumed = restored.resume_paused(task["id"])
        self.assertEqual(resumed["status"], "queued")
        self.assertEqual(resumed["paused_devices"], [])
        restored._run_job(task["id"])
        self.assertEqual(restored.snapshot(task["id"])["counts"], {"sent_verified": 3})

    def test_pause_running_task_stops_before_next_number(self):
        def deliver(device, job, item, path):
            self.deliver(device, job, item, path)
            self.runner.pause(job["id"])
            return "sent_verified"
        self.runner.deliver = deliver
        task = self.runner.create(self.body(numbers=["+15550000001", "+15550000002"],
            devices={"phone-a": {"min": 1, "max": 1}}, concurrency=1))
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "paused")
        self.assertEqual(final["counts"], {"sent_verified": 1, "queued": 1})
        self.assertEqual(len(self.deliveries), 1)

    def test_resume_paused_keeps_failed_numbers_and_skips_uncertain(self):
        task = self.runner.create(self.body())
        job = self.runner.jobs[task["id"]]
        first, second = job["items"][0], job["items"][1]
        path = self.runner._write_unit(task["id"], first)
        unit = json.loads(path.read_text(encoding="utf-8"))
        unit["send_requested_at"] = "2026-11-22T12:00:00+00:00"
        SmsTaskRunner.write_unit_status(path, unit, "send_requested")
        first.update(status="uncertain", error="发送结果不明")
        second.update(status="failed", error="network error")
        self.runner.pause(task["id"])
        result = self.runner.resume_paused(task["id"])
        self.assertEqual(result["counts"], {"skipped": 1, "failed": 1, "queued": 1})
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "completed_with_errors")
        self.assertEqual(final["counts"], {"skipped": 1, "failed": 1, "sent_verified": 1})
        self.assertEqual({row[1] for row in self.deliveries}, {self.body()["numbers"][2]})

    def test_resume_paused_rejects_non_paused_task(self):
        task = self.runner.create(self.body())
        with self.assertRaisesRegex(ValueError, "已暂停"):
            self.runner.resume_paused(task["id"])

    def test_device_pause_stops_only_that_device_and_resume_continues(self):
        import time
        task = self.runner.create(self.body(
            numbers=["+15550000001", "+15550000002", "+15550000003", "+15550000004"],
            devices={"phone-a": {"min": 1, "max": 1}, "phone-b": {"min": 1, "max": 1}},
            concurrency=2))
        self.runner.pause_device(task["id"], "phone-a")
        worker = threading.Thread(target=self.runner._run_job, args=(task["id"],))
        worker.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if sum(1 for device, _, _ in self.deliveries if device == "phone-b") == 2:
                break
            time.sleep(.05)
        snapshot = self.runner.snapshot(task["id"])
        self.assertTrue(next(row for row in snapshot["device_progress"] if row["udid"] == "phone-a")["paused"])
        self.runner.resume_device(task["id"], "phone-a")
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["counts"], {"sent_verified": 4})

    def test_cancel_device_marks_its_queued_numbers_cancelled(self):
        task = self.runner.create(self.body(
            numbers=["+15550000001", "+15550000002", "+15550000003", "+15550000004"],
            devices={"phone-a": {"min": 1, "max": 1}, "phone-b": {"min": 1, "max": 1}},
            concurrency=2))
        self.runner.cancel_device(task["id"], "phone-a")
        self.runner._run_job(task["id"])
        final = self.runner.snapshot(task["id"])
        self.assertEqual(final["status"], "cancelled")
        self.assertEqual(final["counts"], {"sent_verified": 2, "cancelled": 2})
        self.assertEqual({row[0] for row in self.deliveries}, {"phone-b"})

    def test_paused_task_survives_restart_with_device_pause(self):
        task = self.runner.create(self.body())
        self.runner.pause_device(task["id"], "phone-a")
        self.runner.pause(task["id"])
        restored = SmsTaskRunner(self.temp.name, lambda: self.devices, self.deliver,
                                 self.stopping, max_workers=2)
        snapshot = restored.snapshot(task["id"])
        self.assertEqual(snapshot["status"], "paused")
        device_rows = {row["udid"]: row for row in snapshot["device_progress"]}
        self.assertTrue(device_rows["phone-a"]["paused"])
        self.assertFalse(device_rows["phone-b"]["paused"])

    def test_pause_device_rejects_unknown_device(self):
        task = self.runner.create(self.body())
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.runner.pause_device(task["id"], "phone-z")

    def test_cancel_paused_task_still_cancels(self):
        task = self.runner.create(self.body())
        self.runner.pause(task["id"])
        cancelled = self.runner.cancel(task["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["counts"], {"cancelled": 3})


class DailyWindowSmsTaskTests(unittest.TestCase):
    """Daily-window scheduling: lognormal pace, window epochs, per-hour guard."""

    SCHEDULE = {"window_start": "06:00", "window_end": "13:00",
                "interval_mean": 420, "sigma": 0.45, "per_hour": 10}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runner = SmsTaskRunner(self.temp.name, lambda: {"U1": {}, "U2": {}},
                                    lambda *args, **kwargs: "sent_verified",
                                    threading.Event(), max_workers=2)

    def local_day_epoch(self, day, hhmm):
        hour, minute = map(int, hhmm.split(":"))
        return datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time()).astimezone().timestamp()

    def at_time(self, hour, minute=0, second=0):
        local = datetime.now().astimezone()
        target = datetime.combine(local.date(),
                                  datetime.strptime(f"{hour:02d}:{minute:02d}", "%H:%M").time())
        return target.astimezone().timestamp() + second

    def job_for(self, schedule=None):
        identifier = "a" * 32
        self.runner.jobs[identifier] = {
            "id": identifier, "version": 1, "name": "t", "created_at": _iso_now(),
            "updated_at": _iso_now(), "start_mode": "daily_window", "start_at": None,
            "due_at": time.time(), "timezone": None,
            "schedule": schedule or self.SCHEDULE, "concurrency": 1,
            "devices": [{"udid": "U1", "window_offset": None, "recent_sends": []}],
            "texts": ["hi"], "status": "queued", "removed_duplicates": [],
            "paused_devices": [], "cancelled_devices": [],
            "items": [{"index": 0, "number": "+10000000001", "text": "hi", "task_id": identifier,
                       "device": "U1", "status": "queued", "attempts": 0,
                       "last_send_at": None, "error": None}],
            "cancel_requested": False, "error": None}
        return identifier

    def test_validate_schedule(self):
        from sms_tasks import _validate_schedule
        ok = _validate_schedule({"schedule": self.SCHEDULE})
        self.assertEqual((ok["interval_mean"], ok["sigma"], ok["per_hour"]), (420, 0.45, 10))
        for bad, message in [
            ({"window_start": "13:00", "window_end": "06:00"}, "end before start"),
            ({"window_start": "6"}, "bad format"),
            ({"interval_mean": 10}, "mean too small"),
            ({"interval_mean": 7201}, "mean too big"),
            ({"sigma": 2.0}, "sigma too big"),
            ({"per_hour": 0}, "per hour zero"),
            ({"per_hour": 61}, "per hour too big"),
        ]:
            with self.assertRaises(ValueError, msg=message):
                _validate_schedule({"schedule": dict(self.SCHEDULE, **bad)})

    def test_window_epochs(self):
        now = time.time()
        start, end, tomorrow = self.runner._window_epochs(self.SCHEDULE, now)
        local = datetime.fromtimestamp(now).astimezone()
        self.assertAlmostEqual(start, self.local_day_epoch(local.date(), "06:00"), delta=1)
        self.assertAlmostEqual(end, self.local_day_epoch(local.date(), "13:00"), delta=1)
        self.assertAlmostEqual(tomorrow, self.local_day_epoch(local.date() + timedelta(days=1), "06:00"), delta=1)
        self.assertEqual(end - start, 7 * 3600)
        self.assertEqual(tomorrow - start, 24 * 3600)

    def test_device_due_outside_window(self):
        identifier = self.job_for()
        before = self.at_time(3, 0)
        due = self.runner._device_due(identifier, "U1", before)
        window_start, _, _ = self.runner._window_epochs(self.SCHEDULE, before)
        self.assertLessEqual(window_start, due)
        self.assertLessEqual(due, window_start + 300)
        after = self.at_time(20, 0)
        due = self.runner._device_due(identifier, "U1", after)
        _, _, tomorrow = self.runner._window_epochs(self.SCHEDULE, after)
        self.assertLessEqual(tomorrow, due)
        self.assertLessEqual(due, tomorrow + 300)

    def test_device_due_inside_window_no_history(self):
        identifier = self.job_for()
        due = self.runner._device_due(identifier, "U1", self.at_time(10, 0))
        self.assertLessEqual(due, self.at_time(10, 0))

    def test_rate_guard(self):
        identifier = self.job_for()
        now = self.at_time(10, 0)
        row = self.runner.jobs[identifier]["devices"][0]
        row["recent_sends"] = [now - 50 * 60 - i * 60 for i in range(10)]
        due = self.runner._device_due(identifier, "U1", now)
        self.assertAlmostEqual(due, row["recent_sends"][0] + 3600, delta=1)
        row["recent_sends"] = row["recent_sends"][:9]
        due = self.runner._device_due(identifier, "U1", now)
        self.assertLessEqual(due, now)

    def test_next_compose_outside_window_pushes_tomorrow(self):
        identifier = self.job_for()
        now = self.at_time(12, 50)
        self.runner.jobs[identifier]["items"][0].update(status="sent_verified", next_compose_at=now + 2000)
        due = self.runner._device_due(identifier, "U1", now)
        _, _, tomorrow = self.runner._window_epochs(self.SCHEDULE, now)
        self.assertLessEqual(tomorrow, due)
        self.assertLessEqual(due, tomorrow + 300)

    def test_lognormal_delay_stats(self):
        samples = [self.runner._lognormal_delay(self.SCHEDULE) for _ in range(20000)]
        self.assertTrue(all(sample >= 1 for sample in samples))
        mean = statistics.mean(samples)
        self.assertLessEqual(400, mean)
        self.assertLessEqual(mean, 440)
        p90 = sorted(samples)[int(len(samples) * 0.9)]
        self.assertLessEqual(180, p90)
        self.assertLessEqual(p90, 800)

    def test_create_daily_window(self):
        body = {"name": "窗口任务", "numbers": ["+10000000001", "+10000000002"], "texts": ["hi"],
                "devices": {"U1": {}, "U2": {}}, "concurrency": 1, "startMode": "daily_window",
                "startAt": None, "timezone": None, "schedule": self.SCHEDULE}
        snapshot = self.runner.create(body)
        self.assertEqual(snapshot["status"], "queued")
        expected_schedule = dict(self.SCHEDULE, start_date=datetime.now().astimezone().date().isoformat())
        self.assertEqual(snapshot["schedule"], expected_schedule)
        self.assertEqual({row["udid"] for row in snapshot["devices"]}, {"U1", "U2"})
        self.assertTrue(all("recent_sends" not in row for row in snapshot["devices"]))
        self.assertNotIn("window_offset", snapshot["devices"][0])
        for mode in ("immediate", "scheduled"):
            bad = dict(body, startMode=mode)
            if mode == "scheduled":
                bad["startAt"] = (datetime.now().astimezone() + timedelta(hours=1)).isoformat()
            with self.assertRaisesRegex(ValueError, "窗口参数"):
                self.runner.create(bad)


if __name__ == "__main__":
    unittest.main()
