"""Optional automatic scrolling of the card list.

The only input ever sent is the mouse wheel, plus moving the pointer onto the list.
No keys. Clicks only select cards in the list, to read their details (see check.py). Nothing is
sent unless the game is in front, uncovered, and the pointer is over the card list, so moving the mouse away or switching windows pauses it.
"""
import ctypes
import time
from ctypes import wintypes as w

import cv2
import numpy as np

from . import capture, vision
from .i18n import tr

LIST_BOX = (876, vision.TOP, 1240, vision.BOTTOM)  # client area at 1280x720
POINTER = (1056, 440)  # between two columns, so no card is hovered
ROWS_PER_STEP = 2
MAX_NOTCHES = 12
SETTLE, SETTLE_MAX = 0.12, 2.5
LOADING_MAX = 2.0
END_TRIES = 4
REWIND_NOTCHES, TOP_TRIES = 20, 3
LOST_TRIES = 15
PAST_SCREENS = 5  # screens in a row without any wanted rarity


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Input(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("mi", _MouseInput)]  # mouse is the largest member of the union


_user = ctypes.WinDLL("user32", use_last_error=True)
_user.SendInput.argtypes, _user.SendInput.restype = [w.UINT, ctypes.POINTER(_Input), ctypes.c_int], w.UINT
_user.WindowFromPoint.argtypes, _user.WindowFromPoint.restype = [w.POINT], w.HWND
_user.GetAncestor.argtypes, _user.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
_user.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
_user.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]


def send_mouse(flags, data=0):
    event = _Input(0, _MouseInput(0, 0, data & 0xFFFFFFFF, flags, 0, 0))
    if _user.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input)) != 1:
        raise OSError(tr("SendInput 失败（{0}）", ctypes.get_last_error()))


class WindowsMouse:
    """Pointer and wheel, in 1280x720 client coordinates."""
    WHEEL = 0x0800

    def _to_screen(self, point):
        x, y, width, height = capture.client_box()
        return w.POINT(round(x + point[0] * width / vision.W), round(y + point[1] * height / vision.H))

    def position(self):
        p = w.POINT()
        _user.GetCursorPos(ctypes.byref(p))
        x, y, width, height = capture.client_box()
        return (p.x - x) * vision.W / width, (p.y - y) * vision.H / height

    def place(self, point):
        p = self._to_screen(point)
        _user.SetCursorPos(p.x, p.y)

    def on_game(self):
        """True when the game is in front and nothing covers it at the pointer."""
        hwnd, p = capture.find_window(), w.POINT()
        _user.GetCursorPos(ctypes.byref(p))
        return bool(hwnd) and capture.is_front(hwnd) and _user.GetAncestor(_user.WindowFromPoint(p), 2) == hwnd

    def click(self, point):
        """Left click, refused anywhere outside the card list. Returns False when refused."""
        if not (LIST_BOX[0] <= point[0] <= LIST_BOX[2] and LIST_BOX[1] <= point[1] <= LIST_BOX[3]):
            return False
        self.place(point)
        time.sleep(0.04)
        x, y = self.position()
        if abs(x - point[0]) > 4 or abs(y - point[1]) > 4 or not self.on_game():
            return False
        send_mouse(0x0002)
        time.sleep(0.04)
        send_mouse(0x0004)
        return True

    def wheel(self, notches):
        """Negative scrolls down. Rechecks before every notch."""
        for _ in range(abs(notches)):
            if not self.on_game():
                return
            send_mouse(self.WHEEL, 120 if notches > 0 else -120)
            time.sleep(0.03)


def _small(img):
    return cv2.resize(img[vision.TOP:vision.BOTTOM, 880:1236], (90, 115)).astype(np.int16)


def _same(a, b):
    return a is not None and b is not None and np.abs(a - b).mean() < 1.5


class AutoScroller:
    """Goes to the top of the list, then reads a screen, scrolls once that screen is placed, and
    stops at the end.

    on_frame(img) -> {"rows", "placed", "pos", "loading"}
    """

    def __init__(self, grab, mouse, on_frame, wait, set_status, clock=time.monotonic, visit=None):
        self.grab, self.mouse, self.on_frame = grab, mouse, on_frame
        self.wait, self.set_status, self.clock = wait, set_status, clock  # wait(s) -> True to stop
        self.visit = visit  # visit(tiles) -> False when interrupted; runs before each scroll
        self.notches = 1

    def _view(self):
        """A settled image, or None when paused."""
        previous, start = None, self.clock()
        while True:
            img, status = self.grab()
            if img is None:
                self.set_status(status)
                return None
            img = vision.normalise(img)
            small = _small(img)
            if _same(previous, small) or self.clock() - start > SETTLE_MAX:
                return img
            previous = small
            if self.wait(SETTLE):
                return None

    def _pointer_on_list(self):
        x, y = self.mouse.position()
        return LIST_BOX[0] <= x <= LIST_BOX[2] and LIST_BOX[1] <= y <= LIST_BOX[3]

    def _hindrance(self):
        """(status, pause) while the wheel must not be sent, or None."""
        if not self._pointer_on_list():
            return "auto_hold", 0.3
        if not self.mouse.on_game():
            return "covered", 0.5
        return None

    def _rewind(self, img, small):
        """One step towards the top of the list. True once scrolling up changes nothing any more."""
        if self.top_loading and vision.still_loading(img) and self.clock() < self.top_loading + LOADING_MAX:
            self.wait(0.25)  # screens full of unloaded cards look alike
            return False
        self.top_loading = None
        if _same(self.above, small):
            self.top_tries += 1
            if self.top_tries >= TOP_TRIES:
                return True
        else:
            self.top_tries = 0
        self.above = small
        self.mouse.wheel(1 if self.top_tries else REWIND_NOTCHES)
        self.top_loading = self.clock()
        return False

    def run(self):
        """Returns "finished", "past", "no_move", "stuck", or "stopped"."""
        placed_pointer = moved = at_top = False
        self.above, self.top_tries, self.top_loading = None, 0, None
        before = last_pos = None
        still = lost = past = 0
        while not self.wait(0.05):
            img = self._view()
            if img is None:  # paused: take the pointer again after coming back
                placed_pointer, before, still = False, None, 0
                if self.wait(0.4):
                    break
                continue
            if not placed_pointer:
                self.set_status("auto_ready")
                if self.wait(1.0):
                    break
                if self.grab()[0] is None:
                    continue
                self.mouse.place(POINTER)
                placed_pointer = True
                continue

            small = _small(img)
            if not at_top:
                hindrance = self._hindrance() if vision.find_rows(img) else ("no_list", 0.5)
                if hindrance:
                    self.set_status(hindrance[0])
                    self.top_tries = 0
                    if self.wait(hindrance[1]):
                        break
                    continue
                self.set_status("rewind")
                at_top = self._rewind(img, small)
                continue

            if before is not None:
                if _same(before, small):
                    still += 1
                    if still >= END_TRIES:
                        return "finished" if moved else "no_move"
                else:
                    still, moved = 0, True

            info = self.on_frame(img)
            deadline = self.clock() + LOADING_MAX
            while info["loading"] and self.clock() < deadline:
                if self.wait(0.25):
                    return "stopped"
                img = self._view()
                if img is None:
                    break
                info = self.on_frame(img)
            if img is None:
                continue
            small = _small(img)

            if not info["rows"]:
                self.set_status("no_list")
                before = None
                if self.wait(0.5):
                    break
                continue
            hindrance = self._hindrance()
            if hindrance:
                self.set_status(hindrance[0])
                before = None
                if self.wait(hindrance[1]):
                    break
                continue

            self.set_status("auto")
            if not info["placed"]:
                lost += 1
                if lost > LOST_TRIES:
                    return "stuck"
                self.notches = 1
                before = last_pos = None
                self.mouse.wheel(1)
                continue
            lost = 0
            if last_pos is not None and not still:
                step = info["pos"] - last_pos
                if step > ROWS_PER_STEP:
                    self.notches = max(1, self.notches * ROWS_PER_STEP // step)
                elif step < ROWS_PER_STEP:
                    self.notches = min(MAX_NOTCHES, self.notches + 1)
            if self.visit:
                if not self.visit(info["tiles"], still > 0):  # the last scroll moved nothing: likely the end
                    before = None
                    if self.wait(0.3):
                        break
                    continue
                if self.wait(0.15):
                    break
                img = self._view()
                if img is None:
                    continue
                small = _small(img)
            past = 0 if info.get("wanted", True) else past + 1
            if past >= PAST_SCREENS:
                return "past"
            last_pos, before = info["pos"], small
            self.mouse.wheel(-self.notches)
        return "stopped"
