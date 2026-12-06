import tempfile
import unittest
from pathlib import Path

from foreground_reader import ForegroundReader
from native_workspace import digest
from workspace_service import WorkspaceService

NUMBER = '+12025550123'


def observation(texts, *, complete=True, stamp='full'):
    messages = [{'side': 'incoming', 'text': text, 'kind': 'text', 'time': '10:00'} for text in texts]
    return {'phone_number': NUMBER, 'contact': NUMBER, 'messages': messages,
            'context_fingerprint': digest(messages), 'fingerprint': stamp,
            'bounded_complete': complete, 'source': 'native-current',
            'unclassified': [] if complete else [{'reason': 'partial_image'}]}


class UnconfirmedReadingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = WorkspaceService(Path(self.temp.name))
        self.now = 100
        self.calls = []
        self.responses = []
        def native(device, action, base, options, cancelled):
            self.calls.append(action)
            return self.responses.pop(0)
        self.reader = ForegroundReader(self.service, lambda device: True, native=native, clock=lambda: self.now)
        self.body = {'client': 'test', 'generation': 1}
        self.old = ['Tail A', 'Tail B', 'Tail C']
        self.full = ['Older 1', 'Older 2', 'Older 3', 'Older 4', *self.old]
        self.service._save_visible_capture('one', NUMBER, {'phone_number': NUMBER, 'contact': NUMBER},
                                          observation(self.old), None)
        self.responses.append({'found': True, 'phone_number': NUMBER})
        self.reader.probe(self.body, 'one', 'base')

    def tick(self, value, advance=0):
        self.now += advance
        self.responses.append(value)
        return self.reader.tick(self.body, 'one', 'base')

    def first_tail_fallback(self):
        # 老会话首轮短尾读：窗口与历史不衔接时转完整读取，不改墙上数据。
        self.assertEqual(self.tick(observation(['Unrelated'], stamp='first-tail'))['phase'], 'waiting')

    def test_unconfirmed_long_read_stays_wall_aligned_without_overwriting_confirmed_history(self):
        # 用户于 2026-12-02 指定：阅读区与墙上气泡同源。未确认的长读取
        # 不再顶进阅读区，避免“阅读区 7 条、墙上 4 条”分裂。
        self.first_tail_fallback()
        observed = observation(self.full, complete=False)
        observed['reading_messages'] = observed['messages']
        result = self.tick(observed)
        self.assertEqual(result['phase'], 'unconfirmed')
        self.assertEqual([m['text'] for m in result['conversations'][0]['messages']], self.old)
        self.assertEqual(len(self.service.ledger.load('one', NUMBER)['messages']), 3)
        self.assertEqual(len(self.reader._records('one', NUMBER)[0]['messages']), len(self.old))

    def test_two_attempts_stop_unchanged_full_reads_even_when_tail_size_and_handles_change(self):
        self.first_tail_fallback()
        self.tick(observation(self.full, complete=False))
        result = self.tick(observation(self.old, stamp='short-backoff-tail'), advance=1)
        self.assertEqual(result['phase'], 'unconfirmed')
        self.assertEqual(self.reader.states['test'].attempts, 1)
        self.tick(observation(self.full, complete=False, stamp='second'), advance=10)
        for index in range(8):
            size = 3 if index % 2 else 6
            result = self.tick(observation(self.full[-size:], stamp='recycled-handle-' + str(index)), advance=6)
            self.assertEqual(result['phase'], 'unconfirmed')
        self.assertEqual(self.calls.count('auto_read'), 2)
        result = self.tick(observation([*self.old, 'New arrival'], stamp='new-occurrence'), advance=6)
        self.assertEqual(result['phase'], 'changed')
        self.tick(observation([*self.full, 'New arrival'], complete=False, stamp='new-full'), advance=6)
        self.assertEqual(self.calls.count('auto_read'), 3)

    def test_reentering_unconfirmed_conversation_reuses_saved_long_window(self):
        self.first_tail_fallback()
        self.tick(observation(self.full, complete=False))
        self.body = {'client': 'new-client', 'generation': 1}
        self.responses.append({'found': True, 'phone_number': NUMBER})
        result = self.reader.probe(self.body, 'one', 'base')
        # 同源后阅读区与墙一致：显示已确认的 3 条，未确认长窗口保留待补。
        self.assertEqual(len(result['conversations'][0]['messages']), len(self.old))
        self.tick(observation(self.old, stamp='new-session-handles'), advance=10)
        self.assertEqual(self.calls.count('auto_read'), 1)

    def test_latest_only_watch_does_not_restart_full_read_without_new_body(self):
        self.first_tail_fallback()
        self.tick(observation(self.full, complete=False))
        self.tick(observation(self.full, complete=False), advance=10)
        self.assertEqual(self.tick(observation(self.old[-1:]), advance=10)['phase'], 'unconfirmed')
        self.assertEqual(self.calls.count('auto_read'), 2)
        self.assertEqual(self.tick(observation(['New arrival']), advance=10)['phase'], 'changed')

    def surrounding_window(self, texts, *, read_mode='ax-two-pass', upper_stop='top_within_three'):
        capture = observation(texts)
        for message in capture['messages']:
            text = message['text']
            message.update(
                side='outgoing' if text in ('A', 'C') else 'incoming',
                time={'A': '9:58 AM', 'B': '10:00 AM', 'C': '10:01 AM', 'D': '10:03 AM'}.get(text, '9:00 AM'),
                element_id='element-' + text, date='2026-12-05',
                date_source='ui_separator', date_label='December 5, 2026',
            )
        capture.update(
            context_fingerprint=digest(capture['messages']), bottom_confirmed=True,
            read_mode=read_mode, stop_reason='bottom_confirmed',
            traversal={'rounds': [
                {'summary': {'direction': 'up', 'reason': upper_stop, 'unresolved_intervals': 0}},
                {'summary': {'direction': 'down', 'reason': 'bottom_confirmed', 'unresolved_intervals': 0}},
            ]},
        )
        return capture

    def reopen_surrounding_pending(self, old_texts=('B', 'C'), *, replaced_anchor=False):
        identity = {'phone_number': NUMBER, 'contact': NUMBER}
        old = self.surrounding_window(old_texts)
        self.service._save_visible_capture('one', NUMBER, identity, old, None)
        dated_elsewhere = self.surrounding_window(['A', 'B'])
        for message in dated_elsewhere['messages']:
            message['date'] = '2026-12-04'
        pending_full = self.surrounding_window(['A', 'B', 'C', 'D'])
        if replaced_anchor:
            pending_full['messages'][1]['element_id'] = 'new-element-B'
        for pending in (dated_elsewhere, self.surrounding_window(['A', 'B']),
                        pending_full):
            ledger = self.service.ledger.load('one', NUMBER)
            self.service._save_visible_capture('one', NUMBER, identity, pending, ledger,
                                               reason='Incomplete verification in the previous read')
        self.body = {'client': 'test', 'generation': self.body['generation'] + 1}
        self.responses.append({'found': True, 'phone_number': NUMBER})
        self.assertEqual(self.reader.probe(self.body, 'one', 'base')['phase'], 'identified')
        ledger = self.service.ledger.load('one', NUMBER)
        self.assertFalse(ledger['baseline_complete'])
        self.assertEqual(len(ledger['pending_windows']), 3)
        return ledger

    def test_reopen_verifies_and_saves_both_ends_of_short_incomplete_history(self):
        before = self.reopen_surrounding_pending()
        latest = self.surrounding_window(['A', 'B', 'C', 'D'])
        latest['messages'][1].update(date=None, date_label='Today')
        latest['context_fingerprint'] = digest(latest['messages'])
        result = self.tick(latest)
        self.assertEqual(self.calls[-1], 'auto_read')
        self.assertEqual(result['phase'], 'saved')
        after = self.service.ledger.load('one', NUMBER)
        archive = result['conversations'][0]['messages']
        for rows in (after['messages'], archive):
            self.assertEqual([message['text'] for message in rows], ['A', 'B', 'C', 'D'])
            self.assertEqual([message['sequence'] for message in rows], [1, 2, 3, 4])
            self.assertEqual([message['message_id'] for message in rows[1:3]],
                             [message['message_id'] for message in before['messages']])
            self.assertEqual(rows[1]['date'], '2026-12-05')
        self.assertTrue(after['overlap_confirmed'])
        self.assertEqual(after['pending_windows'], before['pending_windows'][:1])

    def test_surrounding_window_stays_pending_without_complete_boundary_and_anchor_evidence(self):
        early = self.surrounding_window(['A', 'B', 'C', 'D'], upper_stop='history_overlap_verified')
        short = self.surrounding_window(['A', 'B', 'C', 'D'], read_mode='ax-first-tail')
        conflicting = self.surrounding_window(['A', 'B', 'C', 'D'])
        conflicting['messages'][1]['date'] = '2026-12-04'
        for reason, capture in (('early stop', early), ('short read', short), ('conflicting date', conflicting)):
            with self.subTest(reason=reason):
                before = self.reopen_surrounding_pending()
                result = self.tick(capture)
                self.assertEqual(self.calls[-1], 'auto_read')
                self.assertEqual(result['phase'], 'unconfirmed')
                if reason != 'conflicting date':
                    self.assertNotIn('visible_window', result)
                after = self.service.ledger.load('one', NUMBER)
                self.assertEqual(after['messages'], before['messages'])
                self.assertEqual(after['pending_windows'][:-1], before['pending_windows'])
                self.assertEqual([m['text'] for m in result['conversations'][0]['messages']], ['B', 'C'])

    def test_single_saved_bubble_can_match_absolute_day_and_clock_without_stable_element_id(self):
        before = self.reopen_surrounding_pending(('B',), replaced_anchor=True)
        latest = self.surrounding_window(['A', 'B', 'C', 'D'])
        latest['messages'][1].update(element_id='new-element-B', time='10:00\u202fAM')
        latest['context_fingerprint'] = digest(latest['messages'])
        result = self.tick(latest)
        self.assertEqual(self.calls[-1], 'auto_read')
        self.assertEqual(result['phase'], 'saved')
        rows = result['conversations'][0]['messages']
        self.assertEqual([message['text'] for message in rows], ['A', 'B', 'C', 'D'])
        self.assertEqual(rows[1]['message_id'], before['messages'][0]['message_id'])

    def test_single_saved_bubble_remains_pending_with_element_id_and_clock_but_no_absolute_day(self):
        before = self.reopen_surrounding_pending(('B',))
        latest = self.surrounding_window(['A', 'B', 'C', 'D'])
        latest['messages'][1].update(date=None, date_label='Today')
        latest['context_fingerprint'] = digest(latest['messages'])
        result = self.tick(latest)
        self.assertEqual(self.calls[-1], 'auto_read')
        self.assertEqual(result['phase'], 'unconfirmed')
        rows = result['conversations'][0]['messages']
        self.assertEqual([message['message_id'] for message in rows], [before['messages'][0]['message_id']])
        self.assertEqual([message['text'] for message in rows], ['B'])
        visible = result['visible_window']
        self.assertEqual((visible['device'], visible['phone_number']), ('one', NUMBER))
        self.assertEqual([message['text'] for message in visible['messages']], ['A', 'B', 'C', 'D'])


if __name__ == '__main__':
    unittest.main()
