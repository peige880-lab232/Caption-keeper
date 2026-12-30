"""Windows Graphics Capture for one explicit top-level window. No desktop fallback."""
from __future__ import annotations

import ctypes as ct
import os
import sys
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

user = ct.WinDLL("user32", use_last_error=True)
EnumProc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user.EnumWindows.argtypes = (EnumProc, wt.LPARAM)
user.EnumWindows.restype = wt.BOOL
for _func in (user.IsWindow, user.IsWindowVisible, user.IsIconic):
    _func.argtypes = (wt.HWND,)
    _func.restype = wt.BOOL
user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
user.GetWindowThreadProcessId.restype = wt.DWORD
user.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
user.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
user.GetWindowTextLengthW.argtypes = (wt.HWND,)
user.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
user.GetClientRect.restype = wt.BOOL
user.GetAncestor.argtypes = (wt.HWND, wt.UINT)
user.GetAncestor.restype = wt.HWND
user.GetForegroundWindow.restype = wt.HWND


class FlashInfo(ct.Structure):
    _fields_ = [("cbSize", wt.UINT), ("hwnd", wt.HWND), ("dwFlags", wt.DWORD),
                ("uCount", wt.UINT), ("dwTimeout", wt.DWORD)]


def flash_taskbar(widget_id):
    """Signal once per status transition without moving input focus."""
    hwnd = user.GetAncestor(widget_id, 2)
    if hwnd and hwnd != user.GetForegroundWindow():
        info = FlashInfo(ct.sizeof(FlashInfo), hwnd, 2, 3, 0)
        user.FlashWindowEx(ct.byref(info))


def enable_dpi_awareness():
    try:
        user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))  # per-monitor v2
    except AttributeError:
        user.SetProcessDPIAware()


def identity(hwnd):
    pid = wt.DWORD()
    tid = user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    name = ct.create_unicode_buffer(256)
    user.GetClassNameW(hwnd, name, len(name))
    return pid.value, tid, name.value


@dataclass(frozen=True)
class Target:
    hwnd: int
    owner: tuple[int, int, str]
    title: str

    def client_size(self):
        rect = wt.RECT()
        if not user.GetClientRect(self.hwnd, ct.byref(rect)):
            raise RuntimeError("無法讀取來源視窗尺寸，請重新選取視窗。")
        return rect.right - rect.left, rect.bottom - rect.top

    def check(self):
        if not user.IsWindow(self.hwnd) or identity(self.hwnd) != self.owner:
            raise RuntimeError("來源視窗已關閉或更換。請重新選取字幕視窗。")
        if user.IsIconic(self.hwnd) or not user.IsWindowVisible(self.hwnd):
            return "來源已最小化或隱藏。還原該視窗後會繼續。"
        return ""


def windows():
    found = []

    @EnumProc
    def collect(hwnd, _):
        if user.IsWindowVisible(hwnd) and user.GetWindowTextLengthW(hwnd):
            owner = identity(hwnd)
            if owner[0] and owner[0] != os.getpid() and owner[2] not in ("Progman", "Shell_TrayWnd"):
                title = ct.create_unicode_buffer(512)
                user.GetWindowTextW(hwnd, title, len(title))
                if title.value.strip():
                    found.append(Target(hwnd, owner, title.value.strip()))
        return True

    if not user.EnumWindows(collect, 0):
        raise ct.WinError(ct.get_last_error())
    return sorted(found, key=lambda w: not any(
        word in w.title.casefold() for word in ("teams", "字幕", "caption")
    ))


@dataclass(frozen=True)
class Selection:
    target: Target
    size: tuple[int, int]
    box: tuple[int, int, int, int]
    client_size: tuple[int, int]


def capture_type():
    # Local installation can isolate the extra wheel in _vendor. Source
    # checkouts use requirements.txt in their own Python environment.
    vendor = str(Path(__file__).resolve().parent / "_vendor")
    if os.path.isdir(vendor) and vendor not in sys.path:
        sys.path.insert(0, vendor)
    try:
        from windows_capture import WindowsCapture
    except (ImportError, OSError) as exc:
        raise RuntimeError("無法載入背景擷取套件，請安裝 requirements.txt。也可手動改用螢幕區域。") from exc
    return WindowsCapture


class WindowSource:
    """Own one WGC session. A preview and a recording each use a fresh session."""

    def __init__(self, target: Target, selection: Selection | None = None):
        self.target = target
        self.selection = selection
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._ready = threading.Event()
        self._latest = None
        self._wrong_size = False
        self._resume_needed = False
        self._failure = ""
        self._control = None
        self._capture = None

    def __enter__(self):
        reason = self.target.check()
        if reason:
            raise RuntimeError(reason)
        if self.selection:
            left, top, right, bottom = self.selection.box
            width, height = self.selection.size
            if (self.selection.target != self.target or not 0 <= left < right <= width
                    or not 0 <= top < bottom <= height):
                raise ValueError("字幕選取範圍無效，請重新框選。")
        self._start()
        return self

    def _start(self):
        engine = capture_type()
        # The minimum interval property isn't available on older Windows.
        settings = {"minimum_update_interval": 200} if sys.getwindowsversion().build >= 26100 else {}
        capture = engine(window_hwnd=self.target.hwnd, cursor_capture=False, **settings)
        self._capture = capture

        @capture.event
        def on_frame_arrived(frame, capture_control):
            try:
                self._publish(frame)
            except Exception as exc:
                self._failure = f"無法讀取視窗畫面。{exc}"
                self._ready.set()
                capture_control.stop()

        @capture.event
        def on_closed():
            self._closed.set()
            self._ready.set()

        try:
            self._control = capture.start_free_threaded()
        except BaseException:
            self._release()
            raise

    def _publish(self, frame):
        # Native pixels are valid during the callback only. Retain at most
        # the latest crop. Frame coordinates include the non-client area.
        with self._lock:
            if (self._closed.is_set() or user.IsIconic(self.target.hwnd)
                    or not user.IsWindowVisible(self.target.hwnd)):
                return
            if self.selection and (frame.width, frame.height) != self.selection.size:
                self._wrong_size = True
                self._latest = None
            else:
                pixels = frame.frame_buffer
                if self.selection:
                    x1, y1, x2, y2 = self.selection.box
                    pixels = pixels[y1:y2, x1:x2]
                self._latest = pixels.copy()
                self._wrong_size = False
            self._ready.set()

    def status(self):
        if self._failure:
            raise RuntimeError(self._failure)
        if self._closed.is_set() or self._control.is_finished():
            raise RuntimeError("來源視窗已關閉或擷取中斷。請重新選取字幕視窗。")
        reason = self.target.check()
        resized = not reason and self.selection and self.target.client_size() != self.selection.client_size
        if reason or resized:
            self._resume_needed = True
            with self._lock:
                self._latest = None
            return reason or "視窗尺寸已變更。請還原原尺寸，或停止後重新框選。"
        if self._resume_needed:
            # WGC may not supply another frame when restoring a static window
            # or recreating a frame pool. Request a new initial frame.
            self._release()
            self._closed.clear()
            self._ready.clear()
            self._resume_needed = self._wrong_size = False
            if self.target.check():
                raise RuntimeError("無法恢復擷取。請還原視窗並重新框選。")
            self._start()
        if self._wrong_size:
            return "擷取畫面尺寸已變更，請停止後重新框選。"
        return ""

    def take(self):
        with self._lock:
            pixels, self._latest = self._latest, None
            self._ready.clear()
        if pixels is None:
            return None
        h, w = pixels.shape[:2]
        return Image.frombytes("RGB", (w, h), pixels.tobytes(), "raw", "BGRX")

    def preview(self, cancel, timeout=7):
        deadline = time.monotonic() + timeout
        while not cancel.is_set():
            self._ready.wait(0.1)
            reason = self.status()
            if reason:
                raise RuntimeError(reason)
            image = self.take()
            if image is not None:
                return image
            if time.monotonic() >= deadline:
                raise RuntimeError("未收到預覽畫面。請還原來源視窗，確認允許擷取後再試。")
        return None

    def _release(self):
        self._closed.set()
        if self._capture is None:
            return
        try:
            if self._control is not None:
                self._control.stop()
        finally:
            self._control = None
            self._capture.frame_handler = self._capture.closed_handler = None
            self._capture = None
            self._latest = None

    def __exit__(self, *args):
        self._release()
