import unittest
from unittest.mock import Mock

from PIL import Image

from captions import Transcript, recognize


class RecognitionTests(unittest.TestCase):
    def test_split_line_reads_left_to_right(self):
        engine = Mock(return_value=([
            [[[60, 8], [98, 8], [98, 30], [60, 30]], "more details.", 0.99],
            [[[5, 11], [58, 11], [58, 32], [5, 32]], "Read", 0.99],
        ], None))
        self.assertEqual(recognize(engine, Image.new("RGB", (110, 50))), ["Read", "more details."])

    def test_filters_controls_and_noise_without_losing_numbers(self):
        engine = Mock(return_value=([
            [[], "移至目前", 1.0],
            [[], "08:03", 1.0],
            [[], "???", 0.99],
            [[], "bad row", 0.45],
            [[], "WeCan  confirm performance and understanding.", 0.99],
            [[], "今日，2026-01-01，測試為 95%。", 0.95],
        ], None))
        result = recognize(engine, Image.new("RGB", (120, 30)))
        self.assertEqual(result, ["We Can confirm performance and understanding.", "今日，2026-01-01，測試為 95%。"])
        self.assertFalse(engine.call_args.kwargs["use_cls"])
        self.assertEqual(engine.call_args.args[0].size, (360, 90))

    def test_empty_frame(self):
        self.assertEqual(recognize(Mock(return_value=(None, None)), Image.new("RGB", (80, 40))), [])


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        self.log = Transcript()

    def test_repeat_and_extension(self):
        self.assertTrue(self.log.add_frame(["Test User", "We should"]))
        self.assertFalse(self.log.add_frame(["TestUser", "We should"]))
        self.assertTrue(self.log.add_frame(["TestUser", "We should finish", "the design today."]))
        self.assertFalse(self.log.add_frame(["Test User", "We should finish"]))
        self.assertFalse(self.log.add_frame([]))
        self.assertEqual(self.log.entries, [{"speaker": "Test User", "text": "We should finish the design today."}])

    def test_later_spacing_wins(self):
        self.log.add_frame(["Test User", "Iwillcheckagain"])
        self.assertTrue(self.log.add_frame(["TestUser I will check again."]))
        self.assertFalse(self.log.add_frame(["Test User", "Iwillcheckagain"]))
        self.assertEqual(self.log.entries[0]["text"], "I will check again.")

    def test_scroll_and_repeat(self):
        self.log.add_frame(["Test User", "Yes.", "Other User", "Please keep testing."])
        self.assertTrue(self.log.add_frame(["Please keep testing.", "Test User", "Yes."]))
        self.assertFalse(self.log.add_frame(["Other User", "Please keep testing.", "Test User", "Yes."]))
        self.assertEqual([e["speaker"] for e in self.log.entries], ["Test User", "Other User", "Test User"])

    def test_different_numbers_are_not_fuzzy_duplicates(self):
        self.log.add_frame(["Verify the value 1.2."])
        self.log.add_frame(["Verify the value 12."])
        self.log.add_frame(["Verify the value 120."])
        self.assertEqual(len(self.log.entries), 3)

    def test_label_at_bottom_waits_for_next_frame(self):
        self.assertFalse(self.log.add_frame(["Test User"]))
        self.assertTrue(self.log.add_frame(["Ready.", "Other User"]))
        self.assertTrue(self.log.add_frame(["Ready."]))
        self.assertEqual(self.log.entries, [
            {"speaker": "Test User", "text": "Ready."},
            {"speaker": "Other User", "text": "Ready."},
        ])

    def test_chinese(self):
        self.log.add_frame(["測試員", "收到"])
        self.assertEqual(self.log.entries, [{"speaker": "測試員", "text": "收到"}])


if __name__ == "__main__":
    unittest.main()
