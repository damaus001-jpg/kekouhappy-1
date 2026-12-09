import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, AsyncMock, MagicMock, call, patch

import native_workspace
from native_conversation import NativeConversation


class SmsCampaignNativeSendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task_id = "a" * 32
        self.path = (self.root / "workspace" / "sms-tasks" / self.task_id / "items" / "00000.json")
        self.path.parent.mkdir(parents=True)
        self.record = {"version": 1, "task_id": self.task_id, "index": 0,
                       "device": "phone-a", "number": "+15550000001",
                       "text": "Hello", "status": "ready"}
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        self.selected = {"phone_number": "+15550000001", "messages": [],
                         "raw_elements": [
                             {"caption": "+15550000001, Show Conversation Details, Button"},
                             {"caption": "Message"}]}
        self.prepared_page = [{"caption": "+15550000001, Show Conversation Details, Button"},
                              {"caption": "Message, Hello"}, {"caption": "Send, Button"}]
        self.after = {"phone_number": "+15550000001",
                      "messages": [{"side": "outgoing", "text": "Hello"}],
                      "raw_elements": [{"caption": "Your Message, Hello"}]}
        self.phone = MagicMock()
        self.phone.chord = AsyncMock()
        self.phone.paste = AsyncMock()
        self.phone.keys = AsyncMock()
        self.taps = []
        self.keys = []
    async def execute(self, *, selected=None, after=None, fail_send=False, pages=None, real_recipient=False):
        opening = AsyncMock(return_value=(selected or self.selected)["raw_elements"])
        raw_page = AsyncMock(return_value=self.prepared_page, side_effect=pages)
        reading = AsyncMock(side_effect=[ValueError("当前会话未读到可确认的消息，未发送"), after or self.after])
        async def tap(_phone, point):
            self.taps.append(point)
            if point == {"x": 0.8, "y": 0.9}:
                state = json.loads(self.path.read_text(encoding="utf-8"))
                self.assertEqual(state["status"], "send_requested")
        async def keys(usages):
            self.keys.append(usages)
            if usages == [0x28] and (not real_recipient or self.keys.count([0x28]) == 3):
                state = json.loads(self.path.read_text(encoding='utf-8'))
                self.assertEqual(state['status'], 'send_requested')
                self.assertIsNotNone(state.get('send_requested_at'))
                if fail_send:
                    raise ConnectionError('lost Enter acknowledgement')
        self.phone.keys.side_effect = keys
        with patch.object(native_workspace, "ROOT", self.root), \
             patch.object(native_workspace, "NativeConversation", return_value=self.phone), \
             patch.object(native_workspace, "raw_page", new=raw_page), \
             patch.object(native_workspace, "enter_compose_recipient",
                          new=native_workspace.enter_compose_recipient if real_recipient else opening), \
             patch.object(native_workspace, "input_point", return_value={"x": 0.4, "y": 0.9}), \
             patch.object(native_workspace, "send_point", return_value={"x": 0.8, "y": 0.9}), \
             patch.object(native_workspace, "tap", new=AsyncMock(side_effect=tap)), \
             patch.object(native_workspace, "read", new=reading), \
             patch.object(native_workspace, "list_page", new=AsyncMock()) as returned, \
             patch.object(native_workspace, "recover_campaign_list", new=AsyncMock()), \
             patch.object(native_workspace.asyncio, "sleep", new=AsyncMock()):
            service = object()
            result = await native_workspace.send_task_unit(
                service, SimpleNamespace(device="phone-a", base="fixture"), self.path)
        if not real_recipient:
            opening.assert_awaited_once_with(service, self.phone, "+15550000001", verify_selection=True, progress=ANY)
        self.assertEqual(returned.await_args_list,
                         [call(service, self.phone, toolbar_only=True)] * (2 if real_recipient else 1))
        return result

    async def test_exact_recipient_body_and_durable_marker_precede_single_send_enter(self):
        result = await self.execute()
        self.assertEqual(result["status"], "sent_verified")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["status"], "sent_verified")
        self.assertEqual(self.taps, [])
        self.assertEqual(self.keys, [[0x28], []])
        self.assertEqual([call.args[0] for call in self.phone.paste.await_args_list], ["Hello"])

    async def test_recipient_mismatch_stops_before_message_or_send(self):
        wrong = {**self.selected, "raw_elements": [
            {"caption": "+15550000002, Show Conversation Details, Button"},
            {"caption": "Message"}]}
        with self.assertRaisesRegex(ValueError, "完全匹配"):
            await self.execute(selected=wrong)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["status"], "ready")
        self.assertEqual(self.taps, [])
        self.phone.paste.assert_not_awaited()

    async def test_missing_receipt_stays_uncertain_after_one_send_enter(self):
        missing_receipt = {"phone_number": "+15550000001", "messages": [],
                           "raw_elements": [{"caption": "Send, Button"}]}
        with self.assertRaisesRegex(RuntimeError, "发送结果未确认"):
            await self.execute(after=missing_receipt)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["status"], "send_requested")
        self.assertEqual(self.keys, [[0x28], []])

    async def test_failed_enter_ack_releases_once_and_preserves_uncertain_marker(self):
        with self.assertRaises(ConnectionError):
            await self.execute(fail_send=True)
        self.assertEqual(self.keys, [[0x28], []])
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['status'], 'send_requested')
        self.assertEqual(self.taps, [])

    async def test_recipient_and_body_confirmations_are_saved_without_input_values(self):
        self.phone.paste.side_effect = NativeConversation.paste.__get__(self.phone)
        blank = [{"caption": "To:"}, {"caption": "Message"},
                 {"caption": "New Message, Show Conversation Details, Button"}]
        typed = [{"caption": "To:, +15550000001"}]
        await self.execute(real_recipient=True, pages=[blank, typed, self.selected['raw_elements'], self.prepared_page])
        diagnostics = json.loads(self.path.read_text(encoding='utf-8'))['paste_diagnostics']
        for field in ('recipient', 'body'):
            self.assertEqual(diagnostics[field]['outcome'], 'confirmed')
            self.assertEqual(diagnostics[field]['clipboard']['outcome'], 'acknowledged')
            self.assertEqual(diagnostics[field]['shortcut']['outcome'], 'acknowledged')
        self.assertNotIn(self.record['number'], json.dumps(diagnostics))
        self.assertNotIn(self.record['text'], json.dumps(diagnostics))

    async def test_body_clipboard_failure_is_distinct_from_unconfirmed_input(self):
        self.phone.paste.side_effect = NativeConversation.paste.__get__(self.phone)
        self.phone.request.side_effect = TimeoutError('clipboard timeout')
        with self.assertRaises(TimeoutError):
            await self.execute()
        record = json.loads(self.path.read_text(encoding='utf-8'))
        body = record['paste_diagnostics']['body']
        self.assertEqual(body['outcome'], 'failed')
        self.assertEqual(body['clipboard']['error_type'], 'TimeoutError')
        self.assertNotIn('shortcut', body)
        self.assertEqual(record['status'], 'ready')

    async def test_recipient_paste_acknowledged_but_input_not_confirmed(self):
        self.phone.paste.side_effect = NativeConversation.paste.__get__(self.phone)
        blank = [{"caption": "To:"}, {"caption": "Message"},
                 {"caption": "New Message, Show Conversation Details, Button"}]
        with self.assertRaisesRegex(ValueError, '输入的完整号码未确认'):
            await self.execute(real_recipient=True, pages=[blank] * 5)
        diagnostics = json.loads(self.path.read_text(encoding='utf-8'))['paste_diagnostics']
        self.assertEqual(diagnostics['recipient']['shortcut']['outcome'], 'acknowledged')
        self.assertEqual(diagnostics['recipient']['outcome'], 'not_confirmed')
        self.assertEqual(diagnostics['body']['outcome'], 'not_attempted')
        record = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(record['list_recovery']['outcome'], 'verified')

    async def test_body_paste_confirmed_even_if_send_button_is_unavailable(self):
        self.phone.paste.side_effect = NativeConversation.paste.__get__(self.phone)
        with self.assertRaisesRegex(ValueError, '正文和收件号码未确认'):
            await self.execute(pages=[self.prepared_page[:-1]] * 4)
        record = json.loads(self.path.read_text(encoding='utf-8'))
        body = record['paste_diagnostics']['body']
        self.assertEqual(body['outcome'], 'confirmed')
        self.assertFalse(body['verification']['page_verified'])
        self.assertEqual(record['status'], 'ready')
        self.assertEqual(self.keys, [])


if __name__ == "__main__":
    unittest.main()
