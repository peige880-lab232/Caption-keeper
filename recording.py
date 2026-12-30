"""Single worker for local OCR and incremental, atomic transcript file updates."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic

from PIL import Image

from captions import Transcript, recognize
from window_source import Selection, WindowSource


def new_session(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("teams-captions_%Y-%m-%d_%H%M%S")
    suffix = 0
    while True:
        name = stem if not suffix else f"{stem}_{suffix:02}"
        suffix += 1
        path = folder / (name + ".md")
        if path.with_suffix(".json").exists():
            continue
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            continue
        save(path, [])
        return path


def save(path, entries):
    lines = ["# Teams 即時字幕紀錄", ""]
    for entry in entries:
        lines.extend([f"**{entry['speaker']}**", entry["text"], ""])
    for dest, text in (
        (path, "\n".join(lines) + "\n"),
        (path.with_suffix(".json"), json.dumps(entries, ensure_ascii=False, indent=2)),
    ):
        temp = dest.with_suffix(dest.suffix + ".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(dest)


def trim_area(area, trim):
    if isinstance(area, Selection):
        left, top, right, bottom = area.box
        trim = min(max(0, trim), max(0, right - left - 80))
        return Selection(area.target, area.size, (left + trim, top, right, bottom), area.client_size)
    trim = min(max(0, trim), max(0, area["width"] - 80))
    return {**area, "left": area["left"] + trim, "width": area["width"] - trim}


class ScreenSource:
    def __init__(self, screen, region):
        self.screen, self.region = screen, region

    def status(self):
        return ""

    def take(self):
        frame = self.screen.grab(self.region)
        return Image.frombytes("RGB", frame.size, frame.rgb)


@contextmanager
def open_source(area):
    if isinstance(area, Selection):
        with WindowSource(area.target, area) as window:
            yield window
    else:
        import mss
        with mss.mss() as screen:
            yield ScreenSource(screen, area)


class Recorder:
    def __init__(self, events):
        self.events = events
        self.ocr = None

    def run(self, area, interval, path, stop):
        try:
            if self.ocr is None:
                from rapidocr_onnxruntime import RapidOCR
                self.ocr = RapidOCR()
            if not stop.is_set():
                with open_source(area) as source:
                    self._loop(source, interval, path, stop, isinstance(area, Selection))
        except Exception as exc:
            self.events.put(("failure", str(exc)))
        finally:
            self.events.put(("done", path))

    def _loop(self, source, interval, path, stop, background):
        transcript = Transcript()
        previous_pixels = None
        next_sample = 0
        last_change = monotonic()
        status = None
        mode = "背景視窗" if background else "螢幕區域"

        def report(kind, message):
            nonlocal status
            if status != (kind, message):
                status = (kind, message)
                self.events.put(("status", status))

        while not stop.is_set():
            now = monotonic()
            pause = source.status()
            if pause:
                report("warning", "已暫停　" + pause)
                previous_pixels = None
                next_sample = 0
                last_change = now
            else:
                if now >= next_sample:
                    image = source.take()
                    if image is not None:
                        next_sample = now + interval
                        pixels = image.tobytes()
                        if previous_pixels != pixels:
                            previous_pixels = pixels
                            lines = recognize(self.ocr, image)
                            if stop.is_set():
                                return
                            if source.status():
                                continue
                            if transcript.add_frame(lines):
                                save(path, transcript.entries)
                                self.events.put(("entries", list(transcript.entries)))
                                last_change = monotonic()
                    else:
                        next_sample = now + 0.2

                if now - last_change >= 30:
                    report("warning", "30 秒未辨識到新字幕，可能是會議暫停發言。請確認來源仍在更新。")
                elif previous_pixels is None:
                    report("normal", f"{mode}　等待來源畫面…")
                else:
                    report("active", f"記錄中　{mode}　·　{len(transcript.entries)} 則字幕")
            stop.wait(0.20)
