import json
from pathlib import Path
import tempfile
import unittest

from number_history import lookup


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def wall(device, contact, phone, created, messages):
    return {'device': device, 'contact': contact, 'phone_number': phone,
            'created': created, 'messages': messages}


class NumberHistoryTests(unittest.TestCase):
    def test_merges_ui_and_database_copies_and_anchors_relative_dates(self):
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Path(root) / 'diagnostics'
            messages = [
                {'side': 'incoming', 'text': 'Hi', 'time': '17:26',
                 'date': None, 'date_label': 'Today 17:26', 'date_source': 'ui_separator',
                 'message_id': 'ui:one'},
                {'side': 'outgoing', 'text': 'Hello', 'time': '17:27',
                 'date': None, 'date_label': 'Today 17:26', 'date_source': 'ui_separator',
                 'message_id': 'ui:two', 'bubble_status': {'delivery': 'delivered'}},
            ]
            write_json(diagnostics / 'sms-live-a-reading.json',
                       wall('phone-a', '+1 (555) 010-0001', '+15550100001',
                            '2026-11-17T18:00:00', messages))
            database_copies = [
                {'side': 'incoming', 'text': 'Hi', 'time': '17:26',
                 'date': '11-17', 'date_label': 'Tue, Nov 17 at 17:26', 'date_source': 'ui_separator'},
                {'side': 'outgoing', 'text': 'Hello', 'time': '17:27',
                 'date': '11-17', 'date_label': 'Tue, Nov 17 at 17:26', 'date_source': 'ui_separator'},
            ]
            write_json(diagnostics / 'sms-live-b-reading.json',
                       wall('phone-a', '+15550100001', '+15550100001',
                            '2026-11-24T18:00:00', database_copies))
            result = lookup(root, '5550100001')
            self.assertEqual(result['number'], '(555) 010-0001')
            self.assertEqual(len(result['conversations']), 1)
            conversation = result['conversations'][0]
            self.assertEqual(conversation['message_count'], 2)
            self.assertEqual([m['text'] for m in conversation['messages']], ['Hi', 'Hello'])
            self.assertTrue(all(m['date'] == '2026-11-17' for m in conversation['messages']))
            hello = next(m for m in conversation['messages'] if m['text'] == 'Hello')
            self.assertEqual(hello['bubble_status']['delivery'], 'delivered')

    def test_repeated_identical_bubbles_on_different_days_are_kept(self):
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Path(root) / 'diagnostics'
            messages = [
                {'side': 'outgoing', 'text': 'Hi', 'time': '10:00', 'date': '10-06',
                 'date_label': 'Tue, Oct 6 at 10:00', 'date_source': 'ui_separator'},
                {'side': 'outgoing', 'text': 'Hi', 'time': '10:00', 'date': '10-07',
                 'date_label': 'Wed, Oct 7 at 10:00', 'date_source': 'ui_separator'},
            ]
            write_json(diagnostics / 'wall-reading.json',
                       wall('phone-a', '+15550100001', '+15550100001',
                            '2026-10-08T12:00:00', messages))
            result = lookup(root, '5550100001')
            conversation = result['conversations'][0]
            self.assertEqual(conversation['message_count'], 2)
            self.assertEqual([m['date'] for m in conversation['messages']],
                             ['2026-10-06', '2026-10-07'])

    def test_returns_task_and_manual_send_records(self):
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Path(root) / 'diagnostics'
            write_json(diagnostics / 'wall-reading.json',
                       wall('phone-a', '+15550100001', '+15550100001',
                            '2026-11-17T18:00:00',
                            [{'side': 'outgoing', 'text': 'Hello', 'time': '18:00',
                              'date': '11-17', 'date_source': 'ui_separator'}]))
            write_json(Path(root) / 'workspace' / 'sms-tasks' / ('a' * 32 + '.json'), {
                'id': 'a' * 32, 'name': '早间任务', 'created_at': '2026-11-17T18:00:00+00:00',
                'items': [{'index': 0, 'number': '+15550100001', 'device': 'phone-a',
                           'status': 'sent_verified', 'text': 'Hello',
                           'last_send_at': '2026-11-17T18:01:00+00:00'}]})
            write_json(Path(root) / 'workspace' / 'replies' / 'reply.json', {
                'id': 'reply', 'device': 'phone-b', 'phone_number': '+15550100001',
                'status': 'failed', 'text': 'Ping', 'created': '2026-11-18T09:00:00'})
            result = lookup(root, '+1 555 010 0001')
            self.assertEqual(result['send_summary'],
                             {'total': 2, 'sent': 1, 'failed': 1, 'uncertain': 0, 'other': 0})
            self.assertEqual({row['source'] for row in result['sends']}, {'task', 'manual'})

    def test_other_numbers_are_excluded(self):
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Path(root) / 'diagnostics'
            write_json(diagnostics / 'wall-reading.json',
                       wall('phone-a', '+15550100001', '+15550100001',
                            '2026-11-17T18:00:00',
                            [{'side': 'incoming', 'text': 'For one', 'time': '17:00',
                              'date': '11-17', 'date_source': 'ui_separator'}]))
            write_json(diagnostics / 'other-reading.json',
                       wall('phone-a', '+15550100002', '+15550100002',
                            '2026-11-17T18:00:00',
                            [{'side': 'incoming', 'text': 'For two', 'time': '17:00',
                              'date': '11-17', 'date_source': 'ui_separator'}]))
            result = lookup(root, '5550100001')
            self.assertEqual(result['conversations'][0]['message_count'], 1)
            self.assertEqual(result['conversations'][0]['messages'][0]['text'], 'For one')

    def test_message_ledger_adds_bubbles_missing_from_wall_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Path(root) / 'diagnostics'
            write_json(diagnostics / 'wall-reading.json',
                       wall('phone-a', '+15550100001', '+15550100001',
                            '2026-11-17T18:00:00',
                            [{'side': 'outgoing', 'text': 'First', 'time': '18:00',
                              'date': '11-17', 'date_source': 'ui_separator'}]))
            write_json(Path(root) / 'workspace' / 'message-ledger' / 'ledger.json', {
                'device': 'phone-a', 'contact': '+15550100001',
                'conversation_id': 'wall-reading', 'updated': '2026-11-17T18:05:00+00:00',
                'messages': [
                    {'side': 'outgoing', 'text': 'First', 'time': '18:00', 'date': '11-17',
                     'message_id': 'ui:first'},
                    {'side': 'incoming', 'text': 'Second', 'time': '18:04', 'date': '11-17',
                     'message_id': 'ui:second'},
                ]})
            result = lookup(root, '5550100001')
            conversation = result['conversations'][0]
            self.assertEqual(conversation['message_count'], 2)
            self.assertEqual([m['text'] for m in conversation['messages']], ['First', 'Second'])

    def test_message_ledger_alone_can_answer_a_number(self):
        with tempfile.TemporaryDirectory() as root:
            write_json(Path(root) / 'workspace' / 'message-ledger' / 'ledger.json', {
                'device': 'phone-b', 'contact': '+15550100003',
                'updated': '2026-11-17T18:05:00+00:00',
                'messages': [{'side': 'incoming', 'text': 'Only ledger', 'time': '18:04',
                              'date': '11-17', 'message_id': 'ui:only'}]})
            result = lookup(root, '5550100003')
            self.assertEqual(len(result['conversations']), 1)
            self.assertEqual(result['conversations'][0]['messages'][0]['text'], 'Only ledger')

    def test_rejects_incomplete_number(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                lookup(root, '123')


if __name__ == '__main__':
    unittest.main()
