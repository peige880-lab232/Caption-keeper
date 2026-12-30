"""Offline recognition and per-recording caption history for both capture modes."""

from __future__ import annotations

import re

from PIL import Image, ImageEnhance, ImageFilter, ImageOps


UNKNOWN = "未辨識說話者"
_PANEL_CONTROLS = {"移至目前", "移至最新", "跳到最新", "jump to latest", "go to current"}

# Only repair whole tokens. Matching short words inside arbitrary strings
# damages ordinary English (e.g. the "for" in "performance").
_JOINS = {
    "ithink": "i think", "youknow": "you know",
    "wecan": "we can", "wecould": "we could", "thenwecan": "then we can",
    "thatcouldbe": "that could be", "thatwouldbe": "that would be",
    "inthe": "in the", "ofthe": "of the", "tothe": "to the",
    "andthe": "and the", "fromthe": "from the", "withthe": "with the",
}


def _space_token(match: re.Match) -> str:
    token = match.group()
    phrase = _JOINS.get(token.lower())
    if not phrase or token.isupper():
        return token
    # Insert spaces without changing the original letters or casing.
    offset = 0
    parts = []
    for word in phrase.split():
        parts.append(token[offset:offset + len(word)])
        offset += len(word)
    return " ".join(parts)


def _reading_order(items):
    """Keep adjacent fragments of an upright caption in left-to-right order."""
    if not items or not all(len(item[0]) == 4 for item in items):
        return items
    boxes = []
    for item in items:
        x, y = zip(*item[0])
        boxes.append(((min(y) + max(y)) / 2, min(x), max(y) - min(y), item))
    result = []
    row = []
    for center, left, height, item in sorted(boxes, key=lambda b: b[0]):
        if row and center - row_center > 0.45 * max(height, row_height):
            result.extend(part for _, part in sorted(row, key=lambda b: b[0]))
            row.clear()
        if not row:
            row_center, row_height = center, height
        row.append((left, item))
    result.extend(part for _, part in sorted(row, key=lambda b: b[0]))
    return result


def recognize(ocr, image: Image.Image) -> list[str]:
    """Read upright on-screen text, keeping numbers, units and Chinese punctuation."""
    image = ImageOps.grayscale(image).resize((image.width * 3, image.height * 3))
    image = ImageOps.autocontrast(image, cutoff=1)
    image = ImageEnhance.Contrast(image).enhance(1.35)
    image = image.filter(ImageFilter.UnsharpMask(radius=1, percent=110, threshold=3))
    # Captions are always upright. The angle classifier can turn clipped lines
    # upside down while the panel is scrolling.
    result, _ = ocr(image, use_cls=False)
    lines = []
    for item in _reading_order(result or ()):
        text = " ".join(item[1].split())
        if not text or (len(item) >= 3 and item[2] < 0.62):
            continue
        if text.casefold() in _PANEL_CONTROLS or re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", text):
            continue
        if not any(ch.isalnum() for ch in text):
            continue
        noisy = sum(not (ch.isalnum() or ch.isspace() or ch in ".,?!'-:#%°，。？！：、") for ch in text)
        if noisy <= max(2, len(text) // 4):
            lines.append(re.sub(r"\b[A-Za-z]+\b", _space_token, text))
    return lines


def _speaker(line: str) -> str | None:
    if re.fullmatch(r"[\u3400-\u9fff·]{2,6}", line):
        return line
    label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", line)
    parts = re.split(r"[ '\u2019-]+", label)
    if (len(label) <= 42 and 2 <= len(parts) <= 6
            and all(p.isalpha() and p[0].isupper() for p in parts)):
        return label
    return None


def _key(text: str) -> str:
    # Ignore spacing and sentence punctuation, but distinguish 1.2 from 12.
    return re.sub(r"\s+|[?!，。！？]|(?<!\d)[.,]|[.,](?!\d)", "", text.casefold())


def _merge(old: str, new: str) -> str | None:
    """Prefer a fuller rendering of the same turn, preserving distinct claims."""
    a, b = _key(old), _key(new)
    if not a or not b:
        return old if old == new else None
    if a == b:
        def quality(s):
            return (s.count(" "), s.endswith((".", "!", "?", "。", "！", "？")))
        return new if quality(new) > quality(old) else old
    if b.startswith(a) and a[-1].isdigit() and b[len(a)].isdigit():
        return None
    if a.startswith(b) and b[-1].isdigit() and a[len(b)].isdigit():
        return None
    if b.startswith(a) and (len(a) >= 6 or new.casefold().startswith(old.casefold() + " ")):
        return new
    if len(b) >= 6 and (a.startswith(b) or a.endswith(b)):
        return old
    return None


class Transcript:
    """Reconcile the visible tail of consecutive frames, scoped to one meeting."""

    def __init__(self):
        self.entries: list[dict[str, str]] = []
        self._names: dict[str, str] = {}
        self._speaker = UNKNOWN
        self._pending = ""

    def _turns(self, lines: list[str]) -> list[dict[str, str]]:
        # A leading fragment may belong to a previous row that just scrolled
        # off-screen. Defer assigning the last speaker until overlap is checked.
        speaker = self._pending
        self._pending = ""
        turns = []
        content = []

        def emit():
            if content:
                turns.append({"speaker": speaker, "text": " ".join(content)})
                content.clear()

        for i, line in enumerate(lines):
            head, _, rest = line.partition(" ")
            label = self._names.get(head.casefold()) if rest else None
            if label:
                emit()
                speaker = label
                content.append(rest)
                continue
            label = _speaker(line)
            # Short Chinese replies can look like names. A new label needs
            # a content row beneath it.
            if label and (i + 1 < len(lines) or " " in label or label in self._names.values()):
                emit()
                speaker = label
                self._names[label.replace(" ", "").casefold()] = label
            else:
                content.append(line)
        if not content:
            self._pending = speaker
        emit()
        if speaker:
            self._speaker = speaker
        return turns

    def add_frame(self, lines: list[str]) -> bool:
        """Return True only if a save and preview refresh are needed."""
        previous = self._speaker
        turns = self._turns(lines)
        if not turns:
            return False
        # Look for the largest suffix of the previous frame still visible.
        # A reply repeated after another speaker is a new turn.
        overlap = min(len(self.entries), len(turns))
        while overlap:
            merged = []
            for old, new in zip(self.entries[-overlap:], turns):
                if new["speaker"] and old["speaker"] != new["speaker"]:
                    break
                text = _merge(old["text"], new["text"])
                if text is None:
                    break
                merged.append({"speaker": old["speaker"], "text": text})
            else:
                turns[:overlap] = merged
                break
            overlap -= 1
        if not turns[0]["speaker"]:
            turns[0]["speaker"] = previous
        start = len(self.entries) - overlap
        if self.entries[start:] == turns:
            return False
        self.entries[start:] = turns
        return True
