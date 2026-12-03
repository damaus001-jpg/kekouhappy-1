import json
import tempfile
import unittest
from pathlib import Path

from device_marks import DeviceMarks, _clean_label


class DeviceMarksTests(unittest.TestCase):
    def test_empty_snapshot_creates_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            marks = DeviceMarks(root)
            self.assertEqual(marks.snapshot(), {'version': 1, 'labels': {}, 'followups': {}})
            self.assertFalse(Path(root, 'workspace', 'device-marks.json').exists())

    def test_replace_roundtrip_and_cleaning(self):
        with tempfile.TemporaryDirectory() as root:
            marks = DeviceMarks(root)
            saved = marks.replace({'labels': {'udid-1': {'number': ' 01 ', 'pending_im': True,
                                                          'pending_card': False, 'junk': 'dropped'}},
                                   'followups': {'udid-1': {'phone:+123': {'followup': True}}},
                                   'unknown': 'ignored'})
            self.assertEqual(saved['labels']['udid-1'], {'number': '01', 'pending_im': True, 'pending_card': False})
            self.assertEqual(saved['followups']['udid-1'], {'phone:+123': {'followup': True}})
            self.assertEqual(marks.snapshot(), saved)

    def test_replace_rejects_malformed_body(self):
        with tempfile.TemporaryDirectory() as root:
            marks = DeviceMarks(root)
            with self.assertRaises(ValueError):
                marks.replace([])
            with self.assertRaises(ValueError):
                marks.replace({'labels': [1, 2], 'followups': {}})

    def test_labels_and_followups_are_independent(self):
        with tempfile.TemporaryDirectory() as root:
            marks = DeviceMarks(root)
            marks.replace({'labels': {'a': {'pending_im': True}}})
            marks.replace({'followups': {'a': {'k': {'followup': True}}}})
            snapshot = marks.snapshot()
            self.assertEqual(snapshot['labels'], {})
            self.assertEqual(snapshot['followups'], {'a': {'k': {'followup': True}}})

    def test_clean_label_filters_fields(self):
        self.assertIsNone(_clean_label('not-a-dict'))
        self.assertIsNone(_clean_label({'number': '   ', 'pending_im': 'yes'}))
        self.assertEqual(_clean_label({'number': 'a' * 20, 'followup': True}),
                         {'number': 'a' * 16, 'followup': True})

    def test_legacy_remark_followup_is_preserved(self):
        self.assertEqual(_clean_label({'remark': '待跟进'}), {'followup': True})
        self.assertEqual(_clean_label({'number': '03', 'remark': '待跟进'}),
                         {'number': '03', 'followup': True})


if __name__ == '__main__':
    unittest.main()
