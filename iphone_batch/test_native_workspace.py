# -*- coding: utf-8 -*-
"""Tests for footer-first SMS list page recognition."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from native_workspace import compose_toolbar, list_page


def rows(captions):
    return [{'caption': value, 'platform_identifier': str(index)}
            for index, value in enumerate(captions)]


class ListPageToolbarTests(unittest.TestCase):
    def test_toolbar_only_returns_footer_records_when_recognized(self):
        phone = Mock(base='http://phone')
        with patch('native_workspace.compose_toolbar',
                   new=AsyncMock(return_value=rows(['Compose, Button']))), \
                patch('native_workspace.raw_page') as raw:
            result = asyncio.run(list_page(None, phone, toolbar_only=True))
        raw.assert_not_called()
        self.assertEqual(result[0]['caption'], 'Compose, Button')

    def test_toolbar_only_raises_snapshot_error_instead_of_header_fallback(self):
        phone = Mock(base='http://phone')
        with patch('native_workspace.compose_toolbar', new=AsyncMock(return_value=None)), \
                patch('native_workspace.raw_page',
                      new=AsyncMock(return_value=rows(['Some Row']))) as raw, \
                patch('native_workspace.read_message_footer', new=AsyncMock(return_value={
                    'page_type': 'unknown',
                    'raw_elements': [{'caption': 'X, Button', 'platform_identifier': 'x'}]})):
            with self.assertRaisesRegex(ValueError, '未确认短信列表底部工具条'):
                asyncio.run(list_page(None, phone, toolbar_only=True))
        raw.assert_called_once()
        raw.assert_called_once_with(None)

    def test_toolbar_only_backs_out_of_conversation_before_giving_up(self):
        phone = Mock(base='http://phone')
        conversation = rows(['Messages, Show Conversation Details, Button', 'Message'])
        with patch('native_workspace.compose_toolbar', new=AsyncMock(return_value=None)), \
                patch('native_workspace.raw_page',
                      new=AsyncMock(return_value=conversation)), \
                patch('native_workspace.read_message_footer', new=AsyncMock(return_value={
                    'page_type': 'conversation',
                    'raw_elements': [{'caption': '+, Button', 'platform_identifier': 'p'}]})):
            with self.assertRaisesRegex(ValueError, r'\+'):
                asyncio.run(list_page(None, phone, toolbar_only=True))
        self.assertGreater(phone.request.call_count, 0)

    def test_compose_toolbar_retries_until_recognized(self):
        def footer_sequence():
            yield {'page_type': 'unknown', 'compose_available': False,
                   'scan_seconds': .1, 'raw_elements': []}
            yield {'page_type': 'conversation', 'compose_available': False,
                   'scan_seconds': .1, 'raw_elements': []}
            yield {'page_type': 'message_list', 'compose_available': True, 'scan_seconds': .1,
                   'raw_elements': [{'caption': 'Compose, Button', 'platform_identifier': 'c'}]}
        sequence = iter(footer_sequence())
        with patch('native_workspace.read_message_footer',
                   new=AsyncMock(side_effect=lambda service: next(sequence))):
            records = asyncio.run(compose_toolbar(None))
        self.assertEqual(records.reason, 'compose_toolbar_verified')

    def test_compose_toolbar_locks_sms_audit_target_when_footer_reads_nothing(self):
        empty = {'page_type': 'unknown', 'compose_available': False,
                 'scan_seconds': .1, 'raw_elements': []}
        good = {'page_type': 'message_list', 'compose_available': True, 'scan_seconds': .1,
                'raw_elements': [{'caption': 'Compose, Button', 'platform_identifier': 'c'}]}

        def footer_sequence():
            yield empty
            yield empty
            yield empty
            yield good
        sequence = iter(footer_sequence())
        with patch('native_workspace.read_message_footer',
                   new=AsyncMock(side_effect=lambda service: next(sequence))), \
                patch('native_foreground.lock_sms_audit_target',
                      new=AsyncMock(return_value=True)) as lock:
            records = asyncio.run(compose_toolbar(None))
        lock.assert_awaited_once()
        self.assertEqual(records.reason, 'compose_toolbar_verified')

    def test_compose_toolbar_keeps_unknown_caption_snapshot_without_locking(self):
        unknown = {'page_type': 'unknown', 'compose_available': False, 'scan_seconds': .1,
                   'raw_elements': [{'caption': 'X, Button', 'platform_identifier': 'x'}]}
        with patch('native_workspace.read_message_footer',
                   new=AsyncMock(return_value=unknown)), \
                patch('native_foreground.lock_sms_audit_target',
                      new=AsyncMock(return_value=True)) as lock:
            records = asyncio.run(compose_toolbar(None))
        lock.assert_not_awaited()
        self.assertIsNone(records)


if __name__ == "__main__":
    unittest.main()
