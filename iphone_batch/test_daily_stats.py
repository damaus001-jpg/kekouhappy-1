import json
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

from daily_stats import daily_stats, local_date, replied_numbers_today, sent_numbers_today

UDID = '00008030-001259D42209802E'
NUMBER_A = '+15550000001'
NUMBER_B = '+15550000002'


class DailyStatsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'workspace' / 'sms-tasks' / 'task-one' / 'items').mkdir(parents=True)
        (self.root / 'workspace' / 'replies').mkdir(parents=True)
        (self.root / 'diagnostics').mkdir(parents=True)

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def test_local_date_handles_naive_and_offset(self):
        self.assertEqual(local_date('2026-11-29T08:00:00'), date(2026, 11, 29))
        self.assertEqual(local_date('2026-11-29T05:00:19.584294-08:00'), date(2026, 11, 29))
        self.assertIsNone(local_date('not-a-date'))

    def test_sent_today_counts_task_and_manual_verified_sends(self):
        today = date.today()
        yesterday = today - timedelta(days=1)
        self.write('workspace/sms-tasks/task-one/items/00000.json',
                   {'status': 'sent_verified', 'number': NUMBER_A,
                    'sent_at': today.isoformat() + 'T09:00:00'})
        self.write('workspace/sms-tasks/task-one/items/00001.json',
                   {'status': 'sent_verified', 'number': '+15550000009',
                    'sent_at': yesterday.isoformat() + 'T09:00:00'})
        self.write('workspace/sms-tasks/task-one/items/00002.json',
                   {'status': 'queued', 'number': '+15550000008'})
        self.write('workspace/replies/reply-one.json',
                   {'status': 'sent_verified', 'phone_number': NUMBER_B,
                    'sent_at': today.isoformat() + 'T10:00:00'})
        sent = sent_numbers_today(self.root, today)
        self.assertEqual(sent, {'+15550000001', '+15550000002'})

    def test_replied_today_requires_todays_sent_number_and_any_walled_incoming(self):
        today = date.today()
        yesterday = today - timedelta(days=1)
        self.write('diagnostics/sms-live-abc-reading.json', {
            'device': UDID, 'contact': NUMBER_A, 'phone_number': NUMBER_A,
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'incoming', 'text': 'Old', 'time': '10:00', 'kind': 'text',
                 'date': yesterday.isoformat(), 'date_label': 'Yesterday 10:00',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        sent = {'+15550000001', '+15550000002'}
        # Any walled incoming counts for a number sent today; numbers not
        # sent today never count even when they have walled replies.
        self.write('diagnostics/sms-live-def-reading.json', {
            'device': UDID, 'contact': '+15550000003', 'phone_number': '+15550000003',
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'incoming', 'text': 'Hi', 'time': '10:00', 'kind': 'text',
                 'date': today.isoformat(), 'date_label': 'Today 10:00',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        replied = replied_numbers_today(self.root, [UDID], sent, today)
        self.assertEqual(replied, {'+15550000001'})

    def test_daily_stats_combines_both(self):
        today = date.today()
        self.write('workspace/sms-tasks/task-one/items/00000.json',
                   {'status': 'sent_verified', 'number': NUMBER_A,
                    'sent_at': today.isoformat() + 'T09:00:00'})
        self.write('workspace/replies/reply-one.json',
                   {'status': 'sent_verified', 'phone_number': NUMBER_B,
                    'sent_at': today.isoformat() + 'T10:00:00'})
        self.write('diagnostics/sms-live-abc-reading.json', {
            'device': UDID, 'contact': NUMBER_A, 'phone_number': NUMBER_A,
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'incoming', 'text': 'Hello', 'time': '09:02', 'kind': 'text',
                 'date': today.isoformat(), 'date_label': 'Today 09:02',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        stats = daily_stats(self.root, [UDID])
        self.assertEqual(stats['sent_today'], 2)
        self.assertEqual(stats['replied_today'], 1)
        self.assertEqual(stats['day'], today.isoformat())

    def test_detailed_chat_hits_today_counts_todays_keyword_bubbles(self):
        from daily_stats import detailed_chat_hits_today
        today = date.today()
        yesterday = today - timedelta(days=1)
        self.write('diagnostics/sms-live-a-reading.json', {
            'device': UDID, 'contact': NUMBER_A, 'phone_number': NUMBER_A,
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'outgoing', 'text': 'Let us move to Signal.', 'time': '09:00', 'kind': 'text',
                 'date': today.isoformat(), 'date_label': 'Today 09:00',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        # Yesterday-only hit never counts.
        self.write('diagnostics/sms-live-b-reading.json', {
            'device': UDID, 'contact': NUMBER_B, 'phone_number': NUMBER_B,
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'incoming', 'text': 'WhatsApp me later', 'time': '10:00', 'kind': 'text',
                 'date': yesterday.isoformat(), 'date_label': 'Yesterday 10:00',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        # Mixed-case WhatsAPP today counts even without today's send.
        self.write('diagnostics/sms-live-c-reading.json', {
            'device': UDID, 'contact': '+15550000003', 'phone_number': '+15550000003',
            'created': today.isoformat() + 'T09:30:00',
            'messages': [
                {'side': 'incoming', 'text': 'On WhatsAPP?', 'time': '09:02', 'kind': 'text',
                 'date': today.isoformat(), 'date_label': 'Today 09:02',
                 'date_source': 'ui_separator', 'date_precision': 'relative-label'},
            ]})
        hits = detailed_chat_hits_today(self.root, [UDID], today)
        self.assertEqual(sorted(hits), sorted(['+15550000001', '+15550000003']))
        self.assertEqual(hits['+15550000001'], '09:00')
        stats = daily_stats(self.root, [UDID])
        self.assertIn('detailed_today', stats)
        self.assertEqual(stats['detailed_today'], 2)


if __name__ == '__main__':
    unittest.main()
