"""Screen capture of the Master Duel window. Never opens the game process."""
import ctypes
import threading
from ctypes import wintypes as w
from pathlib import Path

import cv2
import numpy as np
from PIL import ImageGrab

from . import vision
from .i18n import tr

TITLE = "masterduel"
INTERVAL = 0.4
_user = ctypes.windll.user32
_user.FindWindowW.argtypes, _user.FindWindowW.restype = [w.LPCWSTR, w.LPCWSTR], w.HWND
_user.GetForegroundWindow.restype = w.HWND
_user.IsIconic.argtypes = [w.HWND]
_user.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
_user.ClientToScreen.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        pass  # already set


def find_window():
    return _user.FindWindowW(None, TITLE)


def is_front(hwnd):
    return _user.GetForegroundWindow() == hwnd


def focus_game():
    """Brings the game to the front. Works because the user just clicked in our window."""
    hwnd = find_window()
    if hwnd:
        if _user.IsIconic(hwnd):
            _user.ShowWindow(w.HWND(hwnd), 9)
        _user.SetForegroundWindow(w.HWND(hwnd))


def client_box():
    """Client area on screen: x, y, width, height."""
    hwnd, rect, origin = find_window(), w.RECT(), w.POINT(0, 0)
    _user.GetClientRect(hwnd, ctypes.byref(rect))
    _user.ClientToScreen(hwnd, ctypes.byref(origin))
    return origin.x, origin.y, max(rect.right, 1), max(rect.bottom, 1)


def grab():
    """Returns (client image or None, status)."""
    hwnd = find_window()
    if not hwnd:
        return None, "no_window"
    if _user.IsIconic(hwnd):
        return None, "minimized"
    if not is_front(hwnd):
        return None, "paused"
    x, y, width, height = client_box()
    if width < 640:
        return None, "too_small"
    img = np.asarray(ImageGrab.grab((x, y, x + width, y + height), all_screens=True).convert("RGB"))
    return img[:, :, ::-1].copy(), "ok"


def load_screenshot(path):
    """Loads a saved shot of the client area or of the whole window (title bar included)."""
    img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(tr("无法读取图片：{0}", path))
    h, width = img.shape[:2]
    if abs(width / h - 16 / 9) > 0.01:
        client_h = round((width - 2) * 9 / 16)
        img = img[h - client_h - 1:h - 1, 1:width - 1]
    return img


class Recorder(threading.Thread):
    """Feeds frames to on_frame(img) until stopped. Status is polled by the UI."""

    def __init__(self, on_frame, source=None, auto=False, job=None, visitor=None):
        super().__init__(daemon=True)
        self.on_frame, self.source, self.auto = on_frame, source, auto
        self.job = job  # job(grab, wait, set_status) -> final status, instead of recording
        self.visitor = visitor  # visitor(grab, mouse, wait) -> visit, to click cards while scrolling
        self.status, self.error = "starting", ""
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join(10)

    def run(self):
        try:
            if self.job:
                self.status = self.job(grab, self._halt.wait, lambda s: setattr(self, "status", s))
                if self.status != "stopped":
                    ctypes.windll.user32.MessageBeep(0x40)
            elif self.source:
                for path in sorted(Path(self.source).glob("[0-9]*.png")):
                    if self._halt.is_set():
                        break
                    self.status = "ok"
                    self.on_frame(vision.normalise(load_screenshot(path)))
                self.status = "done"
            elif self.auto:
                self._auto()
            else:
                self._live()
        except Exception as e:  # shown in the UI; a silent dead recorder would lose cards
            self.status, self.error = "error", str(e)

    def _auto(self):
        from .autoscroll import AutoScroller, WindowsMouse
        from .check import StopCheck
        set_status = lambda s: setattr(self, "status", s)
        mouse = WindowsMouse()
        visit = self.visitor and self.visitor(grab, mouse, self._halt.wait)
        try:
            result = AutoScroller(grab, mouse, self.on_frame, self._halt.wait, set_status, visit=visit).run()
        except StopCheck as e:
            result = str(e)
        self.status = result
        if result != "stopped":
            ctypes.windll.user32.MessageBeep(0x40)

    def _live(self):
        previous = None
        while not self._halt.wait(INTERVAL):
            img, self.status = grab()
            if img is None:
                continue
            try:
                img = vision.normalise(img)
            except ValueError as e:
                self.status, self.error = "bad_shape", str(e)
                continue
            self.error = ""
            small = cv2.resize(img[vision.TOP:vision.BOTTOM, 880:1236], (90, 115)).astype(np.int16)
            if previous is not None and np.abs(small - previous).mean() < 1.5:
                continue
            previous = small
            self.on_frame(img)
