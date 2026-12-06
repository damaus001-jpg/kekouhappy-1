import asyncio
from types import SimpleNamespace
import unittest
from pathlib import Path
import tempfile
from threading import Event
from unittest.mock import patch, AsyncMock
from pymobiledevice3.services.accessibilityaudit import Direction
from native_foreground import probe_title, read_window, title_number, run_foreground
from bubble_records import parse_bubbles

NUMBER = '+12025550123'
HEADER = NUMBER + ', Show Conversation Details, Button'


class Inspector:
    def __init__(self, captions, silent=False):
        self.items = [SimpleNamespace(platform_identifier=str(i), caption=c) for i, c in enumerate(captions)]
        self._event_queue = asyncio.Queue()
        self.index, self.moves, self.monitoring, self.silent = 0, [], False, silent
    async def set_app_monitoring_enabled(self, value):
        self.monitoring = value
    async def set_monitored_event_type(self):
        pass
    def _extract_event_payload(self, data):
        return data
    async def move_focus(self, direction):
        self.moves.append(direction)
        if self.silent:
            return
        if direction == Direction.First:
            self.index = 0
        elif direction == Direction.Last:
            self.index = len(self.items) - 1
        elif direction == Direction.Previous:
            self.index = (self.index - 1) % len(self.items)
        else:
            self.index = (self.index + 1) % len(self.items)
        self._event_queue.put_nowait(('hostInspectorCurrentElementChanged:', self.items[self.index]))
    async def move_focus_next(self):
        await self.move_focus(Direction.Next)


class NativeForegroundTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_session_runs_actual_first_tail_with_same_text_bubbles(self):
        from foreground_ax_session import ForegroundAXSession
        session = ForegroundAXSession.__new__(ForegroundAXSession)
        session.audit = Inspector(['Back, Button', HEADER, 'Today 10:00',
                                   NUMBER+', Same, 10:00', NUMBER+', Same, 10:00',
                                   'add, Button','Message, iMessage','Record audio, Button'])
        finished = Event()
        result = await session._invoke('auto_first_tail', {'phone_number': NUMBER}, lambda: False, finished)
        self.assertTrue(result['bottom_confirmed'])
        self.assertEqual([row['text'] for row in result['messages']], ['Same', 'Same'])
        self.assertEqual(len({row['element_id'] for row in result['messages']}), 2)
        self.assertTrue(finished.is_set())

    async def test_first_tail_rejects_a_switch_during_the_bounded_read(self):
        from native_foreground import read_first_tail
        other_number = '+12025550124'
        with patch('native_foreground.confirmed_title', side_effect=[
                {'found': True, 'phone_number': NUMBER, 'contact': NUMBER},
                {'found': True, 'phone_number': other_number, 'contact': other_number}]), \
                patch('native_foreground.read_window', return_value={'messages': [{'text': 'Other'}]}), \
                patch('native_foreground.confirm_tail_bottom') as bottom:
            result = await read_first_tail(Inspector([HEADER]), {'phone_number': NUMBER})
        self.assertEqual(result, {'phone_number': other_number, 'changed': True})
        bottom.assert_not_called()

    async def test_first_tail_does_not_extend_from_a_different_same_text_bubble(self):
        from native_foreground import confirm_tail_bottom
        anchor = {'side': 'incoming', 'text': 'Same', 'time': '10:00', 'element_id': 'anchor'}
        wrong = {**anchor, 'element_id': 'different'}
        observed = {'messages': [anchor]}
        with patch('ax_bottom.reach_bottom', return_value={'confirmed': True, 'messages': [wrong, anchor]}):
            result = await confirm_tail_bottom(Inspector([HEADER]), {'phone_number': NUMBER},
                                               observed, verify_anchor=True)
        self.assertFalse(result['bottom_confirmed'])
        self.assertEqual(result['messages'], [anchor])

    async def test_sent_tail_confirms_empty_composer_and_returns_to_latest(self):
        from native_foreground import read_sent_tail
        service = Inspector(['Back, Button', HEADER, 'Text Message • SMS', 'Today 10:00',
                             NUMBER+', Earlier, 10:00','Your iMessage, Hello, 10:01',
                             'add, Button','Message, iMessage','Record audio, Button'])
        result = await read_sent_tail(service, {'phone_number': NUMBER})
        self.assertTrue(result['composer_empty'])
        self.assertTrue(result['bottom_confirmed'])
        self.assertEqual(result['messages'][-1]['text'],'Hello')
        self.assertEqual(service.items[service.index][0].caption if isinstance(service.items[service.index],list)
                         else service.items[service.index].caption, 'add, Button')
        self.assertFalse(service.monitoring)

    async def asyncSetUp(self):
        self.patches = [patch('native_foreground.deserialize_object', side_effect=lambda value: value),
                        patch('native_ui_scan.deserialize_object', side_effect=lambda value: value)]
        for mock in self.patches:
            mock.start()
            self.addCleanup(mock.stop)

    def test_only_actual_title_matches_english_and_chinese(self):
        self.assertEqual(title_number('+1 (202) 555-0123, Show Conversation Details, Button, Double tap for additional contact options'), NUMBER)
        self.assertEqual(title_number('+1 (202) 555-0123, 显示对话详细信息, 按钮'), NUMBER)
        self.assertIsNone(title_number('Call +12025550123, 10:00'))
        self.assertIsNone(title_number(HEADER + ', body text'))

    async def test_probe_never_walks_more_than_five_controls(self):
        service = Inspector(['Back, Button', 'Search, Text Field', 'Other, Button',
                             'More, Button', 'Another, Button', HEADER])
        result = await probe_title(service)
        self.assertFalse(result['found'])
        self.assertEqual(result['elements_checked'], 5)
        self.assertEqual(len(service.moves), 5)
        self.assertFalse(service.monitoring)

    async def test_title_in_fourth_or_fifth_position_is_identified(self):
        for index in (4, 5):
            with self.subTest(position=index):
                service = Inspector(['Back, Button']+['Other, Button']*(index-2)+[HEADER])
                result = await probe_title(service)
                self.assertTrue(result['found'])
                self.assertEqual(result['phone_number'], NUMBER)
                self.assertEqual(result['elements_checked'], index)
                self.assertEqual(len(service.moves), index)
                self.assertFalse(service.monitoring)

    async def test_manual_identification_uses_shared_english_and_chinese_title_probe(self):
        from native_workspace import identify_conversation
        for marker in ('Show Conversation Details, Button', '显示对话详细信息, 按钮'):
            with self.subTest(marker=marker):
                contact = '+1 (202) 555.0123'
                service = Inspector(['Back, Button', 'Other, Button', 'More, Button',
                                     'Another, Button', contact+', '+marker])
                with patch('native_workspace.scan') as scan:
                    result = await identify_conversation(service)
                self.assertEqual(result, {'contact': contact, 'phone_number': NUMBER})
                self.assertEqual(len(service.moves), 5)
                self.assertFalse(service.monitoring)
                scan.assert_not_called()

    async def test_manual_identification_rejects_body_numbers_and_sixth_title(self):
        from native_workspace import identify_conversation
        service = Inspector(['Back, Button', NUMBER+', Hello, 10:00',
                             'Other, Button', 'More, Button', 'Another, Button', HEADER])
        with self.assertRaisesRegex(ValueError, '未确认当前会话'):
            await identify_conversation(service)
        self.assertEqual(len(service.moves), 5)
        self.assertFalse(service.monitoring)

    async def test_each_element_gets_its_own_200ms_budget(self):
        service = Inspector(['Back, Button', 'Search, Text Field', HEADER])
        move = service.move_focus
        async def delayed_move(direction):
            await asyncio.sleep(.12)
            await move(direction)
        service.move_focus = delayed_move
        result = await probe_title(service)
        self.assertTrue(result['found'])
        self.assertEqual(result['phone_number'], NUMBER)
        self.assertEqual(result['elements_checked'], 3)
        self.assertFalse(service.monitoring)

    async def test_late_element_times_out_without_requesting_next(self):
        service = Inspector(['Back, Button', HEADER])
        move = service.move_focus
        async def delayed_move(direction):
            await move(direction)
            await asyncio.sleep(.3)
        service.move_focus = delayed_move
        result = await probe_title(service)
        self.assertFalse(result['found'])
        self.assertEqual(result['reason'], 'timeout')
        self.assertEqual(len(service.moves), 1)
        self.assertFalse(service.monitoring)

    async def test_missing_ack_does_not_advance_again(self):
        service = Inspector([HEADER], silent=True)
        result = await probe_title(service)
        self.assertEqual(result['reason'], 'timeout')
        self.assertEqual(len(service.moves), 1)
        self.assertFalse(service.monitoring)

    async def test_probe_recovery_restarts_from_bottom_when_first_and_next_are_silent(self):
        class StuckInspector(Inspector):
            async def move_focus(self, direction):
                if direction == Direction.Last:
                    self.silent = False
                await super().move_focus(direction)

        service = StuckInspector(['Back, Button', HEADER, 'Message, iMessage'], silent=True)
        first = await probe_title(service)
        self.assertEqual((first['reason'], first['elements_checked']), ('timeout', 0))
        self.assertEqual(service.moves, [Direction.First])

        recovered = await probe_title(service, recover_first=True)
        self.assertEqual(recovered['phone_number'], NUMBER)
        self.assertEqual(recovered['elements_checked'], 2)
        self.assertEqual(service.moves, [Direction.First, Direction.Last, Direction.First, Direction.Next])
        self.assertFalse(service.monitoring)

    async def test_probe_recovery_stops_after_absolute_moves_on_a_silent_phone(self):
        service = Inspector([HEADER], silent=True)
        result = await probe_title(service, recover_first=True)
        self.assertEqual((result['reason'], result['elements_checked']), ('timeout', 0))
        self.assertEqual(service.moves, [Direction.Last, Direction.First])
        self.assertFalse(service.monitoring)

    async def test_reverse_read_keeps_photos_duplicates_and_date(self):
        service = Inspector(['Back, Button', HEADER, 'Nov 15, 2026',
            NUMBER + ', Okay, 10:00', NUMBER + ', Okay, 10:00',
            NUMBER + ', Includes picture', 'Message, iMessage'])
        result = await read_window(service, {'phone_number': NUMBER})
        self.assertTrue(result['bounded_complete'])
        self.assertEqual(len(result['messages']), 3)
        self.assertEqual([m['text'] for m in result['messages'][:2]], ['Okay', 'Okay'])
        self.assertEqual(result['messages'][2]['kind'], 'attachment')
        self.assertEqual(result['messages'][0]['date'], '2026-11-15')
        self.assertEqual(result['history_complete'], False)

    async def test_phone_draft_aborts_message_read(self):
        service = Inspector(['Back, Button', HEADER, NUMBER + ', A, 10:00', 'Message, unsent draft'])
        result = await read_window(service, {'phone_number': NUMBER})
        self.assertTrue(result['input_active'])
        self.assertNotIn('messages', result)

    async def test_overlap_waits_for_reread_of_relative_date(self):
        from bubble_records import date_separator
        history = [dict(side='incoming', text=text, kind='text', time='10:00',
                        **date_separator('Today 10:00')) for text in ('A','B')]
        service = Inspector(['Back, Button', HEADER, 'Yesterday 10:00',
                             NUMBER+', A, 10:00', NUMBER+', B, 10:00', 'Message, iMessage'])
        result = await read_window(service, {'phone_number': NUMBER, 'history': history})
        self.assertEqual(result['stop_reason'], 'overlap')
        self.assertEqual([m.get('date_label') for m in result['messages']], ['Yesterday 10:00']*2)

    async def test_link_preview_message_label_does_not_stop_reverse_read(self):
        card = "Message, That's how I keep in touch with my family."
        service = Inspector(['Back, Button', HEADER,
            NUMBER + ', Before the link, 10:00', card, 'Image',
            'Signal Messenger: Speak Freely', 'signal.org',
            NUMBER + ', After the link, 10:01', 'add, Button',
            'Message, Text Message, SMS', 'Record audio, Button'])
        result = await read_window(service, {'phone_number': NUMBER})
        self.assertNotIn('input_active', result)
        self.assertEqual(result['stop_reason'], 'title')
        self.assertEqual([m['text'] for m in result['messages']],
                         ['Before the link', 'After the link'])
        self.assertEqual([r['caption'] for r in result['unclassified']], [card])
        self.assertEqual(result['source'], 'native-foreground')
        self.assertFalse(service.monitoring)

    async def test_send_button_still_pauses_after_empty_composer_label(self):
        service = Inspector(['Back, Button', HEADER, NUMBER + ', A, 10:00',
                             'Send, Button', 'Message, iMessage'])
        result = await read_window(service, {'phone_number': NUMBER})
        self.assertTrue(result['input_active'])
        self.assertNotIn('messages', result)

    def test_link_preview_summary_remains_unclassified(self):
        card = {'caption': 'Message, A link preview, 10:00', 'platform_identifier': 'card'}
        messages, unknown = parse_bubbles([card], NUMBER)
        self.assertEqual(messages, [])
        self.assertEqual(unknown, [card])

    async def test_formatted_title_matches_incoming_messages_and_send_fingerprint(self):
        from native_workspace import digest
        contact = '+1 (202) 555-0123'
        service = Inspector(['Back, Button', contact + ', Show Conversation Details, Button',
                             contact + ', Hello, 10:00', 'Message, iMessage'])
        result = await read_window(service, {'phone_number': NUMBER})
        self.assertEqual(result['messages'][0]['text'], 'Hello')
        self.assertEqual(result['source'], 'native-current')
        self.assertEqual(result['context_fingerprint'], digest(result['messages']))

    async def test_cancel_marker_releases_accessibility_monitoring(self):
        with tempfile.TemporaryDirectory() as directory:
            cancel = Path(directory)/'job.cancel'
            service = Inspector([HEADER], silent=True)
            task = asyncio.create_task(run_foreground(service, 'auto_probe', {'cancel_path': str(cancel)}))
            await asyncio.sleep(.03)
            cancel.touch()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(service.monitoring)

    async def test_status_bar_only_elements_report_status_bar(self):
        status = ('10:12 AM, Updates Frequently, Swipe down with three fingers to reveal notifications., '
                  'Swipe up with three fingers to reveal the control center, Double-tap to scroll to top')
        service = Inspector([status, 'Cellular, No signal, Swipe down with three fingers to reveal notifications.'] * 3)
        result = await probe_title(service)
        self.assertFalse(result['found'])
        self.assertEqual(result['reason'], 'status_bar')
        self.assertFalse(service.monitoring)

    async def test_status_bar_focus_locks_sms_target_and_retries(self):
        service = Inspector(['Back, Button', HEADER])
        with patch('native_foreground._probe_once', new=AsyncMock(side_effect=[
                {'found': False, 'reason': 'status_bar', 'elements_checked': 5},
                {'found': True, 'phone_number': NUMBER, 'contact': NUMBER, 'elements_checked': 2},
            ])), patch('native_foreground.lock_sms_audit_target', new=AsyncMock(return_value=True)) as lock:
            result = await probe_title(service)
        self.assertTrue(result['found'])
        self.assertEqual(result['phone_number'], NUMBER)
        lock.assert_awaited_once_with(service)

    async def test_status_bar_focus_without_lock_keeps_status_bar(self):
        service = Inspector(['Back, Button', HEADER])
        with patch('native_foreground._probe_once', new=AsyncMock(return_value={
                'found': False, 'reason': 'status_bar', 'elements_checked': 5,
            })), patch('native_foreground.lock_sms_audit_target', new=AsyncMock(return_value=False)) as lock:
            result = await probe_title(service)
        self.assertFalse(result['found'])
        self.assertEqual(result['reason'], 'status_bar')
        lock.assert_awaited_once_with(service)

    def test_recycled_ids_do_not_replace_distinct_message_occurrences(self):
        records = [{'caption': NUMBER + ', ' + text + ', 10:00', 'platform_identifier': 'reused'}
                   for text in ['A', 'B', 'A']]
        messages, _ = parse_bubbles(records, NUMBER)
        self.assertEqual([m['text'] for m in messages], ['A', 'B', 'A'])

    async def test_lock_sms_audit_target_uses_private_lockdown_attribute(self):
        from native_foreground import lock_sms_audit_target

        class FakeTrace:
            def __init__(self, payload):
                self.payload = payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *unused):
                return False

            async def get_pid_list(self):
                return self.payload

        service = SimpleNamespace(_lockdown='lockdown-object', _event_queue=asyncio.Queue())
        service._invoke = AsyncMock()
        payload = {'Payload': {'111': {'ProcessName': 'MobileSMS'},
                               '222': {'ProcessName': 'OtherProcess'}}}
        with patch('pymobiledevice3.services.os_trace.OsTraceService',
                   return_value=FakeTrace(payload)):
            result = await lock_sms_audit_target(service)
        self.assertTrue(result)
        service._invoke.assert_awaited_once_with('deviceSetAuditTargetPid:', 111, expects_reply=False)


if __name__ == '__main__':
    unittest.main()
