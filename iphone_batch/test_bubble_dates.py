import unittest
from datetime import date

from bubble_records import (anchor_saved_messages, date_separator, parse_bubbles,
                            relative_date)


CONTACT = '+14059212584'


class RelativeDateAnchorTests(unittest.TestCase):
    def test_relative_label_without_anchor_keeps_legacy_shape(self):
        separator = date_separator('Today 10:26')
        self.assertEqual(separator['date'], None)
        self.assertEqual(separator['date_precision'], 'relative-label')
        self.assertEqual(separator['date_label'], 'Today 10:26')

    def test_today_anchors_to_capture_date(self):
        separator = date_separator('Today 10:26', anchor_date=date(2026, 11, 26))
        self.assertEqual(separator['date'], '2026-11-26')
        self.assertEqual(separator['date_year'], 2026)
        self.assertEqual(separator['date_anchor'], 'capture')
        self.assertEqual(separator['date_label'], 'Today 10:26')
        self.assertEqual(separator['date_precision'], 'relative-label')

    def test_chinese_today_yesterday_and_day_before(self):
        self.assertEqual(relative_date('今天 10:26', date(2026, 11, 26)), date(2026, 11, 26))
        self.assertEqual(relative_date('昨天 18:45', date(2026, 11, 23)), date(2026, 11, 22))
        self.assertEqual(relative_date('前天 09:00', date(2026, 11, 23)), date(2026, 11, 21))

    def test_english_yesterday(self):
        self.assertEqual(relative_date('Yesterday 18:45', date(2026, 11, 23)), date(2026, 11, 22))

    def test_weekday_resolves_to_this_week(self):
        # 2026-11-28 is a Saturday; Thursday is two days earlier.
        self.assertEqual(relative_date('Thursday 11:55', date(2026, 11, 28)), date(2026, 11, 26))
        self.assertEqual(relative_date('Friday 21:05', date(2026, 11, 28)), date(2026, 11, 27))
        self.assertEqual(relative_date('Sunday 08:00', date(2026, 11, 28)), date(2026, 11, 22))

    def test_same_weekday_means_one_week_earlier(self):
        # iOS never labels the anchor day with a weekday name.
        self.assertEqual(relative_date('Saturday 08:00', date(2026, 11, 28)), date(2026, 11, 21))

    def test_chinese_weekday(self):
        self.assertEqual(relative_date('周四 11:55', date(2026, 11, 28)), date(2026, 11, 26))
        self.assertEqual(relative_date('周五 21:05', date(2026, 11, 28)), date(2026, 11, 27))

    def test_absolute_labels_are_untouched(self):
        self.assertEqual(date_separator('November 26, 2026')['date'], '2026-11-26')
        self.assertEqual(date_separator('11月26日')['date'], '11-26')
        self.assertIsNone(relative_date('November 26, 2026', date(2026, 11, 28)))

    def test_non_separator_returns_none(self):
        self.assertIsNone(date_separator('Your Text Message, Hi, 10:26', anchor_date=date(2026, 11, 26)))

    def test_parse_bubbles_anchors_messages(self):
        records = [{'caption': 'Today 10:26'},
                   {'caption': CONTACT + ', And you are?, 10:39'},
                   {'caption': 'Thursday 11:55'},
                   {'caption': CONTACT + ', Nobody, 11:55'}]
        messages, _ = parse_bubbles(records, CONTACT, anchor_date=date(2026, 11, 28))
        self.assertEqual([m['text'] for m in messages], ['And you are?', 'Nobody'])
        self.assertEqual([m['date'] for m in messages], ['2026-11-28', '2026-11-26'])


class SavedMessageBackfillTests(unittest.TestCase):
    def message(self, text, time, label):
        return {'side': 'outgoing', 'text': text, 'time': time,
                'date': None, 'date_label': label, 'date_year': None,
                'date_source': 'ui_separator', 'date_precision': 'relative-label'}

    def test_created_date_anchors_relative_labels(self):
        messages = [self.message('A', '10:26', 'Today 10:26'),
                    self.message('B', '18:05', 'Today 18:05')]
        rows = anchor_saved_messages(messages, '2026-11-26T18:05:40')
        self.assertEqual([m['date'] for m in rows], ['2026-11-26', '2026-11-26'])
        self.assertEqual(rows[0]['date_anchor'], 'backfill')
        # The original list is not mutated.
        self.assertIsNone(messages[0]['date'])

    def test_stale_today_group_is_clamped_to_following_date(self):
        # Device 6, +1 (405) 921-2584: the top two bubbles kept "Today 10:26"
        # from a Nov 26 capture while the following bubbles already rolled to
        # "Thursday 11:55"/"Thursday 18:05" in the Nov 28 record.
        messages = [self.message('Sent', '10:26', 'Today 10:26'),
                    self.message('Reply', '10:39', 'Today 10:26'),
                    self.message('Nobody', '11:55', 'Thursday 11:55'),
                    self.message('Who?', '18:52', 'Thursday 18:05')]
        rows = anchor_saved_messages(messages, '2026-11-28T08:49:52')
        self.assertEqual([m['date'] for m in rows],
                         ['2026-11-26', '2026-11-26', '2026-11-26', '2026-11-26'])

    def test_chronological_yesterday_then_today_is_not_clamped(self):
        messages = [self.message('Old', '18:45', 'Yesterday 18:45'),
                    self.message('New', '08:47', 'Today 08:47')]
        rows = anchor_saved_messages(messages, '2026-11-23T18:44:15')
        self.assertEqual([m['date'] for m in rows], ['2026-11-22', '2026-11-23'])

    def test_reverse_record_keeps_newest_group_first(self):
        messages = [self.message('New', '08:47', 'Today 08:47'),
                    self.message('Old', '18:45', 'Yesterday 18:45')]
        rows = anchor_saved_messages(messages, '2026-11-23T18:44:15')
        self.assertEqual([m['date'] for m in rows], ['2026-11-23', '2026-11-22'])

    def test_absolute_dates_are_kept(self):
        messages = [{'side': 'outgoing', 'text': 'A', 'time': '10:26', 'date': '2026-11-26',
                     'date_label': 'November 26, 2026', 'date_year': 2026,
                     'date_source': 'ui_separator', 'date_precision': 'day'}]
        rows = anchor_saved_messages(messages, '2026-11-28T08:49:52')
        self.assertEqual(rows[0]['date'], '2026-11-26')

    def test_missing_created_leaves_messages_untouched(self):
        messages = [self.message('A', '10:26', 'Today 10:26')]
        rows = anchor_saved_messages(messages, None)
        self.assertIsNone(rows[0]['date'])


if __name__ == '__main__':
    unittest.main()
