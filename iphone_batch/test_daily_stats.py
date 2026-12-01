import json
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

from daily_stats import (daily_stats, detailed_by_day, local_date, rates,
                         sent_by_day, walled_numbers_with_incoming)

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

    def walled(self, name, number, messages):
        self.write(f'diagnostics/sms-live-{name}-reading.json', {
            'device': UDID, 'contact': number, 'phone_number': number,
            'created': date.today().isoformat() + 'T09:30:00', 'messages': messages})

    def message(self, side, text, day, time='09:00'):
        return {'side': side, 'text': text, 'time': time, 'kind': 'text',
                'date': day.isoformat(), 'date_label': f'{day} {time}',
                'date_source': 'ui_separator', 'date_precision': 'relative-label'}

    def test_local_date_handles_naive_and_offset(self):
        self.assertEqual(local_date('2026-11-29T08:00:00'), date(2026, 11, 29))
        self.assertEqual(local_date('2026-11-29T05:00:19.584294-08:00'), date(2026, 11, 29))
        self.assertIsNone(local_date('not-a-date'))

    def test_sent_by_day_counts_task_and_manual_verified_sends(self):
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
        days = sent_by_day(self.root)
        self.assertEqual(days[today], {'+15550000001', '+15550000002'})
        self.assertEqual(days[yesterday], {'+15550000009'})

    def test_replied_requires_sent_number_with_any_walled_incoming(self):
        today = date.today()
        yesterday = today - timedelta(days=1)
        self.walled('a', NUMBER_A, [self.message('incoming', 'Old', yesterday)])
        self.walled('b', '+15550000003', [self.message('incoming', 'Hi', today)])
        replied = walled_numbers_with_incoming(self.root, [UDID])
        self.assertEqual(replied, {'+15550000001', '+15550000003'})
        stats = daily_stats(self.root, [UDID])
        self.assertEqual(stats['sent_today'], 0)
        self.assertEqual(stats['replied_today'], 0)
        self.assertEqual(stats['detailed_today'], 0)

    def test_daily_stats_combines_both(self):
        today = date.today()
        self.write('workspace/sms-tasks/task-one/items/00000.json',
                   {'status': 'sent_verified', 'number': NUMBER_A,
                    'sent_at': today.isoformat() + 'T09:00:00'})
        self.write('workspace/replies/reply-one.json',
                   {'status': 'sent_verified', 'phone_number': NUMBER_B,
                    'sent_at': today.isoformat() + 'T10:00:00'})
        self.walled('a', NUMBER_A, [self.message('incoming', 'Hello', today)])
        stats = daily_stats(self.root, [UDID])
        self.assertEqual(stats['sent_today'], 2)
        self.assertEqual(stats['replied_today'], 1)
        self.assertEqual(stats['detailed_today'], 0)
        self.assertEqual(stats['day'], today.isoformat())
        self.assertEqual(len(stats['daily']), 14)
        self.assertEqual(len(stats['weekly']), 12)
        self.assertEqual(len(stats['monthly']), 12)
        today_point = stats['daily'][-1]
        self.assertEqual(today_point['sent'], 2)
        self.assertEqual(today_point['reply_rate'], 0.5)

    def test_detailed_hits_today_counts_todays_keyword_bubbles(self):
        today = date.today()
        yesterday = today - timedelta(days=1)
        self.walled('a', NUMBER_A, [self.message('outgoing', 'Let us move to Signal.', today)])
        self.walled('b', NUMBER_B, [self.message('incoming', 'WhatsApp me later', yesterday)])
        self.walled('c', '+15550000003', [self.message('incoming', 'On WhatsAPP?', today, '09:02')])
        hits = detailed_by_day(self.root, [UDID])
        self.assertEqual(hits[today], {'+15550000001', '+15550000003'})
        # Yesterday's hit stays recorded on its own day but never counts today.
        self.assertEqual(hits[yesterday], {'+15550000002'})
        stats = daily_stats(self.root, [UDID])
        self.assertEqual(stats['detailed_today'], 2)
        self.assertEqual(stats['daily'][-1]['detailed'], 2)
        # 详聊转化率 = 详聊 / 回复（这里回复为 0 → 0）
        self.assertEqual(stats['daily'][-1]['detailed_rate'], 0.0)

    def test_rates_guard_zero_denominators(self):
        self.assertEqual(rates(0, 0, 0), {'reply_rate': 0.0, 'detailed_rate': 0.0})
        self.assertEqual(rates(4, 1, 0), {'reply_rate': 0.25, 'detailed_rate': 0.0})

    def test_weekly_monthly_series_aggregate_and_label(self):
        today = date.today()
        self.write('workspace/sms-tasks/task-one/items/00000.json',
                   {'status': 'sent_verified', 'number': NUMBER_A,
                    'sent_at': today.isoformat() + 'T09:00:00'})
        self.walled('a', NUMBER_A, [self.message('incoming', 'Hi', today)])
        stats = daily_stats(self.root, [UDID])
        this_week = stats['weekly'][-1]
        week_start = date.fromisoformat(this_week['start'])
        week_end = week_start + timedelta(days=6)
        self.assertTrue(week_start <= today <= week_end)
        self.assertEqual(this_week['sent'], 1)
        self.assertEqual(this_week['replied'], 1)
        this_month = stats['monthly'][-1]
        self.assertEqual(this_month['sent'], 1)
        self.assertEqual(this_month['label'], f'{today.year}-{today.month:02d}')

    def test_persist_anchored_writes_back_once(self):
        from message_archive import conversations, persist_anchored
        path = self.root / 'diagnostics' / 'sms-live-legacy-reading.json'
        path.write_text(json.dumps({
            'device': UDID, 'contact': NUMBER_A, 'phone_number': NUMBER_A,
            'created': '2026-11-29T11:00:00',
            'messages': [{'side': 'outgoing', 'text': 'Hi', 'time': '10:26', 'kind': 'text',
                          'date_label': 'Today 10:26', 'date_source': 'ui_separator',
                          'date_precision': 'relative-label'}],
        }, ensure_ascii=False), encoding='utf-8')
        self.assertTrue(persist_anchored(path))
        value = json.loads(path.read_text(encoding='utf-8'))
        self.assertTrue(value['date_anchored'])
        self.assertEqual(value['messages'][0]['date'], '2026-11-29')
        self.assertFalse(persist_anchored(path))
        records = conversations(UDID, self.root / 'diagnostics')
        self.assertEqual([m['date'] for m in records[0]['messages']], ['2026-11-29'])

    def test_wall_path_fixed_per_device_number(self):
        from workspace_service import WorkspaceService
        service = WorkspaceService.__new__(WorkspaceService)
        service.root = self.root
        path = service.wall_path(UDID, '+1 (555) 000-0001')
        self.assertEqual(path.name, f'sms-live-{UDID[-8:]}-15550000001.json')


if __name__ == '__main__':
    unittest.main()
