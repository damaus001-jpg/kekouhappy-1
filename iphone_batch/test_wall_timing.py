import json
import tempfile
import unittest
from pathlib import Path

import wall_timing
from wall_timing import WallTiming


class WallTimingTests(unittest.TestCase):
    def test_browser_outcome_records_timing_without_conversation_content(self):
        with tempfile.TemporaryDirectory() as root:
            timing = WallTiming(root)
            timing.record_presentation('one', {'attempt_id': 'attempt-1', 'outcome': 'presented',
                'elapsed_ms': 1432, 'source': 'progress', 'phone_number': '+12025550123', 'text': 'example'})
            timing.record_presentation('one', {'attempt_id': 'attempt-2', 'outcome': 'cancelled',
                'elapsed_ms': 475})
            first, second = [json.loads(line) for line in timing.path.read_text(encoding='utf-8').splitlines()]
            self.assertEqual((first['event'], first['attempt_id'], first['elapsed_ms'], first['source']),
                             ('browser_wall', 'attempt-1', 1432, 'progress'))
            self.assertNotIn('phone_number', first)
            self.assertNotIn('text', first)
            self.assertEqual(second['outcome'], 'cancelled')
            self.assertNotIn('source', second)

    def test_browser_outcome_rejects_unbounded_or_inconsistent_values(self):
        with tempfile.TemporaryDirectory() as root:
            timing = WallTiming(root)
            valid = {'attempt_id': 'attempt-1', 'outcome': 'presented', 'elapsed_ms': 100, 'source': 'saved'}
            for override in ({'elapsed_ms': True}, {'elapsed_ms': float('nan')}, {'elapsed_ms': 300_001},
                             {'attempt_id': 'bad id'}, {'outcome': 'unexpected'}, {'source': None},
                             {'outcome': 'cancelled'}):
                with self.subTest(override=override), self.assertRaises(ValueError):
                    timing.record_presentation('one', {**valid, **override})
            self.assertFalse(timing.path.exists())

    def test_record_appends_json_lines(self):
        with tempfile.TemporaryDirectory() as root:
            timing = WallTiming(root)
            timing.record(event='identify', device='one', seconds=0.5)
            timing.record(event='wall', device='one', read_seconds=1.2)
            path = Path(root, 'workspace', 'timings', 'wall-timing.jsonl')
            lines = path.read_text(encoding='utf-8').strip().splitlines()
            self.assertEqual(len(lines), 2)
            first = json.loads(lines[0])
            self.assertEqual(first['event'], 'identify')
            self.assertEqual(first['device'], 'one')
            self.assertEqual(first['seconds'], 0.5)
            self.assertIn('ts', first)
            self.assertIn('iso', first)

    def test_rotation_keeps_one_backup(self):
        with tempfile.TemporaryDirectory() as root:
            timing = WallTiming(root)
            original = wall_timing.MAX_BYTES
            wall_timing.MAX_BYTES = 128
            try:
                for index in range(5):
                    timing.record(event='wall', index=index, payload='x' * 40)
            finally:
                wall_timing.MAX_BYTES = original
            path = Path(root, 'workspace', 'timings', 'wall-timing.jsonl')
            backup = Path(root, 'workspace', 'timings', 'wall-timing.jsonl.1')
            self.assertTrue(path.exists())
            self.assertTrue(backup.exists())
            current_lines = len(path.read_text(encoding='utf-8').strip().splitlines())
            backup_lines = len(backup.read_text(encoding='utf-8').strip().splitlines())
            # 轮转保留当前文件与上一轮备份；更早的记录允许丢弃。
            self.assertGreaterEqual(current_lines, 1)
            self.assertGreaterEqual(backup_lines, 1)
            self.assertLessEqual(current_lines + backup_lines, 5)

    def test_record_failure_never_raises(self):
        with tempfile.TemporaryDirectory() as root:
            timing = WallTiming(root)
            (Path(root) / 'workspace').mkdir(parents=True)
            (Path(root) / 'workspace' / 'timings').write_text('not-a-directory', encoding='utf-8')
            timing.record(event='wall')  # must not raise
            self.assertTrue(True)


if __name__ == '__main__':
    unittest.main()
