import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import recording
from pickers import map_box
from window_source import Selection, Target, WindowSource


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(172, (12, 19, "Class"), "Same title")
        self.selection = Selection(self.target, (200, 100), (10, 10, 180, 90), (198, 70))

    def test_reverse_drag_clamps_and_rescales(self):
        self.assertEqual(map_box((420, 240), (-1, 12), (400, 250), (800, 500)),
                         (0, 24, 800, 480))

    def test_trim_does_not_mutate_selection(self):
        shifted = recording.trim_area(self.selection, 52)
        self.assertEqual(shifted.box, (62, 10, 180, 90))
        self.assertEqual(shifted.client_size, (198, 70))
        self.assertEqual(self.selection.box[0], 10)
        region = {"width": 130, "height": 30, "left": -200, "top": 15}
        self.assertEqual(recording.trim_area(region, 52)["left"], -150)
        self.assertEqual(region["left"], -200)

    @patch("window_source.identity", return_value=(777, 19, "Class"))
    @patch("window_source.user")
    def test_changed_owner_rejected(self, user, identity):
        user.IsWindow.return_value = True
        with self.assertRaises(RuntimeError):
            self.target.check()

    @patch("mss.mss")
    @patch("window_source.capture_type", side_effect=RuntimeError("no capture"))
    @patch.object(Target, "check", return_value="")
    def test_failure_never_grabs_desktop(self, check, capture, screen):
        with self.assertRaisesRegex(RuntimeError, "no capture"):
            with recording.open_source(self.selection):
                self.fail("unexpected fallback")
        screen.assert_not_called()

    @patch("mss.mss")
    def test_screen_path(self, screen):
        area = {"left": 100, "top": 30, "width": 80, "height": 25}
        grab = screen.return_value.__enter__.return_value.grab
        grab.return_value = SimpleNamespace(size=(80, 25), rgb=bytes([7, 55, 30])*2000)
        with recording.open_source(area) as source:
            self.assertEqual(source.take().getpixel((79, 24)), (7, 55, 30))
        grab.assert_called_once_with(area)

    @patch("window_source.user")
    def test_cropped_bgra_is_owned_and_only_latest_is_used(self, user):
        user.IsIconic.return_value = False
        user.IsWindowVisible.return_value = True
        window = WindowSource(self.target, self.selection)
        pixels = np.zeros((100, 200, 4), dtype=np.uint8)
        frame = SimpleNamespace(width=200, height=100, frame_buffer=pixels)
        window._publish(frame)
        pixels[10:90, 10:180, 2] = 221
        window._publish(frame)
        pixels.fill(55)
        image = window.take()
        self.assertEqual(image.size, (170, 80))
        self.assertEqual(image.getpixel((0, 0)), (221, 0, 0))
        self.assertIsNone(window.take())
        frame.width = 201
        window._publish(frame)
        self.assertIsNone(window.take())
        user.IsIconic.return_value = True
        frame.width = 200
        window._publish(frame)
        self.assertIsNone(window.take())

    def test_output_collisions_and_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = recording.new_session(Path(tmp))
            rows = [{"speaker":"Test User", "text":"測試。"}]
            recording.save(first, rows)
            second = recording.new_session(Path(tmp))
            self.assertNotEqual(first, second)
            self.assertEqual(json.loads(first.with_suffix(".json").read_text(encoding="utf-8")), rows)
            self.assertIn("測試。", first.read_text(encoding="utf-8"))

    @patch("recording.monotonic", side_effect=[0, 0, 31, 35, 35])
    @patch("recording.recognize", return_value=["Test User", "Check again."])
    @patch("recording.save")
    def test_stale_message_and_resume(self, save, recognize, clock):
        source = Mock()
        source.status.return_value = ""
        source.take.side_effect = [None, None, Image.new("RGB", (90, 40))]
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, False, True]
        events = queue.Queue()
        recording.Recorder(events)._loop(source, 1, "dummy.md", stop, True)
        self.assertEqual([v[0] for k, v in events.queue if k == "status"],
                         ["normal", "warning", "active"])
        save.assert_called_once()

    @patch("recording.open_source", side_effect=RuntimeError("missing target"))
    def test_error_then_done(self, source):
        events = queue.Queue()
        recorder = recording.Recorder(events)
        recorder.ocr = Mock()
        recorder.run(self.selection, 2, "dummy.md", threading.Event())
        self.assertEqual(list(events.queue), [("failure", "missing target"), ("done", "dummy.md")])


if __name__ == "__main__":
    unittest.main()
