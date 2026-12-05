import json
import tempfile
import threading
from pathlib import Path
import unittest

from sms_tasks import SmsTaskRunner, _phone_key


class ReplyRateTests(unittest.TestCase):
    def runner(self, root):
        return SmsTaskRunner(root, lambda: {}, lambda *args: None, threading.Event())

    def add_job(self, runner, items, status='running'):
        job_id = 'a' * 32
        runner.jobs[job_id] = {
            'id': job_id, 'name': 'Reply test', 'created_at': '2026-12-05T10:00:00-08:00',
            'status': status, 'items': items, 'devices': [],
        }
        return job_id

    def ledger(self, workspace, device, contact, sides):
        directory = workspace / 'message-ledger'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (device[:8] + '-' + contact.replace('+', '') + '.json')).write_text(
            json.dumps({'device': device, 'contact': contact,
                        'messages': [{'side': side, 'text': 'x'} for side in sides]}),
            encoding='utf-8')

    def test_daily_summary_counts_replied_numbers(self):
        with tempfile.TemporaryDirectory() as root:
            runner = self.runner(root)
            workspace = Path(root) / 'workspace'
            self.ledger(workspace, 'phone-a', '+15550000001', ['incoming', 'outgoing'])
            self.ledger(workspace, 'phone-a', '+15550000002', ['outgoing'])
            items = [
                {'number': '+15550000001', 'device': 'phone-a', 'status': 'sent_verified'},
                {'number': '+15550000002', 'device': 'phone-a', 'status': 'sent_verified'},
                {'number': '+15550000003', 'device': 'phone-a', 'status': 'queued'},
            ]
            self.add_job(runner, items)
            row = runner.daily_summary()[0]
            self.assertEqual(row['sent'], 2)
            self.assertEqual(row['replied'], 1)
            self.assertEqual(row['reply_rate'], 50.0)

    def test_reply_rate_rounds_to_one_decimal(self):
        with tempfile.TemporaryDirectory() as root:
            runner = self.runner(root)
            workspace = Path(root) / 'workspace'
            self.ledger(workspace, 'phone-a', '+15550000001', ['incoming'])
            items = [{'number': '+1555000000%d' % index, 'device': 'phone-a', 'status': 'sent_verified'}
                     for index in (1, 2, 3)]
            self.add_job(runner, items)
            row = runner.daily_summary()[0]
            self.assertEqual(row['replied'], 1)
            self.assertEqual(row['reply_rate'], 33.3)

    def test_no_sent_numbers_reports_zero_rate(self):
        with tempfile.TemporaryDirectory() as root:
            runner = self.runner(root)
            items = [{'number': '+15550000001', 'device': 'phone-a', 'status': 'queued'}]
            self.add_job(runner, items)
            row = runner.daily_summary()[0]
            self.assertEqual(row['sent'], 0)
            self.assertEqual(row['replied'], 0)
            self.assertEqual(row['reply_rate'], 0.0)

    def test_phone_key_normalises_formatting(self):
        self.assertEqual(_phone_key('+1 (555) 000-0001'), '+15550000001')
        self.assertEqual(_phone_key(''), '')


if __name__ == '__main__':
    unittest.main()
