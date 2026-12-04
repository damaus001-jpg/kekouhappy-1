import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta

from sms_tasks import SmsTaskRunner, _validate_schedule


def local_today():
    return datetime.now().astimezone().date()


def local_day(days=0):
    return (local_today() + timedelta(days=days)).isoformat()


def schedule_body(start_date=None, **overrides):
    value = {"window_start": "06:00", "window_end": "13:00",
             "interval_mean": 420, "sigma": 0.45, "per_hour": 10}
    if start_date is not None:
        value["start_date"] = start_date
    value.update(overrides)
    return value


class DailyWindowStartDateTests(unittest.TestCase):
    def test_validate_schedule_accepts_legacy_camel_case_keys(self):
        # 用户 2026-12-04 实机发现“每日窗口参数无效”：旧前端提交驼峰键
        # （windowStart 等），后端需兼容并规范化为下划线键。
        validated = _validate_schedule({"schedule": {
            "windowStart": "06:00", "windowEnd": "13:00", "intervalMean": 420,
            "sigma": 0.45, "perHour": 10, "startDate": local_day(1)}})
        self.assertEqual(validated["window_start"], "06:00")
        self.assertEqual(validated["window_end"], "13:00")
        self.assertEqual(validated["interval_mean"], 420)
        self.assertEqual(validated["per_hour"], 10)
        self.assertEqual(validated["start_date"], local_day(1))

    def test_create_accepts_legacy_camel_case_schedule(self):
        with tempfile.TemporaryDirectory() as root:
            runner = SmsTaskRunner(root, lambda: {"phone-a": {}}, lambda *args: None, threading.Event())
            created = runner.create({
                "name": "Camel window", "numbers": ["+15550000001"], "texts": ["hi"],
                "devices": {"phone-a": {"min": 1, "max": 2}}, "concurrency": 1,
                "startMode": "daily_window",
                "schedule": {"windowStart": "06:00", "windowEnd": "13:00", "intervalMean": 420,
                             "sigma": 0.45, "perHour": 10, "startDate": local_day()}})
            self.assertEqual(created["schedule"]["window_start"], "06:00")
            self.assertEqual(created["schedule"]["start_date"], local_day())

    def test_validate_schedule_accepts_start_date_and_defaults_to_today(self):
        validated = _validate_schedule({"schedule": schedule_body(start_date=local_day(1))})
        self.assertEqual(validated["start_date"], local_day(1))
        validated = _validate_schedule({"schedule": schedule_body()})
        self.assertEqual(validated["start_date"], local_today().isoformat())

    def test_validate_schedule_rejects_past_start_date(self):
        with self.assertRaises(ValueError):
            _validate_schedule({"schedule": schedule_body(start_date=local_day(-1))})
        with self.assertRaises(ValueError):
            _validate_schedule({"schedule": schedule_body(start_date="not-a-date")})

    def test_window_epochs_waits_for_future_start_date(self):
        with tempfile.TemporaryDirectory() as root:
            runner = SmsTaskRunner(root, lambda: {}, lambda *args: None, threading.Event())
            schedule = schedule_body(start_date=local_day(3))
            now = time.time()
            start, end, tomorrow = runner._window_epochs(schedule, now)
            target = datetime.strptime(schedule["start_date"], "%Y-%m-%d").date()
            expected_start = datetime.combine(target, datetime.strptime("06:00", "%H:%M").time()) \
                .astimezone().timestamp()
            self.assertAlmostEqual(start, expected_start, delta=1)
            self.assertGreater(end, start)
            self.assertGreater(tomorrow, end)

    def test_window_epochs_uses_today_once_start_date_passed(self):
        with tempfile.TemporaryDirectory() as root:
            runner = SmsTaskRunner(root, lambda: {}, lambda *args: None, threading.Event())
            schedule = schedule_body(start_date=local_day(-2))
            start, end, _ = runner._window_epochs(schedule, time.time())
            today_start = datetime.combine(local_today(),
                                           datetime.strptime("06:00", "%H:%M").time()).astimezone().timestamp()
            self.assertAlmostEqual(start, today_start, delta=1)


class DailyWindowExclusiveDayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.devices = {"phone-a": {}, "phone-b": {}}
        self.stopping = threading.Event()
        self.runner = SmsTaskRunner(self.temp.name, lambda: self.devices,
                                    lambda *args: None, self.stopping, max_workers=2)

    def body(self, **overrides):
        value = {"name": "Window campaign",
                 "numbers": ["+15550000001", "+15550000002"],
                 "texts": ["First"],
                 "devices": {"phone-a": {"min": 1, "max": 2}},
                 "concurrency": 1,
                 "startMode": "daily_window",
                 "schedule": schedule_body(start_date=local_day())}
        value.update(overrides)
        return value

    def test_active_window_task_blocks_other_tasks_same_day(self):
        self.runner.create(self.body())
        with self.assertRaises(ValueError) as context:
            self.runner.create(self.body(name="Second window"))
        self.assertIn("当日已有每日窗口任务", str(context.exception))
        with self.assertRaises(ValueError):
            self.runner.create({**self.body(), "startMode": "immediate", "schedule": None})

    def test_future_window_task_does_not_block_today(self):
        self.runner.create(self.body(schedule=schedule_body(start_date=local_day(1))))
        created = self.runner.create({**self.body(), "startMode": "immediate", "schedule": None,
                                      "name": "Immediate today"})
        self.assertEqual(created["status"], "queued")

    def test_cancelled_window_task_releases_the_day(self):
        existing = self.runner.create(self.body())
        self.runner.cancel(existing["id"])
        created = self.runner.create(self.body(name="After cancel"))
        self.assertEqual(created["start_mode"], "daily_window")

    def test_past_window_start_date_is_rejected_at_create(self):
        with self.assertRaises(ValueError):
            self.runner.create(self.body(schedule=schedule_body(start_date=local_day(-2))))


if __name__ == "__main__":
    unittest.main()
