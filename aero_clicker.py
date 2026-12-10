#!/usr/bin/env python3
"""
AeroClick: a glossy, bubbly, Frutiger Aero autoclicker + key holder.

Features
  * Mouse autoclicker: interval (h/m/s/ms), random jitter, L/M/R button,
    single/double click, run forever or N clicks, cursor or fixed position
    (with a 3-second "pick" countdown).
  * Key Hold: hold a keyboard key or mouse button down until stopped
    (AFK walking, mining, ...), or spam-press it on an interval.
  * Each action has its own global hotkey, in either Toggle mode
    (press to start/stop) or Hold mode (runs only while the hotkey is held).
  * Panic key stops everything. Start delay, always-on-top, minimize on start,
    window opacity, animated bubbles toggle. Settings autosave to JSON.

Requires:  pip install PySide6 pynput
"""
from __future__ import annotations

import copy
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QPropertyAnimation,
                            QRectF, Qt, QTimer, QUrl, Property, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient, QRegion)
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QApplication,
                               QButtonGroup, QFrame, QGraphicsDropShadowEffect,
                               QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QSizePolicy, QSlider, QSpinBox, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

try:
    from pynput import keyboard, mouse
    PYNPUT_ERROR = None
except Exception as exc:  # no display / unsupported platform (e.g. pure Wayland)
    keyboard = mouse = None
    PYNPUT_ERROR = str(exc)

APP_NAME = "AeroClick"
APP_VERSION = "1.4.1"
GITHUB_REPO = "heccfluffin/aero-autoclicker"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
CONFIG_PATH = Path.home() / ".aeroclick.json"
SHADOW = 14  # px of soft drop-shadow around the frameless window

DEFAULTS = {
    "click": {
        "h": 0, "m": 0, "s": 0, "ms": 100, "jitter": 0,
        "button": "left", "type": "single",
        "repeat": "forever", "count": 100,
        "pos": "cursor", "x": 0, "y": 0,
        "trigger": "toggle", "hotkey": "key:f6",
        "turbo": False, "turbo_cps": 5000,
    },
    "key": {
        "target": "key", "key": "char:w",
        "mode": "hold", "spam_ms": 50, "repeat": True,
        "trigger": "toggle", "hotkey": "key:f7",
    },
    "app": {
        "on_top": True, "bubbles": True, "delay_ms": 0,
        "panic": "key:f8", "minimize": False, "opacity": 100,
        "tray": True, "close_to_tray": True, "block_side": True,
        "tray_tip_shown": False, "autostart": False, "auto_update": True,
    },
}


def load_cfg() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    try:
        saved = json.loads(CONFIG_PATH.read_text("utf-8"))
        for section, values in saved.items():
            if section in cfg and isinstance(values, dict):
                for k, v in values.items():
                    if k in cfg[section] and type(v) is type(cfg[section][k]):
                        cfg[section][k] = v
    except Exception:
        pass
    return cfg


def save_cfg(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), "utf-8")
    except Exception:
        pass


def interval_seconds(c: dict) -> float:
    total = c["h"] * 3600 + c["m"] * 60 + c["s"] + c["ms"] / 1000
    return max(0.001, total)


# --------------------------------------------------------------------------
# key specs: a small serialisable string for every key ("key:f6", "char:w", "vk:96")
# --------------------------------------------------------------------------
NICE_NAMES = {
    "space": "Space", "enter": "Enter", "esc": "Esc", "tab": "Tab",
    "shift": "Shift", "shift_l": "L Shift", "shift_r": "R Shift",
    "ctrl": "Ctrl", "ctrl_l": "L Ctrl", "ctrl_r": "R Ctrl",
    "alt": "Alt", "alt_l": "L Alt", "alt_r": "R Alt", "alt_gr": "AltGr",
    "cmd": "Win", "cmd_l": "L Win", "cmd_r": "R Win",
    "caps_lock": "Caps Lock", "backspace": "Backspace", "delete": "Delete",
    "insert": "Insert", "home": "Home", "end": "End",
    "page_up": "Page Up", "page_down": "Page Down",
    "up": "↑", "down": "↓", "left": "←", "right": "→",
    "pause": "Pause", "scroll_lock": "Scroll Lock",
    "print_screen": "Print Scr", "num_lock": "Num Lock", "menu": "Menu",
}


_SPECIAL_BY_VK: dict = {}


def key_to_spec(key) -> str | None:
    if keyboard is None or key is None:
        return None
    if isinstance(key, keyboard.Key):
        return "key:" + key.name
    if isinstance(key, keyboard.KeyCode):
        if key.char and key.char.isprintable() and not key.char.isspace():
            return "char:" + key.char.lower()
        if key.vk is not None:
            if not _SPECIAL_BY_VK:  # map raw codes back to named keys (F6, Shift, ...)
                for k in keyboard.Key:
                    vk = getattr(k.value, "vk", None)
                    if vk is not None:
                        _SPECIAL_BY_VK.setdefault(vk, k.name)
            if key.vk in _SPECIAL_BY_VK:
                return "key:" + _SPECIAL_BY_VK[key.vk]
            return f"vk:{key.vk}"
    return None


# mouse buttons usable as hotkeys (left/right would be chaos). Linux calls the
# side buttons button8/button9, Windows calls them x1/x2.
MOUSE_HOTKEYS = {"x1": "x1", "button8": "x1", "x2": "x2", "button9": "x2", "middle": "middle"}
MOUSE_LABELS = {"x1": "Mouse 4", "x2": "Mouse 5", "middle": "Middle Click"}


def mouse_to_spec(button) -> str | None:
    name = MOUSE_HOTKEYS.get(getattr(button, "name", ""))
    return "mouse:" + name if name else None


MOD_KEYS = {"ctrl": lambda: keyboard.Key.ctrl, "alt": lambda: keyboard.Key.alt,
            "shift": lambda: keyboard.Key.shift, "win": lambda: keyboard.Key.cmd}


def spec_to_key(spec: str):
    kind, _, val = spec.partition(":")
    if kind == "key":
        return keyboard.Key[val]
    if kind == "char":
        return keyboard.KeyCode.from_char(val)
    return keyboard.KeyCode.from_vk(int(val))


# Combos are written as modifier prefixes on a base spec: "ctrl+shift+key:f6"
MOD_ORDER = ("ctrl", "alt", "shift", "win")
MOD_GROUPS = {"ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
              "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
              "shift": "shift", "shift_l": "shift", "shift_r": "shift",
              "cmd": "win", "cmd_l": "win", "cmd_r": "win"}
MOD_LABELS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift",
              "win": "Cmd" if sys.platform == "darwin" else "Win"}


def mod_of(spec: str) -> str | None:
    """'key:ctrl_l' -> 'ctrl'; anything that isn't a modifier key -> None."""
    return MOD_GROUPS.get(spec[4:]) if spec.startswith("key:") else None


def split_combo(spec: str) -> tuple[list[str], str]:
    mods = []
    while True:
        for m in MOD_ORDER:
            if spec.startswith(m + "+"):
                mods.append(m)
                spec = spec[len(m) + 1:]
                break
        else:
            return mods, spec


def make_combo(mods, base: str) -> str:
    return "".join(m + "+" for m in MOD_ORDER if m in mods) + base


def spec_label(spec: str | None) -> str:
    if not spec:
        return "none"
    mods, base = split_combo(spec)
    return " + ".join([MOD_LABELS[m] for m in mods] + [base_label(base)])


def base_label(spec: str) -> str:
    kind, _, val = spec.partition(":")
    if kind == "key":
        if val in NICE_NAMES:
            return NICE_NAMES[val]
        return val.upper() if len(val) <= 3 else val.replace("_", " ").title()
    if kind == "char":
        return val.upper()
    if kind == "mouse":
        return MOUSE_LABELS.get(val, val)
    return f"Key #{val}"


# --------------------------------------------------------------------------
# Fast clicks: on Windows, send many press/release pairs in ONE SendInput call
# --------------------------------------------------------------------------
_send_input = None
if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes

        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _INPUT(ctypes.Structure):  # MOUSEINPUT is the biggest member of the real union
            _fields_ = [("type", wintypes.DWORD), ("mi", _MOUSEINPUT)]

        if ctypes.sizeof(_INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28):
            _send_input = ctypes.windll.user32.SendInput
            _send_input.argtypes = (wintypes.UINT, ctypes.c_void_p, ctypes.c_int)
            _send_input.restype = wintypes.UINT
    except Exception:
        _send_input = None

_window_root_at_cursor = None
if sys.platform == "win32":
    try:
        _u32 = ctypes.windll.user32
        _u32.WindowFromPoint.argtypes = (wintypes.POINT,)
        _u32.WindowFromPoint.restype = wintypes.HWND
        _u32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        _u32.GetAncestor.restype = wintypes.HWND
        _u32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)

        def _window_root_at_cursor() -> int:
            """The top-level window Windows would deliver a click to right now."""
            pt = wintypes.POINT()
            if not _u32.GetCursorPos(ctypes.byref(pt)):
                return 0
            hwnd = _u32.WindowFromPoint(pt)
            return (_u32.GetAncestor(hwnd, 2) or 0) if hwnd else 0  # GA_ROOT
    except Exception:
        _window_root_at_cursor = None

# Keys go out as hardware scan codes, like a real keyboard: plenty of games
# (DirectInput / raw input) ignore the virtual-key events pynput sends.
_send_key_input = None
if sys.platform == "win32":
    try:
        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

        class _KINPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

        _ku32 = ctypes.WinDLL("user32")  # private handle: never touch pynput's function settings
        _ku32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
        _ku32.VkKeyScanW.restype = ctypes.c_short
        _ku32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        _ku32.MapVirtualKeyW.restype = wintypes.UINT
        _ku32.SendInput.argtypes = (wintypes.UINT, ctypes.c_void_p, ctypes.c_int)
        _ku32.SendInput.restype = wintypes.UINT
        if ctypes.sizeof(_KINPUT) == ctypes.sizeof(_INPUT):
            _send_key_input = _ku32.SendInput
    except Exception:
        _send_key_input = None


def key_vk(spec: str) -> int | None:
    """Windows virtual-key code for a base key spec (None: let pynput handle it)."""
    kind, _, val = spec.partition(":")
    try:
        if kind == "vk":
            return int(val)
        if kind == "key":
            return getattr(keyboard.Key[val].value, "vk", None)
        if kind == "char" and len(val) == 1:
            r = _ku32.VkKeyScanW(val)
            if r == -1 or (r & 0xFF00):  # unknown, or needs Shift/AltGr to type
                return None
            return r & 0xFF
    except Exception:
        return None
    return None


def send_key_win(vk: int, down: bool) -> bool:
    scan = _ku32.MapVirtualKeyW(vk, 4)  # MAPVK_VK_TO_VSC_EX: 0xE0xx for extended keys
    if not scan:
        return False
    flags = 0x0008 | (0 if down else 0x0002)  # SCANCODE, KEYUP
    if (scan >> 8) in (0xE0, 0xE1):
        flags |= 0x0001  # EXTENDEDKEY (arrows, right Ctrl, ...)
    arr = (_KINPUT * 1)()
    arr[0].type = 1  # INPUT_KEYBOARD
    arr[0].u.ki = _KEYBDINPUT(vk, scan & 0xFF, flags, 0, 0)
    return _send_key_input(1, arr, ctypes.sizeof(_KINPUT)) == 1


def keyboard_repeat_timing() -> tuple[float, float]:
    """(delay, interval) of the user's own key repeat, from Windows' keyboard settings."""
    delay, rate = 0.5, 1 / 30
    if sys.platform == "win32":
        try:
            spi = ctypes.WinDLL("user32").SystemParametersInfoW
            v = wintypes.UINT()
            if spi(0x0016, 0, ctypes.byref(v), 0):   # SPI_GETKEYBOARDDELAY: 0..3
                delay = 0.25 * (v.value + 1)
            if spi(0x000A, 0, ctypes.byref(v), 0):   # SPI_GETKEYBOARDSPEED: 0..31
                rate = 1 / (2.5 + v.value * 27.5 / 31)
        except Exception:
            pass
    return delay, rate


def foreground_runs_as_admin() -> bool:
    """True if the active window belongs to an elevated app while we aren't elevated:
    Windows then silently drops everything we send it (UIPI)."""
    if sys.platform != "win32":
        return False
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return False
        u32, k32, adv = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        adv.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        adv.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in (0, os.getpid()):
            return False
        proc = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not proc:
            return False  # protected/system process: can't tell
        try:
            token = wintypes.HANDLE()
            if not adv.OpenProcessToken(proc, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
                return True  # not even allowed to look: it runs above us
            try:
                elevated, size = wintypes.DWORD(), wintypes.DWORD()
                if adv.GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(size)):
                    return bool(elevated.value)  # TokenElevation
                return False
            finally:
                k32.CloseHandle(token)
        finally:
            k32.CloseHandle(proc)
    except Exception:
        return False


_CLICK_FLAGS = {"left": (0x02, 0x04), "right": (0x08, 0x10), "middle": (0x20, 0x40)}
_batches: dict = {}


def send_clicks_win(button: str, n: int) -> int:
    """n clicks (press+release pairs) in one call. Returns how many went through."""
    key = (button, n)
    arr = _batches.get(key)
    if arr is None:
        down, up = _CLICK_FLAGS[button]
        arr = (_INPUT * (2 * n))()
        for i in range(n):
            arr[2 * i].mi.dwFlags = down
            arr[2 * i + 1].mi.dwFlags = up
        if len(_batches) > 64:
            _batches.clear()
        _batches[key] = arr
    return _send_input(2 * n, arr, ctypes.sizeof(_INPUT)) // 2


# --------------------------------------------------------------------------
# Engine: global hotkey listener + worker threads (no UI in here)
# --------------------------------------------------------------------------
class Engine(QObject):
    key_event = Signal(str, bool)      # spec, pressed  (from listener thread)
    state_changed = Signal()           # a worker started or stopped

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.clicks = 0
        self.presses = 0
        self.clicker_on = False
        self.keyer_on = False
        self.own_rect = (0, 0, 0, 0)   # our window, in pynput coordinates (0s while hidden)
        self.own_hwnd = 0              # our main window's handle (Windows)
        self._click_stop = threading.Event()
        self._key_stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._injecting: set[str] = set()
        self.capturing = False         # UI is waiting for a key/button to bind
        self.ok = keyboard is not None
        if not self.ok:
            return
        self.kb = keyboard.Controller()
        self.ms = mouse.Controller()
        kwargs = {}
        if sys.platform == "win32":
            # ignore synthetic (injected) key events, i.e. our own key presses
            kwargs["win32_event_filter"] = lambda msg, data: not (data.flags & 0x10)
        self.listener = keyboard.Listener(on_press=self._on_press,
                                          on_release=self._on_release, **kwargs)
        self.listener.daemon = True
        self.listener.start()

        self._start_mouse_hook()

    def _start_mouse_hook(self):
        mkwargs = {}
        if sys.platform == "win32":
            mkwargs["win32_event_filter"] = self._win_mouse_filter
        self.mlistener = mouse.Listener(on_click=self._on_click, **mkwargs)
        self.mlistener.daemon = True
        self.mlistener.start()
        self.mouse_hook_paused = False

    def mouse_hotkeys_bound(self) -> bool:
        return any(b.startswith("mouse:") for b in self.bound_bases())

    # ---- listener thread ---------------------------------------------------
    def _spec(self, key):
        if not isinstance(key, keyboard.Key):
            try:  # strips Shift/Ctrl so "W" and "Shift+W" are the same key
                key = self.listener.canonical(key)
            except Exception:
                pass
        spec = key_to_spec(key)
        return None if spec in self._injecting else spec

    def _on_press(self, key, injected=False):
        spec = None if injected else self._spec(key)
        if spec:
            self.key_event.emit(spec, True)

    def _on_release(self, key, injected=False):
        spec = None if injected else self._spec(key)
        if spec:
            self.key_event.emit(spec, False)

    def _on_click(self, x, y, button, pressed, injected=False):
        spec = None if injected else mouse_to_spec(button)
        if spec and spec not in self._injecting:
            self.key_event.emit(spec, pressed)

    def bound_bases(self) -> set:
        c = self.cfg
        return {split_combo(h)[1] for h in (c["click"]["hotkey"], c["key"]["hotkey"], c["app"]["panic"])}

    def _win_mouse_filter(self, msg, data):
        """Windows only. Drops our own synthetic clicks, and swallows side-button
        presses that are bound as hotkeys so Mouse 4 doesn't also go Back."""
        suppress = False
        try:
            if data.flags & 0x03:          # LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED
                return False
            if msg in (0x020B, 0x020C) and self.cfg["app"]["block_side"]:  # XBUTTON down/up
                which = (data.mouseData >> 16) & 0xFFFF
                spec = {1: "mouse:x1", 2: "mouse:x2"}.get(which)
                if spec and (self.capturing or spec in self.bound_bases()):
                    # a suppressed event never reaches on_click, so report it here
                    self.key_event.emit(spec, msg == 0x020B)
                    suppress = True
        except Exception:
            return True
        if suppress:
            self.mlistener.suppress_event()   # raises; stops the event going any further
        return True

    # ---- clicker -------------------------------------------------------------
    def start_clicker(self):
        if self.clicker_on or not self.ok:
            return
        self.clicker_on = True
        self.clicks = 0
        self._click_stop.clear()
        self._spawn(self._click_loop)

    def stop_clicker(self):
        self._click_stop.set()

    def _over_own_window(self) -> bool:
        if _window_root_at_cursor is not None and self.own_hwnd:
            # ask Windows what's really there: a minimized, hidden or covered
            # AeroClick must never swallow clicks meant for another app
            return _window_root_at_cursor() == self.own_hwnd
        x, y, w, h = self.own_rect
        px, py = self.ms.position
        return x <= px < x + w and y <= py < y + h

    def _sleep_until(self, deadline: float) -> bool:
        """Precise wait that stays stoppable. Returns True if we were told to stop."""
        stop = self._click_stop
        while True:
            remaining = deadline - time.perf_counter()
            if stop.is_set():
                return True
            if remaining <= 0:
                return False
            if remaining > 0.05:
                stop.wait(remaining - 0.03)
            else:  # high-resolution timer on Windows (Python 3.11+), sub-ms precise
                time.sleep(remaining)

    def _click(self, button: str, n: int) -> int:
        if _send_input is not None:
            return send_clicks_win(button, n)
        b = {"left": mouse.Button.left, "right": mouse.Button.right, "middle": mouse.Button.middle}[button]
        for _ in range(n):
            self.ms.click(b)
        return n

    def _click_loop(self):
        c, stop = self.cfg["click"], self._click_stop
        if c["button"] == "middle":
            self._injecting.add("mouse:middle")
        # Turbo floods the system with input: our own Python mouse hook would see every
        # single click and could lag the whole mouse, so it sits out (unless a hotkey
        # needs it to stop us).
        paused_hook = c["turbo"] and self.ok and not self.mouse_hotkeys_bound()
        if paused_hook:
            self.mlistener.stop()
            self.mouse_hook_paused = True
        try:
            delay = self.cfg["app"]["delay_ms"] / 1000
            if delay and stop.wait(delay):
                return
            per_click = 2 if c["type"] == "double" else 1
            nxt = time.perf_counter()
            while not stop.is_set():
                # Send every click that's due. Timers often wake up late (a few ms on
                # many PCs), so one click per wake-up would cap short intervals far below
                # their target; batching keeps the real rate on target.
                now = time.perf_counter()
                due = 0
                while nxt <= now and due < 500:
                    due += 1
                    nxt += self._step(c)
                if nxt < now - 0.1:  # way behind (PC froze for a moment): start fresh, no burst
                    nxt = now + self._step(c)
                if due:
                    if c["repeat"] == "count":
                        due = min(due, c["count"] - self.clicks)
                    if c["pos"] == "fixed":
                        self.ms.position = (c["x"], c["y"])
                    # never click our own window, so the Stop orb can't stop itself
                    if not self._over_own_window():
                        self.clicks += self._click(c["button"], due * per_click) // per_click
                    if c["repeat"] == "count" and self.clicks >= c["count"]:
                        break
                if self._sleep_until(nxt):
                    break
        finally:
            if paused_hook:
                self._start_mouse_hook()
            if c["button"] == "middle" and not (self.keyer_on and self.cfg["key"]["target"] == "middle"):
                time.sleep(0.05)
                self._injecting.discard("mouse:middle")
            self.clicker_on = False
            self.state_changed.emit()

    @staticmethod
    def _step(c) -> float:
        if c["turbo"]:
            return 1 / max(1, c["turbo_cps"])
        step = interval_seconds(c)
        if c["jitter"]:
            j = c["jitter"] / 1000
            step = max(0.001, step + random.uniform(-j, j))
        return step

    # ---- key holder -----------------------------------------------------------
    def start_keyer(self):
        if self.keyer_on or not self.ok:
            return
        self.keyer_on = True
        self.presses = 0
        self._key_stop.clear()
        self._spawn(self._key_loop)

    def stop_keyer(self):
        self._key_stop.set()

    def _key_loop(self):
        k, stop = self.cfg["key"], self._key_stop
        injected = set()
        held = False
        try:
            delay = self.cfg["app"]["delay_ms"] / 1000
            if delay and stop.wait(delay):
                return
            if k["target"] == "key":
                mods, base = split_combo(k["key"])
                # our own presses must never look like the user's hotkeys
                injected = {base} | {"key:" + n for n, g in MOD_GROUPS.items() if g in mods}
                mod_specs = {"ctrl": "key:ctrl", "alt": "key:alt", "shift": "key:shift", "win": "key:cmd"}
                vks = [key_vk(mod_specs[m]) for m in mods] + [key_vk(base)]
                if _send_key_input is not None and all(vks):
                    def press():  # real scan codes, like a physical keyboard
                        for vk in vks:
                            send_key_win(vk, True)

                    def release():
                        for vk in reversed(vks):
                            send_key_win(vk, False)

                    def repeat():  # a held key re-sends just its key-down, like hardware does
                        send_key_win(vks[-1], True)
                else:
                    keys = [MOD_KEYS[m]() for m in mods] + [spec_to_key(base)]

                    def press():
                        for key in keys:
                            self.kb.press(key)

                    def release():
                        for key in reversed(keys):
                            self.kb.release(key)

                    def repeat():
                        self.kb.press(keys[-1])
            else:
                btn = mouse.Button[k["target"]]
                if k["target"] == "middle":
                    injected = {"mouse:middle"}
                press, release = (lambda: self.ms.press(btn)), (lambda: self.ms.release(btn))
            self._injecting |= injected

            if k["mode"] == "hold":
                press()
                held = True
                self.presses = 1
                # Software-held keys don't auto-repeat (the keyboard driver does that for real
                # keys), so text boxes would see a single press. Repeat like a real keyboard.
                # (On Linux the X server already auto-repeats held keys.)
                if k["target"] == "key" and k["repeat"] and sys.platform == "win32":
                    delay, interval = keyboard_repeat_timing()
                    if not stop.wait(delay):
                        while not stop.wait(interval):
                            repeat()
                stop.wait()
            else:
                while not stop.is_set():
                    period = max(10, k["spam_ms"]) / 1000
                    press()
                    held = True
                    stop.wait(min(0.02, period * 0.4))  # keep it down long enough for games
                    release()
                    held = False
                    self.presses += 1
                    if stop.wait(period - min(0.02, period * 0.4)):
                        break
        finally:
            if held:
                try:
                    release()
                except Exception:
                    pass
            if injected:
                time.sleep(0.05)  # let our own release events pass the listener first
                self._injecting -= injected
            self.keyer_on = False
            self.state_changed.emit()

    # ---- misc --------------------------------------------------------------
    def _spawn(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        self._threads = [x for x in self._threads if x.is_alive()] + [t]
        t.start()
        self.state_changed.emit()

    def stop_all(self):
        self.stop_clicker()
        self.stop_keyer()

    def shutdown(self):
        self.stop_all()
        for t in self._threads:
            t.join(timeout=0.5)
        if self.ok:
            self.listener.stop()
            self.mlistener.stop()


# --------------------------------------------------------------------------
# Start with Windows
# --------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --startup'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else sys.executable}" "{Path(__file__).resolve()}" --startup'


def set_autostart(on: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:  # never let a registry hiccup crash the app
        return False


# --------------------------------------------------------------------------
# Updater
#
# Protocol (every future version must keep supporting it!):
#   1. the running app downloads the new build into a temp folder
#   2. it launches the NEW exe:  --finish-update <target> <pids> <tempdir>
#      and quits
#   3. the new exe waits for the old processes to exit, copies itself over
#      <target> (the old .exe, or the portable folder), then launches the
#      installed copy with:  --updated <tempdir>
#   4. that instance deletes <tempdir>
# --------------------------------------------------------------------------
def version_tuple(v: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", v)[:3]) or (0,)


def install_mode() -> str | None:
    """'onefile' or 'onedir' for Windows builds; None when running from source."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    exe_dir = Path(sys.executable).resolve().parent
    meipass = Path(getattr(sys, "_MEIPASS", exe_dir)).resolve()
    return "onedir" if meipass in (exe_dir, exe_dir / "_internal") else "onefile"


def _is_our_tempdir(path: Path) -> bool:
    try:
        return (path.name.startswith("aeroclick-update-")
                and path.resolve().parent == Path(tempfile.gettempdir()).resolve())
    except OSError:
        return False


def _wait_pid(pid: int, timeout: float):
    if sys.platform != "win32":
        return
    import ctypes
    k = ctypes.windll.kernel32
    handle = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        k.WaitForSingleObject(handle, int(timeout * 1000))
        k.CloseHandle(handle)


def clean_child_env() -> dict:
    """Environment for launching another AeroClick: drop PyInstaller's internal variables
    and tell its bootloader to start fresh, or the new copy can mistake itself for part
    of this one (wrong files, missing splash screen, ...)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI_", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def finish_update(target: str, pids: str, tempdir: str):
    """Runs inside the freshly downloaded exe (step 3 above). No UI."""
    target = Path(target)
    me = Path(sys.executable).resolve()
    for pid in filter(None, pids.split(",")):
        _wait_pid(int(pid), 30)
    for _ in range(60):
        try:
            if target.is_dir():
                shutil.copytree(me.parent, target, dirs_exist_ok=True)
            else:
                shutil.copy2(me, target)
            break
        except OSError:
            time.sleep(0.5)
    exe = target / me.name if target.is_dir() else target
    subprocess.Popen([str(exe), "--updated", tempdir], close_fds=True, env=clean_child_env())


def cleanup_update(tempdir: str):
    path = Path(tempdir)
    if not _is_our_tempdir(path):
        return
    for _ in range(30):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(1)


class Updater(QObject):
    found = Signal(str)      # newer version available
    message = Signal(str)    # result of a manual check, or an error
    progress = Signal(int)   # download percent
    ready = Signal()         # installer launched: quit now
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.latest = None
        self.busy = False

    @staticmethod
    def _open(url, timeout=20):
        req = urllib.request.Request(url, headers={
            "User-Agent": f"AeroClick/{APP_VERSION}", "Accept": "application/vnd.github+json"})
        return urllib.request.urlopen(req, timeout=timeout)

    def check(self, manual=False):
        threading.Thread(target=self._check, args=(manual,), daemon=True).start()

    @staticmethod
    def asset_name() -> str:
        return "AeroClick-portable.zip" if install_mode() == "onedir" else "AeroClick.exe"

    def _fetch_latest(self) -> dict:
        override = os.environ.get("AEROCLICK_RELEASES_URL")  # CI tests use a local fake release
        if override:
            with self._open(override) as r:
                return json.load(r)
        try:
            with self._open(RELEASES_API) as r:
                return json.load(r)
        except Exception as api_error:
            # The API allows only 60 anonymous requests/hour per internet address (shared by
            # everyone on it). Plan B: the normal web link redirects to the newest release's page,
            # and download links follow a fixed pattern.
            try:
                return self._fetch_latest_via_web()
            except Exception:
                raise api_error

    def _fetch_latest_via_web(self) -> dict:
        with self._open(RELEASES_PAGE) as r:
            final_url = r.geturl()  # .../releases/tag/v1.2.3
        tag = final_url.rstrip("/").rsplit("/tag/", 1)[-1]
        if "/" in tag or not re.match(r"v?\d", tag):
            raise OSError("couldn't work out the latest version")
        base = f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/"
        return {"tag_name": tag, "via_web": True, "assets": [
            {"name": n, "browser_download_url": base + n} for n in ("AeroClick.exe", "AeroClick-portable.zip")]}

    def _asset_ready(self, data) -> bool:
        asset = self._asset(data)
        if not asset:
            return False
        if not data.get("via_web"):
            return True
        try:  # the web fallback guesses download links: make sure ours exists yet
            with self._open(asset["browser_download_url"], timeout=20):
                return True
        except Exception:
            return False

    @staticmethod
    def explain(exc) -> str:
        if isinstance(exc, urllib.error.HTTPError):
            if exc.code in (403, 429):
                return "GitHub says too many update checks from your connection, try again in an hour"
            return f"GitHub answered with an error ({exc.code})"
        if isinstance(exc, urllib.error.URLError):
            return "couldn't connect to GitHub (offline, or blocked by a firewall?)"
        return str(exc) or type(exc).__name__

    def _asset(self, data):
        return next((a for a in data.get("assets", []) if a.get("name") == self.asset_name()), None)

    def _check(self, manual):
        try:
            data = self._fetch_latest()
            tag = data.get("tag_name", "")
            # a fresh release has no downloads for a few minutes while they build:
            # only offer it once the file this install needs is actually there
            if version_tuple(tag) > version_tuple(APP_VERSION) and self._asset_ready(data):
                self.latest = data
                self.found.emit(tag.lstrip("vV"))
            elif manual:
                self.message.emit(f"You're up to date ✓  (v{APP_VERSION})")
        except Exception as exc:
            if manual:
                self.message.emit(f"Couldn't check for updates: {self.explain(exc)}")

    def install(self):
        if self.busy or not self.latest:
            return
        self.busy = True
        threading.Thread(target=self._install, daemon=True).start()

    def _install(self):
        try:
            mode = install_mode()
            name = self.asset_name()
            try:  # re-read the release: it may have changed since we last checked
                self.latest = self._fetch_latest()
            except Exception:
                pass
            asset = self._asset(self.latest)
            if not asset:
                raise OSError(f"the new release doesn't have {name} yet, try again in a few minutes")
            tmp = Path(tempfile.mkdtemp(prefix="aeroclick-update-"))
            download = tmp / name
            with self._open(asset["browser_download_url"], timeout=60) as r, open(download, "wb") as f:
                total = int(r.headers.get("Content-Length") or asset.get("size") or 0)
                done = 0
                while chunk := r.read(256 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        self.progress.emit(min(99, done * 100 // total))
            if (total and done != total) or (asset.get("size") and download.stat().st_size != asset["size"]):
                raise OSError("download was incomplete")
            if mode == "onedir":
                with zipfile.ZipFile(download) as z:
                    z.extractall(tmp / "new")
                download.unlink()
                new_exe = tmp / "new" / "AeroClick" / "AeroClick.exe"
                target = Path(sys.executable).resolve().parent
                pids = [os.getpid()]
            else:
                new_exe = download
                target = Path(sys.executable).resolve()
                pids = [os.getpid(), os.getppid()]  # the onefile bootloader holds the exe too
            if not new_exe.is_file():
                raise OSError("the downloaded update looks broken")
            subprocess.Popen([str(new_exe), "--finish-update", str(target),
                              ",".join(map(str, pids)), str(tmp)], close_fds=True, env=clean_child_env())
            self.ready.emit()
        except Exception as exc:
            self.busy = False
            self.failed.emit(self.explain(exc))


# --------------------------------------------------------------------------
# The look: Frutiger Aero stylesheet
# --------------------------------------------------------------------------
GLOSS_BTN = ("qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 {a}, stop:0.48 {b}, "
             "stop:0.52 {c}, stop:1 {d})")

QSS = f"""
QWidget {{ color: #0d3b57; }}
QWidget#page, QStackedWidget {{ background: transparent; }}

QLabel#title {{ color: white; font-size: 12pt; font-weight: 700; letter-spacing: 0.5px; }}
QLabel#field {{ color: #0c4466; font-weight: 600; }}
QLabel#heading {{ color: #0b5a85; font-size: 11pt; font-weight: 700; }}
QLabel#hint {{ color: #2a6d90; font-size: 9pt; }}
QLabel#unit {{ color: #2f7398; }}
QLabel#cps {{ color: #1d7a1a; font-weight: 700; }}
QLabel#orbhint {{ color: #0b4f75; font-weight: 600; }}

QFrame#glass {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,
        stop:0 rgba(255,255,255,215), stop:0.42 rgba(255,255,255,150),
        stop:1 rgba(225,246,255,175));
    border: 1px solid rgba(255,255,255,235);
    border-radius: 18px;
}}
QFrame#status {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,
        stop:0 rgba(255,255,255,190), stop:1 rgba(230,248,255,140));
    border: 1px solid rgba(255,255,255,230);
    border-radius: 13px;
}}

QPushButton {{
    color: #0b3d5c; font-weight: 600;
    border: 1px solid #4b9acb; border-radius: 11px; padding: 5px 14px;
    background: {GLOSS_BTN.format(a="#ffffff", b="#d6efff", c="#a9daf8", d="#d3f0ff")};
}}
QPushButton:hover {{
    background: {GLOSS_BTN.format(a="#ffffff", b="#e4f5ff", c="#bfe6ff", d="#e3f7ff")};
    border-color: #2f8fd0;
}}
QPushButton:pressed {{
    background: {GLOSS_BTN.format(a="#b9e1fa", b="#9fd3f5", c="#7fc4ef", d="#a8dbf9")};
}}
QPushButton:disabled {{ color: #8fb2c6; border-color: #a9cde3; background: rgba(255,255,255,110); }}

QPushButton[seg] {{ border-radius: 0px; padding: 5px 12px; margin: 0px; }}
QPushButton[seg="first"] {{ border-top-left-radius: 11px; border-bottom-left-radius: 11px; }}
QPushButton[seg="last"]  {{ border-top-right-radius: 11px; border-bottom-right-radius: 11px; }}
QPushButton[seg="only"]  {{ border-radius: 11px; }}
QPushButton[seg]:checked {{
    color: white; border-color: #1673b0;
    background: {GLOSS_BTN.format(a="#9fe3ff", b="#45b9f2", c="#1b97dd", d="#52c7f7")};
}}
QPushButton[seg]:checked:disabled {{
    color: #eef7fc; border-color: #8dbfdc;
    background: {GLOSS_BTN.format(a="#cfeefd", b="#a6d9f2", c="#8ecbea", d="#acdcf3")};
}}
QPushButton#update {{
    color: white; padding: 2px 12px; border-radius: 9px; border: 1px solid #3e9a25;
    background: {GLOSS_BTN.format(a="#c8f7a0", b="#79d84a", c="#52b82c", d="#86e05a")};
}}
QPushButton#update:hover {{
    background: {GLOSS_BTN.format(a="#dcffbf", b="#8ee860", c="#62c93a", d="#9aea70")};
}}
QPushButton#update:disabled {{ color: #f4fff0; }}
QPushButton[tab] {{ padding: 6px 18px; font-size: 10pt; }}

QPushButton#bind {{
    font-weight: 800; min-width: 74px; padding: 4px 10px; color: #12405e;
    border: 1px solid #7fb5d6; border-bottom: 3px solid #6aa3c7; border-radius: 8px;
    background: {GLOSS_BTN.format(a="#ffffff", b="#f3faff", c="#e2f1fa", d="#f4fbff")};
}}
QPushButton#bind:hover {{ border-color: #3c9ad4; border-bottom-color: #2c86c0; }}
QPushButton#bind[capturing="true"] {{
    color: #3a5a00; border-color: #7cc22e; border-bottom-color: #5fa21a;
    background: {GLOSS_BTN.format(a="#fbffe9", b="#e8ffb8", c="#cdf58a", d="#e6ffb0")};
}}

QSpinBox {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #e3f3fc, stop:0.35 #ffffff, stop:1 #ffffff);
    border: 1px solid #86c1e3; border-radius: 8px; padding: 3px 4px;
    selection-background-color: #3cb4f0; selection-color: white; font-weight: 600;
}}
QSpinBox:focus {{ border: 1px solid #1f9be3; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 0px; border: none; }}
QSpinBox:disabled {{ color: #9bbccf; background: rgba(255,255,255,100); border-color: #b5d6ea; }}

QSlider::groove:horizontal {{
    height: 8px; border-radius: 4px; border: 1px solid #8cc4e6;
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #c4e5f8, stop:1 #eef9ff);
}}
QSlider::sub-page:horizontal {{
    border-radius: 4px; border: 1px solid #3e9a25;
    background: {GLOSS_BTN.format(a="#c8f7a0", b="#79d84a", c="#52b82c", d="#86e05a")};
}}
QSlider::handle:horizontal {{
    width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; border: 1px solid #3b8fc4;
    background: qradialgradient(cx:0.5, cy:0.35, radius:0.75, fx:0.45, fy:0.2,
        stop:0 #ffffff, stop:0.6 #d4eeff, stop:1 #8fcaf0);
}}

QMenu {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #ffffff, stop:1 #e2f3fd);
    border: 1px solid #7fbde3; padding: 5px;
}}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 7px; color: #0b3d5c; }}
QMenu::item:selected {{
    color: white;
    background: {GLOSS_BTN.format(a="#9fe3ff", b="#45b9f2", c="#1b97dd", d="#52c7f7")};
}}
QMenu::item:disabled {{ color: #8fb2c6; }}
QMenu::separator {{ height: 1px; background: #b9dcf0; margin: 4px 8px; }}

QToolTip {{
    color: #0b3d5c; border: 1px solid #7fbde3; border-radius: 6px; padding: 4px;
    background: #f2fbff;
}}
"""


def soft_text_shadow(widget, color=QColor(0, 60, 110, 150), blur=8, dy=1):
    fx = QGraphicsDropShadowEffect(widget)
    fx.setBlurRadius(blur)
    fx.setOffset(0, dy)
    fx.setColor(color)
    widget.setGraphicsEffect(fx)


# --------------------------------------------------------------------------
# painted widgets
# --------------------------------------------------------------------------
def paint_gloss_sphere(p: QPainter, r: QRectF, edge: QColor, mid: QColor, light: QColor):
    """A shiny Aero orb: dark rim, glowing body, bottom bounce light, top gloss."""
    c = r.center()
    rad = r.width() / 2
    p.setPen(Qt.NoPen)
    p.setBrush(edge.darker(135))
    p.drawEllipse(r)
    inner = r.adjusted(1.5, 1.5, -1.5, -1.5)
    body = QRadialGradient(QPointF(c.x(), c.y() + rad * 0.45), rad * 1.15)
    body.setColorAt(0.0, light)
    body.setColorAt(0.55, mid)
    body.setColorAt(1.0, edge)
    p.setBrush(body)
    p.drawEllipse(inner)
    # bottom bounce light
    glow = QRadialGradient(QPointF(c.x(), inner.bottom() - rad * 0.18), rad * 0.7)
    glow.setColorAt(0, QColor(255, 255, 255, 110))
    glow.setColorAt(1, QColor(255, 255, 255, 0))
    p.setBrush(glow)
    p.drawEllipse(inner)
    # top gloss
    hl = QRectF(inner.left() + inner.width() * 0.16, inner.top() + inner.height() * 0.035,
                inner.width() * 0.68, inner.height() * 0.5)
    g = QLinearGradient(hl.topLeft(), hl.bottomLeft())
    g.setColorAt(0, QColor(255, 255, 255, 235))
    g.setColorAt(1, QColor(255, 255, 255, 15))
    p.setBrush(g)
    p.drawEllipse(hl)
    # crisp rim highlight
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 120), 1))
    p.drawEllipse(inner.adjusted(0.5, 0.5, -0.5, -0.5))


def make_logo(size=64) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(2, 2, size - 4, size - 4)
    paint_gloss_sphere(p, r, QColor("#0d6fb8"), QColor("#2fb0ee"), QColor("#a8ecff"))
    # little cursor arrow
    s = size / 64
    arrow = QPainterPath()
    pts = [(25, 17), (25, 46), (32, 39), (37, 50), (42, 48), (37, 37), (47, 37)]
    arrow.moveTo(pts[0][0] * s, pts[0][1] * s)
    for x, y in pts[1:]:
        arrow.lineTo(x * s, y * s)
    arrow.closeSubpath()
    p.setPen(QPen(QColor(10, 70, 120, 200), 1.6 * s))
    p.setBrush(QColor(255, 255, 255, 245))
    p.drawPath(arrow)
    p.end()
    return pm


def make_tray_icon(active: bool) -> QIcon:
    """The logo, plus a glowing green dot while something is running."""
    pm = make_logo(64)
    if active:
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        paint_gloss_sphere(p, QRectF(34, 34, 28, 28), QColor("#1c7a12"), QColor("#56c92a"), QColor("#d2ffa6"))
        p.end()
    return QIcon(pm)


class Orb(QAbstractButton):
    """The big glossy start/stop button."""

    def __init__(self, diameter=104, parent=None):
        super().__init__(parent)
        self.d = diameter
        self.setFixedSize(diameter + 36, diameter + 36)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.running = False
        self._t = 0.0
        self._hover = False
        self._pulse = QTimer(self)
        self._pulse.setInterval(33)
        self._pulse.timeout.connect(self._tick)

    def set_running(self, on: bool):
        if on == self.running:
            return
        self.running = on
        self._pulse.start() if on else self._pulse.stop()
        self.update()

    def _tick(self):
        self._t += 0.11
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        m = 18
        r = QRectF(m, m, self.d, self.d)
        c = r.center()
        if self.running:
            edge, mid, light = QColor("#a3200c"), QColor("#f05a2e"), QColor("#ffc6a0")
            halo_c = QColor(255, 120, 70)
        else:
            edge, mid, light = QColor("#1c7a12"), QColor("#56c92a"), QColor("#d2ffa6")
            halo_c = QColor(120, 230, 80)
        if not self.isEnabled():
            edge, mid, light = QColor("#6d8796"), QColor("#a7bfcc"), QColor("#e6f1f7")
        # halo
        strength = 0.0
        if self.running:
            strength = 0.55 + 0.45 * math.sin(self._t)
        elif self._hover and self.isEnabled():
            strength = 0.6
        if strength:
            halo = QRadialGradient(c, self.d / 2 + m)
            col = QColor(halo_c)
            col.setAlpha(int(150 * strength))
            halo.setColorAt(self.d / 2 / (self.d / 2 + m) * 0.92, col)
            col.setAlpha(0)
            halo.setColorAt(1, col)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(c, self.d / 2 + m, self.d / 2 + m)
        # soft drop shadow under the orb
        sh = QRadialGradient(QPointF(c.x(), r.bottom() + 2), self.d * 0.42)
        sh.setColorAt(0, QColor(0, 50, 90, 70))
        sh.setColorAt(1, QColor(0, 50, 90, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(sh)
        p.drawEllipse(QPointF(c.x(), r.bottom() + 2), self.d * 0.42, self.d * 0.12)

        paint_gloss_sphere(p, r, edge, mid, light)
        if self.isDown():
            p.setBrush(QColor(0, 30, 10, 45))
            p.drawEllipse(r)

        # glyph (play triangle / stop square) with a soft dark under-stroke
        g = self.d * 0.2
        path = QPainterPath()
        if self.running:
            path.addRoundedRect(QRectF(c.x() - g * 0.85, c.y() - g * 0.75, g * 1.7, g * 1.7), g * 0.25, g * 0.25)
        else:
            path.moveTo(c.x() - g * 0.7, c.y() - g * 1.0)
            path.lineTo(c.x() + g * 1.05, c.y() + g * 0.05)
            path.lineTo(c.x() - g * 0.7, c.y() + g * 1.1)
            path.closeSubpath()
        p.setPen(QPen(edge.darker(150), 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path.translated(0, 1.5))
        p.setPen(QPen(QColor(255, 255, 255, 250), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor(255, 255, 255, 245))
        p.drawPath(path)


class TitleOrb(QAbstractButton):
    """Tiny glossy window-control bubble (minimize / close)."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._hover = False

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, 18, 18)
        if self.kind == "close":
            cols = (QColor("#a8190f"), QColor("#ee4a37"), QColor("#ffb5a3"))
        else:
            cols = (QColor("#0f63a6"), QColor("#30a7e8"), QColor("#b2ecff"))
        if self._hover:
            cols = tuple(c.lighter(112) for c in cols)
        paint_gloss_sphere(p, r, *cols)
        p.setPen(QPen(QColor(255, 255, 255, 240 if self._hover else 190), 1.8, Qt.SolidLine, Qt.RoundCap))
        c = r.center()
        if self.kind == "close":
            p.drawLine(QPointF(c.x() - 3.5, c.y() - 3.5), QPointF(c.x() + 3.5, c.y() + 3.5))
            p.drawLine(QPointF(c.x() + 3.5, c.y() - 3.5), QPointF(c.x() - 3.5, c.y() + 3.5))
        else:
            p.drawLine(QPointF(c.x() - 4, c.y() + 1), QPointF(c.x() + 4, c.y() + 1))


class ToggleSwitch(QAbstractButton):
    """Glossy pill switch, green when on."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(50, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def snap(self):
        self._pos = 1.0 if self.isChecked() else 0.0
        self.update()

    def get_knob(self):
        return self._pos

    def set_knob(self, v):
        self._pos = v
        self.update()

    knob = Property(float, get_knob, set_knob)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = QRectF(1, 3, self.width() - 2, self.height() - 6)
        rad = track.height() / 2
        g = QLinearGradient(track.topLeft(), track.bottomLeft())
        t = self._pos
        off = [QColor("#c9dbe6"), QColor("#e6f0f6")]
        on = [QColor("#4fb82a"), QColor("#a5ee74")]
        for i, stop in enumerate((0.0, 1.0)):
            a, b = off[i], on[i]
            g.setColorAt(stop, QColor(int(a.red() + (b.red() - a.red()) * t),
                                      int(a.green() + (b.green() - a.green()) * t),
                                      int(a.blue() + (b.blue() - a.blue()) * t)))
        p.setPen(QPen(QColor("#3e9a25") if t > 0.5 else QColor("#8fb4ca"), 1))
        p.setBrush(g)
        p.drawRoundedRect(track, rad, rad)
        # gloss on track
        gl = QRectF(track.left() + 3, track.top() + 1.5, track.width() - 6, track.height() * 0.42)
        lg = QLinearGradient(gl.topLeft(), gl.bottomLeft())
        lg.setColorAt(0, QColor(255, 255, 255, 170))
        lg.setColorAt(1, QColor(255, 255, 255, 20))
        p.setPen(Qt.NoPen)
        p.setBrush(lg)
        p.drawRoundedRect(gl, gl.height() / 2, gl.height() / 2)
        # knob
        d = self.height() - 2
        x = 1 + (self.width() - d - 2) * t
        kr = QRectF(x, 1, d, d)
        paint_gloss_sphere(p, kr, QColor("#7fa9c2"), QColor("#e9f5fc"), QColor("#ffffff"))


class Segmented(QWidget):
    """Row of joined glossy pills, one checked (iTunes-style)."""
    changed = Signal(str)

    def __init__(self, options, parent=None, tab=False):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for i, (value, label) in enumerate(options):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            pos = "only" if len(options) == 1 else "first" if i == 0 else "last" if i == len(options) - 1 else "mid"
            b.setProperty("seg", pos)
            if tab:
                b.setProperty("tab", True)
            self.group.addButton(b)
            self.buttons[value] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, v=value: self.changed.emit(v))

    def value(self):
        for v, b in self.buttons.items():
            if b.isChecked():
                return v

    def set_value(self, v):
        if v in self.buttons:
            self.buttons[v].setChecked(True)


class BindButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("bind")
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click, then press a key, or Mouse 4 / Mouse 5 / middle click (Esc cancels)")
        self.spec = None

    def set_spec(self, spec):
        self.spec = spec
        self.setText(spec_label(spec))

    def set_capturing(self, on):
        self.setProperty("capturing", "true" if on else "false")
        self.setText("press a key…" if on else spec_label(self.spec))
        self.style().unpolish(self)
        self.style().polish(self)


def spin(lo, hi, width=64, suffix=""):
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setButtonSymbols(QAbstractSpinBox.NoButtons)
    s.setAlignment(Qt.AlignCenter)
    s.setFixedWidth(width)
    s.setAccelerated(True)
    if suffix:
        s.setSuffix(suffix)
    return s


def label(text, name="field"):
    lb = QLabel(text)
    lb.setObjectName(name)
    return lb


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------
class Bubble:
    __slots__ = ("x", "y", "r", "vy", "phase", "amp")

    def __init__(self, w, h, anywhere=True):
        self.r = random.uniform(5, 26)
        self.x = random.uniform(0, w)
        self.y = random.uniform(0, h) if anywhere else h + self.r + random.uniform(0, 80)
        self.vy = random.uniform(0.12, 0.45) * (1.25 - self.r / 40)
        self.phase = random.uniform(0, math.tau)
        self.amp = random.uniform(4, 14)

    def pos(self, t):
        return self.x + math.sin(t * 0.6 + self.phase) * self.amp, self.y


class AeroClick(QWidget):
    def __init__(self):
        super().__init__()
        self.cfg = load_cfg()
        self.engine = Engine(self.cfg)
        self.engine.key_event.connect(self.on_key)
        self.engine.state_changed.connect(self.refresh_state)

        self._down: set[str] = set()
        self._release_timers: dict[str, QTimer] = {}
        self._loaders = []
        self.capture = None          # (BindButton, setter)
        self._flash = ""             # temporary status message
        self._flash_until = 0.0
        self._pick_left = 0
        self._rate_samples = []      # (time, clicks) over the last second, for the live CPS readout

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(make_logo(64)))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.ClickFocus)
        self.resize(460 + 2 * SHADOW, 660 + 2 * SHADOW)

        self.bubbles = [Bubble(460, 660) for _ in range(16)]
        self._t = 0.0
        self.bubble_timer = QTimer(self)
        self.bubble_timer.setInterval(33)
        self.bubble_timer.timeout.connect(self._tick_bubbles)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(lambda: save_cfg(self.cfg))

        self._quitting = False
        self.updater = Updater()
        self.updater.found.connect(self.on_update_found)
        # The updater emits from a background thread: connect bound methods (not lambdas)
        # so Qt runs them on the main thread, the only thread allowed to touch widgets.
        self.updater.message.connect(self.on_update_message)
        self.updater.progress.connect(self.on_update_progress)
        self.updater.ready.connect(self.quit_app)
        self.updater.failed.connect(self.on_update_failed)
        self._build()
        self._build_tray()
        self.load_widgets()
        self.apply_app_settings(first=True)

        self.status_timer = QTimer(self)
        self.status_timer.setInterval(100)
        self.status_timer.timeout.connect(self.refresh_status)
        self.status_timer.start()
        self.refresh_state()

        self._update_timer = QTimer(self)
        self._update_timer.setInterval(6 * 3600 * 1000)
        self._update_timer.timeout.connect(self.auto_check)
        self._update_timer.start()
        QTimer.singleShot(8000, self.auto_check)

        self._pick_timer = QTimer(self)
        self._pick_timer.setInterval(1000)
        self._pick_timer.timeout.connect(self._pick_tick)

    # ------------------------------------------------------------------ build
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW + 14, SHADOW + 8, SHADOW + 14, SHADOW + 14)
        outer.setSpacing(10)

        # title bar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(make_logo(26))
        title = label(APP_NAME, "title")
        soft_text_shadow(title)
        bar.addWidget(logo)
        bar.addWidget(title)
        bar.addStretch(1)
        mini, close = TitleOrb("min"), TitleOrb("close")
        mini.clicked.connect(self.showMinimized)
        close.clicked.connect(self.close)
        bar.addWidget(mini)
        bar.addWidget(close)
        outer.addLayout(bar)

        # tabs
        self.tabs = Segmented([("click", "Clicker"), ("key", "Key Hold"), ("app", "Settings")], tab=True)
        self.tabs.set_value("click")
        trow = QHBoxLayout()
        trow.addStretch(1)
        trow.addWidget(self.tabs)
        trow.addStretch(1)
        outer.addLayout(trow)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._page_clicker())
        self.stack.addWidget(self._page_key())
        self.stack.addWidget(self._page_settings())
        self.tabs.changed.connect(lambda v: self.stack.setCurrentIndex(["click", "key", "app"].index(v)))
        outer.addWidget(self.stack, 1)

        # status pill
        status = QFrame()
        status.setObjectName("status")
        sl = QHBoxLayout(status)
        sl.setContentsMargins(12, 6, 12, 6)
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(12, 12)
        self.status_text = label("", "hint")
        sl.addWidget(self.status_dot)
        sl.addWidget(self.status_text, 1)
        self.update_btn = QPushButton()
        self.update_btn.setObjectName("update")
        self.update_btn.setFocusPolicy(Qt.NoFocus)
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.hide()
        self.update_btn.clicked.connect(self.start_update)
        sl.addWidget(self.update_btn)
        outer.addWidget(status)

    def _card(self):
        page = QWidget()
        page.setObjectName("page")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("glass")
        v.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 10)
        lay.setSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        return page, lay, grid

    def _row(self, grid, text, *widgets, stretch=True):
        r = grid.rowCount()
        grid.addWidget(label(text), r, 0, Qt.AlignVCenter)
        box = QHBoxLayout()
        box.setSpacing(6)
        for w in widgets:
            box.addWidget(w) if isinstance(w, QWidget) else box.addLayout(w)
        if stretch:
            box.addStretch(1)
        grid.addLayout(box, r, 1)

    def _orb_area(self, lay, which):
        lay.addStretch(1)
        orb = Orb(104)
        orb.clicked.connect(lambda: self.toggle(which, from_ui=True))
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(orb)
        row.addStretch(1)
        lay.addLayout(row)
        hint = label("", "orbhint")
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)
        lay.addSpacing(4)
        return orb, hint

    def _page_clicker(self):
        page, lay, g = self._card()
        c = "click"
        # interval
        self.sp_h, self.sp_m = spin(0, 23, 50), spin(0, 59, 50)
        self.sp_s, self.sp_ms = spin(0, 59, 50), spin(0, 999, 58)
        for sp, k in ((self.sp_h, "h"), (self.sp_m, "m"), (self.sp_s, "s"), (self.sp_ms, "ms")):
            self.bind_spin(sp, c, k)
        inter = QHBoxLayout()
        inter.setSpacing(3)
        for sp, u in ((self.sp_h, "h"), (self.sp_m, "m"), (self.sp_s, "s"), (self.sp_ms, "ms")):
            inter.addWidget(sp)
            inter.addWidget(label(u, "unit"))
            inter.addSpacing(4)
        self._row(g, "Interval", inter)
        self.cps_label = label("", "cps")
        self.sp_jit = spin(0, 10000, 70, " ms")
        self.sp_jit.setToolTip("Each delay is randomly nudged by up to ± this much: looks more human")
        self.bind_spin(self.sp_jit, c, "jitter")
        self._row(g, "Random ±", self.sp_jit, self.cps_label)

        self.sw_turbo = ToggleSwitch()
        self.sw_turbo.setToolTip(
            "⚡ For fun: ignores the interval and sends clicks in batches, up to 50,000 per second.\n"
            "Most apps can't receive anywhere near that, so expect lag while the extra\n"
            "clicks queue up. Mouse-button hotkeys pause while it runs, unless one of\n"
            "your hotkeys IS a mouse button. Keyboard hotkeys + panic key always work.")
        self.sw_turbo.toggled.connect(lambda v: self.set(c, "turbo", v))
        self._loaders.append(lambda: (self.sw_turbo.setChecked(self.cfg[c]["turbo"]), self.sw_turbo.snap()))
        self.sp_turbo = spin(1, 50_000, 84, " CPS")
        self.bind_spin(self.sp_turbo, c, "turbo_cps")
        self._row(g, "Turbo ⚡", self.sw_turbo, self.sp_turbo)

        self.seg_btn = Segmented([("left", "Left"), ("middle", "Middle"), ("right", "Right")])
        self.bind_seg(self.seg_btn, c, "button")
        self._row(g, "Button", self.seg_btn)
        self.seg_type = Segmented([("single", "Single"), ("double", "Double")])
        self.bind_seg(self.seg_type, c, "type")
        self._row(g, "Click", self.seg_type)

        self.seg_rep = Segmented([("forever", "Forever"), ("count", "Count")])
        self.bind_seg(self.seg_rep, c, "repeat")
        self.sp_count = spin(1, 10_000_000, 84)
        self.bind_spin(self.sp_count, c, "count")
        self._row(g, "Repeat", self.seg_rep, self.sp_count, label("times", "unit"))

        self.seg_pos = Segmented([("cursor", "Cursor"), ("fixed", "Fixed")])
        self.bind_seg(self.seg_pos, c, "pos")
        self._row(g, "Position", self.seg_pos)
        self.sp_x, self.sp_y = spin(-20000, 20000, 66), spin(-20000, 20000, 66)
        self.bind_spin(self.sp_x, c, "x")
        self.bind_spin(self.sp_y, c, "y")
        self.pick_btn = QPushButton("Pick")
        self.pick_btn.setFocusPolicy(Qt.NoFocus)
        self.pick_btn.setToolTip("Hover the spot you want: position is captured after 3 seconds")
        self.pick_btn.clicked.connect(self.start_pick)
        self._row(g, "", label("X", "unit"), self.sp_x, label("Y", "unit"), self.sp_y, self.pick_btn)

        self.seg_ctrig = Segmented([("toggle", "Toggle"), ("hold", "Hold")])
        self.seg_ctrig.setToolTip("Toggle: tap hotkey to start/stop\nHold: clicks only while hotkey is held")
        self.bind_seg(self.seg_ctrig, c, "trigger")
        self.bind_chotkey = BindButton()
        self.bind_bind(self.bind_chotkey, c, "hotkey")
        self._row(g, "Hotkey", self.bind_chotkey, self.seg_ctrig)

        self.orb_click, self.hint_click = self._orb_area(lay, "click")
        return page

    def _page_key(self):
        page, lay, g = self._card()
        k = "key"
        self.seg_target = Segmented([("key", "Key"), ("left", "LMB"), ("right", "RMB"), ("middle", "MMB")])
        self.seg_target.setToolTip("Hold a keyboard key, or a mouse button")
        self.bind_seg(self.seg_target, k, "target")
        self._row(g, "Target", self.seg_target)
        self.bind_target = BindButton()
        self.bind_bind(self.bind_target, k, "key")
        self._row(g, "Key", self.bind_target)

        self.seg_mode = Segmented([("hold", "Hold down"), ("spam", "Spam")])
        self.seg_mode.setToolTip("Hold down: press once and keep it pressed until stopped\nSpam: tap repeatedly")
        self.bind_seg(self.seg_mode, k, "mode")
        self._row(g, "Mode", self.seg_mode)
        self.sp_spam = spin(10, 600_000, 80, " ms")
        self.bind_spin(self.sp_spam, k, "spam_ms")
        self._row(g, "Spam every", self.sp_spam)
        self.sw_repeat = ToggleSwitch()
        self.sw_repeat.setToolTip(
            "Repeat the held key like a real keyboard does (using your Windows key-repeat\n"
            "settings), so text boxes type wwwwww instead of a single w.\n"
            "Games that just check \"is the key down?\" work either way.")
        self.bind_switch(self.sw_repeat, k, "repeat")
        if sys.platform == "win32":  # elsewhere the system already repeats held keys
            self._row(g, "Key repeat", self.sw_repeat)

        self.seg_ktrig = Segmented([("toggle", "Toggle"), ("hold", "Hold")])
        self.seg_ktrig.setToolTip("Toggle: tap hotkey to start/stop\nHold: active only while hotkey is held")
        self.bind_seg(self.seg_ktrig, k, "trigger")
        self.bind_khotkey = BindButton()
        self.bind_bind(self.bind_khotkey, k, "hotkey")
        self._row(g, "Hotkey", self.bind_khotkey, self.seg_ktrig)

        tip = label("Hold down keeps the key pressed until you stop it: great for AFK "
                    "walking, auto-run or holding a mouse button to mine.", "hint")
        tip.setWordWrap(True)
        g.addWidget(tip, g.rowCount(), 0, 1, 2)

        self.orb_key, self.hint_key = self._orb_area(lay, "key")
        return page

    def _page_settings(self):
        page, lay, g = self._card()
        g.setVerticalSpacing(8)
        a = "app"
        win = sys.platform == "win32"

        def switch(key, text, tip=None, show=True):
            sw = ToggleSwitch()
            if tip:
                sw.setToolTip(tip)
            self.bind_switch(sw, a, key)
            if show:
                self._row(g, text, sw)
            return sw

        self.sw_top = switch("on_top", "Always on top")
        self.sw_min = switch("minimize", "Hide on start",
                             "Tuck AeroClick away (to the tray if it's on) when you start from the orb")
        self.sw_bub = switch("bubbles", "Floating bubbles")
        self.sw_tray = switch("tray", "Tray icon",
                              "Show AeroClick in the system tray, with quick start/stop controls")
        self.seg_close = Segmented([("tray", "Hide to tray"), ("quit", "Quit")])
        self.seg_close.setToolTip("What the × button does. With Hide to tray, quit from the tray menu.")
        self.seg_close.changed.connect(lambda v: self.set(a, "close_to_tray", v == "tray"))
        self._loaders.append(lambda: self.seg_close.set_value(
            "tray" if self.cfg[a]["close_to_tray"] else "quit"))
        self._row(g, "× button", self.seg_close)
        self.sw_auto = switch("autostart", "Start with Windows",
                              "Open AeroClick (hidden in the tray) when you log in", show=win)
        self.sw_side = switch("block_side", "Block Mouse 4/5 action",
                              "When Mouse 4/5 is a hotkey, stop it from also doing its normal\n"
                              "thing (like Back/Forward in your browser)", show=win)
        self.sw_upd = switch("auto_update", "Check for updates",
                             "Look for a new AeroClick version on GitHub when it starts", show=False)
        check = QPushButton("Check now")
        check.setFocusPolicy(Qt.NoFocus)
        check.clicked.connect(lambda: (self.flash("Checking for updates…"), self.updater.check(manual=True)))
        self._row(g, "Check for updates", self.sw_upd, check)

        self.sp_delay = spin(0, 60_000, 84, " ms")
        self.sp_delay.setToolTip("Wait this long after starting before the first click/press")
        self.bind_spin(self.sp_delay, a, "delay_ms")
        self._row(g, "Start delay", self.sp_delay)

        self.bind_panic = BindButton()
        self.bind_panic.setToolTip("Stops the clicker and releases held keys, always. Click to rebind.")
        self.bind_bind(self.bind_panic, a, "panic")
        self._row(g, "Panic key", self.bind_panic, label("stops everything", "unit"))

        self.sl_op = QSlider(Qt.Horizontal)
        self.sl_op.setRange(40, 100)
        self.sl_op.setFocusPolicy(Qt.NoFocus)
        self.sl_op.valueChanged.connect(lambda v: self.set(a, "opacity", v))
        self._loaders.append(lambda: self.sl_op.setValue(self.cfg[a]["opacity"]))
        self._row(g, "Opacity", self.sl_op, stretch=False)
        lay.addStretch(1)

        row = QHBoxLayout()
        reset = QPushButton("Reset to defaults")
        reset.setFocusPolicy(Qt.NoFocus)
        reset.clicked.connect(self.reset_defaults)
        row.addWidget(reset)
        row.addStretch(1)
        cfgl = label(f"v{APP_VERSION}  ·  settings autosave ✓", "hint")
        cfgl.setToolTip(f"Saved to {CONFIG_PATH}\n\nHotkeys can be combos like Ctrl + F6, or Mouse 4/5.\n"
                        "The clicker never clicks AeroClick itself, so the orb can always stop it.")
        row.addWidget(cfgl)
        lay.addLayout(row)
        return page

    # -------------------------------------------------------- data binding
    def set(self, section, key, value):
        self.cfg[section][key] = value
        self._save_timer.start()
        self.update_derived()
        if section == "app":
            self.apply_app_settings()

    def bind_spin(self, w, section, key):
        w.valueChanged.connect(lambda v: self.set(section, key, v))
        self._loaders.append(lambda: w.setValue(self.cfg[section][key]))

    def bind_seg(self, w, section, key):
        w.changed.connect(lambda v: self.set(section, key, v))
        self._loaders.append(lambda: w.set_value(self.cfg[section][key]))

    def bind_switch(self, w, section, key):
        w.toggled.connect(lambda v: self.set(section, key, v))
        self._loaders.append(lambda: (w.setChecked(self.cfg[section][key]), w.snap()))

    def bind_bind(self, w, section, key):
        def setter(spec):
            if (section, key) == ("key", "key") and split_combo(spec)[1].startswith("mouse:"):
                self.flash("For mouse buttons, pick LMB / RMB / MMB as the target")
                return
            clash = self.conflict(spec, (section, key))
            if clash:
                self.flash(f"{spec_label(spec)} is already used for {clash}")
                return
            w.set_spec(spec)
            self.set(section, key, spec)
        w.clicked.connect(lambda: self.begin_capture(w, setter))
        self._loaders.append(lambda: w.set_spec(self.cfg[section][key]))

    def load_widgets(self):
        for f in self._loaders:
            f()
        self.update_derived()

    def conflict(self, spec, slot):
        slots = {("click", "hotkey"): "the Clicker hotkey",
                 ("key", "hotkey"): "the Key Hold hotkey",
                 ("app", "panic"): "the panic key"}
        if self.cfg["key"]["target"] == "key" or slot == ("key", "key"):
            slots[("key", "key")] = "the held key"
        for s, name in slots.items():
            if s != slot and self.cfg[s[0]][s[1]] == spec:
                return name
        if spec == "mouse:middle":  # can't be a hotkey and something we click/hold
            if self.cfg["click"]["button"] == "middle":
                return "the clicker's button"
            if self.cfg["key"]["target"] == "middle":
                return "the held button"
        return None

    def update_derived(self):
        c, k = self.cfg["click"], self.cfg["key"]
        iv = interval_seconds(c)
        cps = 1 / iv
        self.cps_label.setText(f"≈ {cps:,.1f} CPS" if cps >= 1 else f"≈ 1 click / {iv:,.1f}s")
        turbo = c["turbo"]
        for w in (self.sp_h, self.sp_m, self.sp_s, self.sp_ms, self.sp_jit):
            w.setEnabled(not turbo)
        self.sp_turbo.setEnabled(turbo)
        if turbo:
            cps = c["turbo_cps"]
            self.cps_label.setText(f"⚡ turbo: {cps:,} CPS")
        too_fast = cps > 100
        self.cps_label.setStyleSheet("color: #d9730d;" if too_fast else "")
        if too_fast:
            self.cps_label.setText(self.cps_label.text() + "  ⚠")
        self.cps_label.setToolTip(
            "Faster than most apps can keep up with!\n"
            "Browsers and click testers usually top out at a few hundred clicks/sec, and most\n"
            "games only read input once per frame. Extra clicks pile up in a queue and keep\n"
            "landing after you stop. 10–20 ms (50–100 CPS) is a good sweet spot."
            if too_fast else "")
        self.sp_count.setEnabled(c["repeat"] == "count")
        fixed = c["pos"] == "fixed"
        self.sp_x.setEnabled(fixed)
        self.sp_y.setEnabled(fixed)
        self.bind_target.setEnabled(k["target"] == "key")
        self.sp_spam.setEnabled(k["mode"] == "spam")
        self.sw_repeat.setEnabled(k["mode"] == "hold" and k["target"] == "key")
        for hint, sec in ((self.hint_click, c), (self.hint_key, k)):
            hk = spec_label(sec["hotkey"])
            hint.setText(f"tap  {hk}  to start / stop" if sec["trigger"] == "toggle"
                         else f"hold  {hk}  to run")

    def apply_app_settings(self, first=False):
        a = self.cfg["app"]
        self.setWindowOpacity(a["opacity"] / 100)
        on_top = bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
        if on_top != a["on_top"]:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, a["on_top"])
            if not first:
                self.show()
        if a["bubbles"] and not self.bubble_timer.isActive():
            self.bubble_timer.start()
        elif not a["bubbles"]:
            self.bubble_timer.stop()
        self.tray.setVisible(a["tray"] and QSystemTrayIcon.isSystemTrayAvailable())
        self.seg_close.setEnabled(a["tray"])
        if sys.platform == "win32" and a["autostart"] != getattr(self, "_autostart_applied", None):
            self._autostart_applied = a["autostart"]
            set_autostart(a["autostart"])

    def reset_defaults(self):
        self.engine.stop_all()
        for sec in self.cfg:
            self.cfg[sec].clear()
            self.cfg[sec].update(copy.deepcopy(DEFAULTS[sec]))
        self.load_widgets()
        self.apply_app_settings()
        save_cfg(self.cfg)
        self.flash("Settings reset ✓")

    # -------------------------------------------------------- key capture
    def begin_capture(self, btn, setter):
        if not self.engine.ok:
            return
        if self.capture:
            self.capture[0].set_capturing(False)
        fw = QApplication.focusWidget()
        if fw:
            fw.clearFocus()  # don't let the key also type into a spinbox
        self.capture = (btn, setter)
        self.engine.capturing = True
        btn.set_capturing(True)

    def end_capture(self, spec):
        btn, setter = self.capture
        self.capture = None
        self.engine.capturing = False
        btn.set_capturing(False)
        if spec != "key:esc":  # plain Esc cancels
            setter(spec)
        self.update_derived()

    # -------------------------------------------------------- hotkeys
    def on_key(self, spec, pressed):
        """Turn raw (auto-repeating, possibly bouncy) events into clean down/up edges."""
        if pressed:
            t = self._release_timers.pop(spec, None)
            if t:            # X11 auto-repeat sends release+press pairs: still held
                t.stop()
                return
            if spec in self._down:
                return       # auto-repeat
            self._down.add(spec)
            self.on_edge(spec, True)
        elif spec in self._down and spec not in self._release_timers:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(35)
            t.timeout.connect(lambda s=spec: self._released(s))
            self._release_timers[spec] = t
            t.start()

    def _released(self, spec):
        self._release_timers.pop(spec, None)
        self._down.discard(spec)
        self.on_edge(spec, False)

    def held_mods(self, exclude=None) -> set:
        mods = {mod_of(s) for s in self._down}
        mods.discard(None)
        mods.discard(exclude)
        return mods

    def on_edge(self, spec, down):
        if self.capture:
            self.capture_edge(spec, down)
            return
        hotkeys = {"panic": self.cfg["app"]["panic"],
                   "click": self.cfg["click"]["hotkey"], "key": self.cfg["key"]["hotkey"]}
        if down:
            full = make_combo(self.held_mods(exclude=mod_of(spec)), spec)
            hits = [n for n, h in hotkeys.items() if h == full]
            if not hits:  # a plain hotkey still works while you hold e.g. Shift to sprint
                hits = [n for n, h in hotkeys.items() if h == spec]
        else:  # releasing the main key ends a Hold, whichever modifier went first
            hits = [n for n, h in hotkeys.items() if split_combo(h)[1] == spec]
        if "panic" in hits:
            if down:
                self.engine.stop_all()
                self.flash("Panic! Everything stopped.")
            return
        for which in hits:
            if self.cfg[which]["trigger"] == "toggle":
                if down:
                    self.toggle(which)
            elif down:
                self.start(which)
            else:
                self.stop(which)

    def capture_edge(self, spec, down):
        """While binding: modifiers build up a combo, the first other key/button finishes it."""
        btn = self.capture[0]
        mod = mod_of(spec)
        if down:
            if mod:
                btn.setText(" + ".join(MOD_LABELS[m] for m in MOD_ORDER if m in self.held_mods()) + " + …")
            else:
                self.end_capture(make_combo(self.held_mods(), spec))
        elif mod:  # let go of a modifier without pressing anything else: bind it alone
            self.end_capture(spec)

    # -------------------------------------------------------- start/stop
    def is_on(self, which):
        return self.engine.clicker_on if which == "click" else self.engine.keyer_on

    def start(self, which):
        self.engine.start_clicker() if which == "click" else self.engine.start_keyer()

    def stop(self, which):
        self.engine.stop_clicker() if which == "click" else self.engine.stop_keyer()
        self.refresh_state()

    def toggle(self, which, from_ui=False):
        if not self.engine.ok:
            return
        if self.is_on(which):
            self.stop(which)
        else:
            self.start(which)
            if from_ui and self.cfg["app"]["minimize"]:
                self.hide() if self.tray.isVisible() else self.showMinimized()

    def refresh_state(self):
        e = self.engine
        self.orb_click.set_running(e.clicker_on and not e._click_stop.is_set())
        self.orb_key.set_running(e.keyer_on and not e._key_stop.is_set())
        if hasattr(self, "tray"):
            c_on, k_on = self.orb_click.running, self.orb_key.running
            self.act_click.setText("Stop clicker" if c_on else "Start clicker")
            self.act_key.setText("Stop key hold" if k_on else "Start key hold")
            self.act_stop.setEnabled(c_on or k_on)
            active = c_on or k_on
            if active != getattr(self, "_tray_active", None):
                self._tray_active = active
                self.tray.setIcon(self._tray_icons[active])
        self.refresh_status()

    def flash(self, msg, secs=2.5):
        self._flash = msg
        self._flash_until = time.monotonic() + secs
        self.refresh_status()

    def refresh_status(self):
        if SHOW_REQUEST.exists():  # another launch asked us to come forward
            try:
                SHOW_REQUEST.unlink()
            except OSError:
                pass
            self.show_window()
        e = self.engine
        if not e.ok:
            txt, col = "Input backend unavailable: " + (PYNPUT_ERROR or "?")[:80], "#e0552f"
        elif self._flash and time.monotonic() < self._flash_until:
            txt, col = self._flash, "#f0a92e"
        else:
            parts = []
            if not e.clicker_on:
                self._rate_samples.clear()
            if e.clicker_on:
                parts.append(f"clicking · {e.clicks:,} clicks{self._live_rate(e.clicks)}")
            if e.keyer_on:
                k = self.cfg["key"]
                what = spec_label(k["key"]) if k["target"] == "key" else {"left": "LMB", "right": "RMB", "middle": "MMB"}[k["target"]]
                parts.append(f"holding {what}" if k["mode"] == "hold" else f"spamming {what} · {e.presses:,}")
            self.status_text.setToolTip("")
            if parts and self._target_is_admin():
                txt, col = "⚠ That window runs as admin: run AeroClick as admin too", "#e0552f"
                self.status_text.setToolTip(
                    "The window you're sending input to runs as administrator, and Windows\n"
                    "silently blocks input from normal apps to admin apps. Right-click\n"
                    "AeroClick → Run as administrator to fix it.")
            elif parts:
                txt, col = "  ·  ".join(parts), "#4fd12a"
            else:
                txt, col = f"Ready  ·  panic key {spec_label(self.cfg['app']['panic'])}", "#3aaee8"
        if self._pick_left:
            txt, col = f"Hover your target… capturing in {self._pick_left}", "#f0a92e"
        self.status_text.setText(txt)
        self.status_dot.setPixmap(self._dot(col))
        tip = f"{APP_NAME}: {txt}"
        if hasattr(self, "tray") and tip != getattr(self, "_tray_tip", None):
            self._tray_tip = tip
            self.tray.setToolTip(tip)
        # keep the engine's idea of "our own window" up to date (in pynput coords)
        if not self.isVisible() or self.isMinimized():
            self.engine.own_rect = (0, 0, 0, 0)  # not on screen: nothing to protect
        else:
            g = self.geometry()
            dpr = self.devicePixelRatioF() if sys.platform == "win32" else 1.0
            self.engine.own_rect = (g.x() * dpr, g.y() * dpr, g.width() * dpr, g.height() * dpr)
        if sys.platform == "win32" and not self.engine.own_hwnd:
            self.engine.own_hwnd = int(self.winId())

    def _target_is_admin(self) -> bool:
        """foreground_runs_as_admin(), checked at most once a second."""
        now = time.monotonic()
        if now - getattr(self, "_admin_checked", 0) > 1.0:
            self._admin_checked = now
            self._admin_cached = foreground_runs_as_admin()
        return self._admin_cached

    def _live_rate(self, clicks) -> str:
        """Clicks actually sent per second, measured over the last second."""
        now = time.monotonic()
        samples = self._rate_samples
        if samples and clicks < samples[-1][1]:  # clicker restarted
            samples.clear()
        samples.append((now, clicks))
        while samples and now - samples[0][0] > 1.0:
            samples.pop(0)
        span = now - samples[0][0]
        if span < 0.5:
            return ""
        return f" · {(clicks - samples[0][1]) / span:,.0f}/s"

    def _dot(self, col):
        key = ("dot", col)
        cache = self.__dict__.setdefault("_dots", {})
        if key not in cache:
            pm = QPixmap(24, 24)
            pm.setDevicePixelRatio(2)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            c = QColor(col)
            paint_gloss_sphere(p, QRectF(0.5, 0.5, 11, 11), c.darker(160), c, c.lighter(160))
            p.end()
            cache[key] = pm
        return cache[key]

    # -------------------------------------------------------- pick position
    def start_pick(self):
        if not self.engine.ok:
            return
        self._pick_left = 3
        self.pick_btn.setText("3…")
        self.pick_btn.setEnabled(False)
        self._pick_timer.start()
        self.refresh_status()

    def _pick_tick(self):
        self._pick_left -= 1
        if self._pick_left > 0:
            self.pick_btn.setText(f"{self._pick_left}…")
            self.refresh_status()
            return
        self._pick_timer.stop()
        x, y = (int(v) for v in self.engine.ms.position)
        self.sp_x.setValue(x)
        self.sp_y.setValue(y)
        self.seg_pos.set_value("fixed")
        self.set("click", "pos", "fixed")
        self.pick_btn.setText("Pick")
        self.pick_btn.setEnabled(True)
        self.flash(f"Position captured: {x}, {y}")

    # -------------------------------------------------------- background
    def _tick_bubbles(self):
        self._t += 0.033
        w, h = self.width() - 2 * SHADOW, self.height() - 2 * SHADOW
        region = QRegion()
        for b in self.bubbles:
            x0, y0 = b.pos(self._t - 0.033)
            b.y -= b.vy
            if b.y < -b.r - 4:
                nb = Bubble(w, h, anywhere=False)
                b.x, b.y, b.r, b.vy, b.phase, b.amp = nb.x, nb.y, nb.r, nb.vy, nb.phase, nb.amp
            x1, y1 = b.pos(self._t)
            pad = b.r + 3
            region += QRectF(min(x0, x1) - pad + SHADOW, min(y0, y1) - pad + SHADOW,
                             abs(x1 - x0) + 2 * pad, abs(y1 - y0) + 2 * pad).toAlignedRect()
        self.update(region)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(SHADOW, SHADOW, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW)
        radius = 22

        # soft window shadow
        p.setPen(Qt.NoPen)
        for i in range(SHADOW, 0, -1):
            a = int(34 * (1 - i / SHADOW) ** 2)
            p.setBrush(QColor(0, 40, 80, a))
            p.drawRoundedRect(body.adjusted(-i, -i + 3, i, i + 3), radius + i, radius + i)

        clip = QPainterPath()
        clip.addRoundedRect(body, radius, radius)
        p.setClipPath(clip)
        w, h, x0, y0 = body.width(), body.height(), body.left(), body.top()

        # sky
        sky = QLinearGradient(0, y0, 0, y0 + h)
        sky.setColorAt(0.0, QColor("#1a8fd6"))
        sky.setColorAt(0.35, QColor("#6ccaf5"))
        sky.setColorAt(0.75, QColor("#c9f0ff"))
        sky.setColorAt(1.0, QColor("#effcff"))
        p.fillRect(body, sky)

        # sun glare top-right
        sun = QRadialGradient(QPointF(x0 + w * 0.88, y0 + 30), w * 0.55)
        sun.setColorAt(0, QColor(255, 255, 255, 200))
        sun.setColorAt(0.25, QColor(255, 255, 240, 80))
        sun.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(body, sun)

        # aurora swooshes
        for k, (yy, amp, alpha, thick) in enumerate(((0.30, 60, 70, 46), (0.40, -45, 50, 30), (0.52, 35, 40, 60))):
            path = QPainterPath()
            path.moveTo(x0 - 20, y0 + h * yy)
            path.cubicTo(x0 + w * 0.3, y0 + h * yy - amp, x0 + w * 0.6, y0 + h * yy + amp,
                         x0 + w + 20, y0 + h * yy - amp * 0.4)
            grad = QLinearGradient(x0, 0, x0 + w, 0)
            grad.setColorAt(0, QColor(255, 255, 255, 0))
            grad.setColorAt(0.5, QColor(255, 255, 255, alpha))
            grad.setColorAt(1, QColor(255, 255, 255, 0))
            p.setPen(QPen(grad, thick, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        # rolling green hills
        p.setPen(Qt.NoPen)
        for (base, amp, c1, c2) in ((0.80, 30, "#a6ec6c", "#4fb52d"), (0.88, 22, "#7fdc48", "#2f9a1e")):
            hill = QPainterPath()
            hill.moveTo(x0, y0 + h)
            hill.lineTo(x0, y0 + h * base)
            hill.cubicTo(x0 + w * 0.35, y0 + h * base - amp, x0 + w * 0.6, y0 + h * base + amp,
                         x0 + w, y0 + h * base - amp * 0.6)
            hill.lineTo(x0 + w, y0 + h)
            hill.closeSubpath()
            hg = QLinearGradient(0, y0 + h * base - amp, 0, y0 + h)
            hg.setColorAt(0, QColor(c1))
            hg.setColorAt(1, QColor(c2))
            p.setBrush(hg)
            p.drawPath(hill)
            # glossy rim on the hill top
            p.setPen(QPen(QColor(255, 255, 255, 90), 2))
            p.setBrush(Qt.NoBrush)
            rim = QPainterPath()
            rim.moveTo(x0, y0 + h * base)
            rim.cubicTo(x0 + w * 0.35, y0 + h * base - amp, x0 + w * 0.6, y0 + h * base + amp,
                        x0 + w, y0 + h * base - amp * 0.6)
            p.drawPath(rim)
            p.setPen(Qt.NoPen)

        # bubbles
        for b in self.bubbles:
            bx, by = b.pos(self._t)
            c = QPointF(bx + x0, by + y0)
            g = QRadialGradient(c, b.r)
            g.setColorAt(0.0, QColor(255, 255, 255, 10))
            g.setColorAt(0.72, QColor(255, 255, 255, 35))
            g.setColorAt(0.93, QColor(255, 255, 255, 150))
            g.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(g)
            p.drawEllipse(c, b.r, b.r)
            spec = QRadialGradient(QPointF(c.x() - b.r * 0.38, c.y() - b.r * 0.42), b.r * 0.35)
            spec.setColorAt(0, QColor(255, 255, 255, 220))
            spec.setColorAt(1, QColor(255, 255, 255, 0))
            p.setBrush(spec)
            p.drawEllipse(QPointF(c.x() - b.r * 0.38, c.y() - b.r * 0.42), b.r * 0.35, b.r * 0.35)

        # glass top-band sheen across the title area
        sheen = QLinearGradient(0, y0, 0, y0 + 46)
        sheen.setColorAt(0, QColor(255, 255, 255, 120))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(x0, y0, w, 46), sheen)

        # window rim
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 200), 1.2))
        p.drawRoundedRect(body.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        p.setPen(QPen(QColor(10, 80, 140, 110), 1))
        p.drawRoundedRect(body.adjusted(-0.5, -0.5, 0.5, 0.5), radius + 0.5, radius + 0.5)

    # -------------------------------------------------------- window dragging
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < SHADOW + 48:
            handle = self.windowHandle()
            if handle:
                handle.startSystemMove()
        fw = QApplication.focusWidget()
        if fw:
            fw.clearFocus()
        super().mousePressEvent(e)

    # -------------------------------------------------------- updates
    def auto_check(self):
        if self.cfg["app"]["auto_update"] and not self.updater.latest:
            self.updater.check()

    def on_update_message(self, msg):
        self.flash(msg, 4)

    def on_update_progress(self, percent):
        self.update_btn.setText(f"Downloading {percent}%")

    def on_update_found(self, version):
        self.update_btn.setText(f"✨ Update to v{version}")
        self.update_btn.setToolTip("Downloads the new version, swaps it in and restarts AeroClick"
                                   if install_mode() else "Opens the download page")
        self.update_btn.show()
        if self.tray.isVisible() and not self.isVisible():
            self._tray_message = "update"
            self.tray.showMessage(APP_NAME, f"Version {version} is available! Click here to update.",
                                  self._tray_icons[False], 8000)

    def start_update(self):
        if not install_mode():  # running from source / not Windows: just show the page
            QDesktopServices.openUrl(QUrl(RELEASES_PAGE))
            return
        self.engine.stop_all()
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Downloading…")
        self.updater.install()

    def on_update_failed(self, why):
        self.update_btn.setEnabled(True)
        self.update_btn.setText("✨ Update")
        self.flash(f"Update failed: {why}. Opening the download page…", 5)
        QDesktopServices.openUrl(QUrl(RELEASES_PAGE))

    # -------------------------------------------------------- system tray
    def _build_tray(self):
        self._tray_icons = {False: make_tray_icon(False), True: make_tray_icon(True)}
        self.tray = QSystemTrayIcon(self._tray_icons[False], self)
        self._tray_active = False
        menu = QMenu(self)
        self.act_show = menu.addAction("Show AeroClick")
        self.act_show.triggered.connect(self.toggle_window)
        menu.addSeparator()
        self.act_click = menu.addAction("Start clicker", lambda: self.toggle("click"))
        self.act_key = menu.addAction("Start key hold", lambda: self.toggle("key"))
        self.act_stop = menu.addAction("Stop everything", self.engine.stop_all)
        menu.addSeparator()
        menu.addAction("Quit AeroClick", self.quit_app)
        menu.aboutToShow.connect(
            lambda: self.act_show.setText("Hide AeroClick" if self.isVisible() else "Show AeroClick"))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.messageClicked.connect(self._tray_message_clicked)
        self._tray_message = None

    def _tray_message_clicked(self):
        kind, self._tray_message = self._tray_message, None
        if kind == "update" and self.updater.latest and not self.updater.busy:
            self.show_window()
            self.start_update()
        else:
            self.show_window()

    def _tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.toggle_window()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def toggle_window(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_window()

    def quit_app(self):
        self._quitting = True
        self.close()

    def closeEvent(self, e):
        a = self.cfg["app"]
        if not self._quitting and a["close_to_tray"] and self.tray.isVisible():
            e.ignore()
            self.hide()
            if not a["tray_tip_shown"]:
                a["tray_tip_shown"] = True
                self._tray_message = "tip"
                self._save_timer.start()
                self.tray.showMessage(APP_NAME, "Still here in the tray, and your hotkeys still work! "
                                      "Right-click the icon to quit.", self._tray_icons[False], 4000)
            return
        # Quitting must ALWAYS end the process, even if a cleanup step fails: PySide
        # swallows exceptions in event handlers, which would leave us silently running.
        try:
            save_cfg(self.cfg)
            self.engine.shutdown()  # releases anything we're holding down
            self.tray.hide()
            e.accept()
        finally:
            # Everything that matters is done (settings saved, held keys released, tray
            # icon gone), so exit right here. Qt's own quit() can deadlock against the
            # input hooks after a click flood on X11, and the updater waits for our exit.
            hard_exit(0)


def splash(action: str, *args):
    """Talk to the exe's splash screen, if there is one. Never raises: a missing or
    broken splash must not stop AeroClick from starting."""
    try:
        import pyi_splash
        getattr(pyi_splash, action)(*args)
    except Exception:
        pass


SHOW_REQUEST = Path(tempfile.gettempdir()) / "aeroclick-show-request"
_instance_lock = None


def claim_single_instance() -> bool:
    """False if AeroClick is already running for this user (Windows). Two copies would
    both react to every hotkey, so a second launch just brings the first one forward."""
    global _instance_lock
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        _instance_lock = k32.CreateMutexW(None, False, "Local\\AeroClick-single-instance")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def hard_exit(code: int = 0):
    """End the process right now, without any library teardown.

    On Windows even os._exit() runs every DLL's shutdown code after killing the other
    threads, which can deadlock if one of them (e.g. an input hook unhooking) held a
    lock. TerminateProcess skips all of that. Only call this once settings are saved
    and held keys are released.
    """
    for stream in (sys.stdout, sys.stderr):
        try:  # windowed exes (no console) have sys.stdout = sys.stderr = None
            if stream:
                stream.flush()
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.TerminateProcess(k32.GetCurrentProcess(), code)
        except Exception:
            pass
    os._exit(code)


def run_benchmark(app, w, out_path):
    """CI only: click a small target window at several speeds, report sent vs received.

    The timing runs on its own thread: a window flooded with clicks never gets its
    timer events on Windows (timers only fire when the queue is empty), so a QTimer
    here would never say "stop".
    """
    class Target(QWidget):
        count = 0

        def mousePressEvent(self, e):
            self.count += 1

        def mouseDoubleClickEvent(self, e):  # Qt reports every 2nd fast press as a double-click
            self.count += 1

    class Done(QObject):
        finished = Signal()
        minimize = Signal()
        focus_text = Signal()
        measure_text = Signal()

    class Helper(QObject):  # lives on the main thread, so window changes happen there
        chars = -1

        def focus_textbox(self):
            box.clear()
            box.window().show()
            box.window().raise_()
            box.window().activateWindow()
            box.setFocus()

        def measure(self):
            self.chars = len(box.text())

        def minimize_over_target(self):
            w.showNormal()
            w.setGeometry(target.geometry().adjusted(-60, -60, 300, 400))  # cover the target...
            w.showMinimized()                                            # ...then minimize

    target = Target()
    target.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
    target.setStyleSheet("background: #ffd5f0;")
    target.setGeometry(40, 40, 180, 180)
    target.show()
    w.move(400, 40)
    dpr = target.devicePixelRatioF() if sys.platform == "win32" else 1.0
    center = target.geometry().center()
    x, y = int(center.x() * dpr), int(center.y() * dpr)
    from PySide6.QtWidgets import QLineEdit
    box = QLineEdit()
    box.setWindowTitle("AeroClick key test")
    box.setGeometry(40, 300, 360, 40)
    done = Done()
    helper = Helper()
    done.minimize.connect(helper.minimize_over_target)
    done.focus_text.connect(helper.focus_textbox)
    done.measure_text.connect(helper.measure)
    # bound methods of the widgets (not a lambda) so Qt runs them on the main thread
    done.finished.connect(target.close)
    done.finished.connect(w.quit_app)
    runs = [("1 ms interval", dict(turbo=False, ms=1)),
            ("turbo 5,000 CPS", dict(turbo=True, turbo_cps=5000)),
            ("turbo 20,000 CPS", dict(turbo=True, turbo_cps=20000)),
            ("minimized on top", dict(turbo=False, ms=1))]  # AeroClick minimized right over the target
    secs = 2.0

    def work():
        lines = []
        time.sleep(1.5)
        for name, params in runs:
            if name == "minimized on top":
                # first: hold W in a focused text box, with and without key repeat
                for repeat_on in (True, False):
                    done.focus_text.emit()
                    time.sleep(0.8)
                    w.cfg["key"].update(target="key", key="char:w", mode="hold", repeat=repeat_on)
                    w.engine.start_keyer()
                    time.sleep(1.5)
                    w.engine.stop_keyer()
                    while w.engine.keyer_on:
                        time.sleep(0.01)
                    time.sleep(0.4)
                    helper.chars = -1
                    done.measure_text.emit()
                    while helper.chars < 0:
                        time.sleep(0.01)
                    n = helper.chars
                    bad = n == 0 or (sys.platform == "win32" and repeat_on and n < 3)
                    label = "hold W, repeat " + ("on" if repeat_on else "off")
                    lines.append(f"{label:>17}: typed {n} character{'s' if n != 1 else ''} in 1.5 s"
                                 + ("   FAIL: key hold didn't type" if bad else ""))

                done.minimize.emit()
                time.sleep(1.0)
            w.cfg["click"].update(pos="fixed", x=x, y=y, button="left", type="single",
                                  repeat="forever", h=0, m=0, s=0, jitter=0, **params)
            target.count = 0
            w.engine.start_clicker()
            time.sleep(secs)
            w.engine.stop_clicker()
            deadline = time.monotonic() + 10
            while w.engine.clicker_on and time.monotonic() < deadline:
                time.sleep(0.01)
            sent = w.engine.clicks
            time.sleep(2.5)  # give queued clicks time to drain
            got = target.count
            lines.append(f"{name:>17}: sent {sent / secs:>8,.0f}/s   received {got / secs:>8,.0f}/s"
                         f"   ({got:,} of {sent:,} arrived within 2.5 s of stopping)"
                         + ("   FAIL: no clicks while minimized" if name == "minimized on top" and not got else ""))
        Path(out_path).write_text("\n".join(lines), "utf-8")
        done.finished.emit()

    threading.Thread(target=work, daemon=True).start()


def main():
    if sys.platform == "win32":
        try:  # 1 ms timer resolution for accurate fast clicking
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AeroClick")
        except Exception:
            pass
        try:  # Windows 11 slows timers of minimized/hidden apps: opt out, we're an autoclicker
            import ctypes
            from ctypes import wintypes

            class _PowerThrottling(ctypes.Structure):
                _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG),
                            ("StateMask", wintypes.ULONG)]
            # control EXECUTION_SPEED (0x1) + IGNORE_TIMER_RESOLUTION (0x4), state 0 = "don't throttle"
            state = _PowerThrottling(1, 0x1 | 0x4, 0)
            k32 = ctypes.windll.kernel32
            k32.SetProcessInformation(k32.GetCurrentProcess(), 4,  # ProcessPowerThrottling
                                      ctypes.byref(state), ctypes.sizeof(state))
        except Exception:
            pass
    splash("update_text", "Warming up the bubbles…")
    args = sys.argv[1:]
    if args[:1] == ["--finish-update"] and len(args) >= 4:
        splash("close")
        finish_update(args[1], args[2], args[3])
        return
    if not claim_single_instance():
        splash("close")
        if "--startup" not in args:  # someone opened it again: bring the running one forward
            try:
                SHOW_REQUEST.write_text(str(time.time()), "utf-8")
            except OSError:
                pass
        return
    updated_from = args[args.index("--updated") + 1] if "--updated" in args[:-1] else None
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)  # hiding to the tray must not quit
    font = QFont()
    font.setFamilies(["Segoe UI", "Frutiger", "Myriad Pro", "Helvetica Neue",
                      "Ubuntu", "Noto Sans", "DejaVu Sans"])
    font.setPointSize(10)
    app.setFont(font)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    w = AeroClick()
    if "--startup" not in args:
        w.show()
    elif not w.tray.isVisible():  # launched at login: stay out of the way (in the tray if possible)
        w.showMinimized()
    splash("close")
    if updated_from:
        w.flash(f"Updated to v{APP_VERSION} ✨", 5)
        threading.Thread(target=cleanup_update, args=(updated_from,), daemon=True).start()
    if os.environ.get("AEROCLICK_BENCH"):
        run_benchmark(app, w, os.environ["AEROCLICK_BENCH"])
    smoke = os.environ.get("AEROCLICK_SMOKETEST")
    if smoke:  # used by CI to prove the built exe really works on Windows
        def report(result):
            Path(smoke).write_text(result, "utf-8")
            w.quit_app()

        def health():
            e = w.engine
            if not e.ok:
                return f"input backend failed: {PYNPUT_ERROR}"
            if not (e.listener.is_alive() and e.mlistener.is_alive()):
                return "a global input hook did not start"
            try:
                import ssl
                ssl.create_default_context()
            except Exception as exc:
                return f"HTTPS (needed for updates) is broken: {exc}"
            return "ok"

        if os.environ.get("AEROCLICK_UPDATE_TEST"):
            if updated_from:  # we are the freshly installed copy: the update worked
                QTimer.singleShot(1500, lambda: report("updated-ok" if health() == "ok" else health()))
            else:             # find the fake "new version", install it, and let it restart us
                class UpdateTest(QObject):  # bound methods: run on the main thread
                    def found(self, v):
                        w.start_update()

                    def failed(self, why):
                        report(f"update failed: {why}")

                    def message(self, m):
                        report(f"update check: {m}")
                w._update_test = t = UpdateTest()
                w.updater.found.connect(t.found)
                w.updater.failed.connect(t.failed)
                w.updater.message.connect(t.message)
                w.updater.check(manual=True)
        else:
            QTimer.singleShot(2500, lambda: report(health()))
    code = app.exec()
    # By now settings are saved and held keys released (closeEvent). Skip Python's teardown
    # of Qt + the input hooks: it can hang on X11, and the updater waits for us to exit.
    hard_exit(code)


if __name__ == "__main__":
    main()
