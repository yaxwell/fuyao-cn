# -*- coding: utf-8 -*-
"""动作执行：鼠标、键盘、剪贴板、打开应用。

- macOS：CoreGraphics 事件（ctypes），中文输入走剪贴板 ⌘V；
- Windows：user32 SendInput/mouse_event（ctypes），中文走 Unicode 剪贴板 Ctrl+V；
- Linux/国产系统：X11 用 libX11 + XTest（ctypes），Wayland 用 ydotool；
- 演练模式绝不注入任何事件。

零第三方 Python 依赖；只使用操作系统自带库与命令。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .commands import Command, MODIFIERS
from .types import ActionResult, Frame
from .util import decode_process_output, is_wayland, platform_key, run_cmd


@dataclass
class BackendInfo:
    name: str = "none"
    available: bool = False
    can_click: bool = False
    can_type: bool = False
    can_key: bool = False
    can_clipboard: bool = False
    note: str = ""


class InputBackend:
    info = BackendInfo()

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        raise NotImplementedError

    def double(self, x: float, y: float) -> None:
        raise NotImplementedError

    def move(self, x: float, y: float) -> None:
        raise NotImplementedError

    def drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        raise NotImplementedError

    def scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        raise NotImplementedError

    def type_text(self, text: str) -> None:
        raise NotImplementedError

    def press(self, combo: str) -> None:
        raise NotImplementedError

    def open_target(self, target: str) -> None:
        raise NotImplementedError

    def front_app(self) -> str:
        return ""


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------


class MacBackend(InputBackend):
    # 键码表（Carbon/Quartz 虚拟键码）
    KEYCODES = {
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
        "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
        "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
        "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33,
        "i": 34, "p": 35, "return": 36, "l": 37, "j": 38, "'": 39, "k": 40,
        ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
        "tab": 48, "space": 49, "`": 50, "backspace": 51, "delete": 51, "esc": 53,
        "cmd": 55, "shift": 56, "capslock": 57, "alt": 58, "ctrl": 59,
        "rightshift": 60, "rightalt": 61, "rightctrl": 62, "fn": 63,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
        "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
        "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
        "left": 123, "right": 124, "down": 125, "up": 126,
    }
    FLAGS = {"shift": 1 << 17, "ctrl": 1 << 18, "alt": 1 << 19, "cmd": 1 << 20, "fn": 1 << 23}

    def __init__(self) -> None:
        self.cg = None
        self.cf = None
        try:
            self.cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            self._setup()
            self.info = BackendInfo(
                name="macOS CoreGraphics",
                available=True,
                can_click=True,
                can_type=True,
                can_key=True,
                can_clipboard=True,
                note="首次使用需在系统设置中授予“辅助功能”和“屏幕录制”权限。",
            )
        except Exception as exc:
            self.info = BackendInfo(name="macOS", available=False, note=str(exc))

    def _setup(self) -> None:
        cg = self.cg
        assert cg is not None
        cg.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
        ]
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        cg.CGEventCreateScrollWheelEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32,
        ]
        cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        cg.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
        cg.CGEventSetLocation.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.cf.CFRelease.argtypes = [ctypes.c_void_p]

    def _point(self, x: float, y: float) -> Any:
        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        return CGPoint(float(x), float(y))

    def _post_mouse(self, event_type: int, x: float, y: float, button: int,
                    click_state: int = 1) -> None:
        ev = self.cg.CGEventCreateMouseEvent(None, event_type, ctypes.byref(self._point(x, y)), button)
        if not ev:
            raise RuntimeError("无法创建鼠标事件")
        try:
            self.cg.CGEventSetIntegerValueField(ev, 1, click_state)  # kCGMouseEventClickState
            self.cg.CGEventPost(0, ev)  # kCGHIDEventTap
        finally:
            self.cf.CFRelease(ev)

    def _button_ids(self, button: str) -> Tuple[int, int, int, int]:
        if button == "right":
            return 3, 4, 1, 6
        if button == "middle":
            return 25, 26, 2, 27
        return 1, 2, 0, 6

    def move(self, x: float, y: float) -> None:
        self._post_mouse(5, x, y, 0)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        down, up, button_id, _ = self._button_ids(button)
        self._post_mouse(5, x, y, 0)
        for i in range(max(1, count)):
            self._post_mouse(down, x, y, button_id, click_state=i + 1)
            self._post_mouse(up, x, y, button_id, click_state=i + 1)
            if i + 1 < count:
                time.sleep(0.06)
        time.sleep(0.03)

    def double(self, x: float, y: float) -> None:
        self.click(x, y, "left", 2)

    def drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        down, up, button_id, dragged = self._button_ids("left")
        self._post_mouse(5, x1, y1, 0)
        self._post_mouse(down, x1, y1, button_id)
        steps = 12
        for i in range(1, steps + 1):
            t = i / float(steps)
            self._post_mouse(dragged, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, button_id)
            time.sleep(0.012)
        self._post_mouse(up, x2, y2, button_id)

    def scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        self._post_mouse(5, x, y, 0)
        # 像素单位；macOS 正值为向上，命令 dy>0 表示向下
        ev = self.cg.CGEventCreateScrollWheelEvent(None, 0, 2, int(-dy), int(dx))
        if not ev:
            raise RuntimeError("无法创建滚轮事件")
        try:
            self.cg.CGEventPost(0, ev)
        finally:
            self.cf.CFRelease(ev)

    def _key(self, keycode: int, down: bool, flags: int = 0) -> None:
        ev = self.cg.CGEventCreateKeyboardEvent(None, keycode, bool(down))
        if not ev:
            raise RuntimeError("无法创建键盘事件")
        try:
            if flags:
                self.cg.CGEventSetFlags(ev, flags)
            self.cg.CGEventPost(0, ev)
        finally:
            self.cf.CFRelease(ev)

    def press(self, combo: str) -> None:
        parts = combo.lower().split("+")
        keys = [p for p in parts if p]
        if not keys:
            raise ValueError("组合键为空")
        main = keys[-1]
        mods = [k for k in keys[:-1] if k in self.FLAGS]
        if main not in self.KEYCODES:
            raise ValueError("不支持的按键：%s" % main)
        flags = 0
        for mod in mods:
            flags |= self.FLAGS[mod]
        self._key(self.KEYCODES[main], True, flags)
        self._key(self.KEYCODES[main], False, flags)

    def _clipboard_get(self) -> Optional[str]:
        try:
            proc = run_cmd(["pbpaste"], timeout=5)
            if proc.returncode == 0:
                return proc.stdout.decode("utf-8", "replace")
        except Exception:
            pass
        return None

    def _clipboard_set(self, text: str) -> bool:
        try:
            proc = run_cmd(["pbcopy"], timeout=8, input_bytes=text.encode("utf-8"))
            return proc.returncode == 0
        except Exception:
            return False

    def type_text(self, text: str) -> None:
        if not text:
            return
        old = self._clipboard_get()
        if not self._clipboard_set(text):
            raise RuntimeError("无法写入剪贴板，中文输入需要剪贴板权限")
        time.sleep(0.05)
        self.press("cmd+v")
        time.sleep(0.08)
        if old is not None:
            def restore() -> None:
                time.sleep(0.35)
                self._clipboard_set(old)

            threading.Thread(target=restore, daemon=True).start()

    def open_target(self, target: str) -> None:
        target = target.strip()
        # 先按应用打开，再按网址/路径打开
        if not any(sep in target for sep in ("://", "/", "\\", ".")):
            proc = run_cmd(["open", "-a", target], timeout=10)
            if proc.returncode == 0:
                return
        proc = run_cmd(["open", target], timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(decode_process_output(proc.stderr)[:300] or "打开失败")

    def front_app(self) -> str:
        try:
            proc = run_cmd(
                ["osascript", "-e",
                 'tell application "System Events" to get name of first application process whose frontmost is true'],
                timeout=5,
            )
            return decode_process_output(proc.stdout).strip()
        except Exception:
            return ""


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


class WinBackend(InputBackend):
    VK = {
        "backspace": 0x08, "tab": 0x09, "return": 0x0D, "enter": 0x0D, "shift": 0x10,
        "ctrl": 0x11, "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B,
        "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
        "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "printscreen": 0x2C,
        "insert": 0x2D, "delete": 0x2E, "win": 0x5B, "menu": 0x5D,
        "cmd": 0x5B, "command": 0x5B, "super": 0x5B, "meta": 0x5B, "windows": 0x5B,
        "control": 0x11, "option": 0x12, "escape": 0x1B, "del": 0x2E,
        "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
        "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    }
    EXTENDED = {"left", "up", "right", "down", "home", "end", "pageup", "pagedown",
                "insert", "delete", "printscreen", "menu", "win", "cmd", "command",
                "super", "meta", "windows"}

    def __init__(self) -> None:
        self.user32 = None
        self.kernel32 = None
        try:
            self.user32 = ctypes.windll.user32
            self.kernel32 = ctypes.windll.kernel32
            self._setup_ctypes()
            try:
                self.user32.SetProcessDPIAware()
            except Exception:
                pass
            self.info = BackendInfo(
                name="Windows user32",
                available=True,
                can_click=True,
                can_type=True,
                can_key=True,
                can_clipboard=True,
                note="如目标程序以管理员身份运行，请同样以管理员身份启动扶摇。",
            )
        except Exception as exc:
            self.info = BackendInfo(name="Windows", available=False, note=str(exc))

    def _setup_ctypes(self) -> None:
        """64 位 Windows 必须声明指针宽度的参数/返回值，否则句柄会被截断成 32 位。"""
        u = self.user32
        k = self.kernel32
        u.SetProcessDPIAware.restype = ctypes.c_int
        u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        u.SetCursorPos.restype = ctypes.c_int
        u.mouse_event.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ]
        u.mouse_event.restype = None
        u.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_void_p]
        u.keybd_event.restype = None
        u.OpenClipboard.argtypes = [ctypes.c_void_p]
        u.OpenClipboard.restype = ctypes.c_int
        u.EmptyClipboard.argtypes = []
        u.EmptyClipboard.restype = ctypes.c_int
        u.CloseClipboard.argtypes = []
        u.CloseClipboard.restype = ctypes.c_int
        u.SetClipboardData.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        u.SetClipboardData.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes = [ctypes.c_uint32, ctypes.c_size_t]
        k.GlobalAlloc.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.restype = ctypes.c_int
        k.GlobalFree.argtypes = [ctypes.c_void_p]
        k.GlobalFree.restype = ctypes.c_void_p
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = ctypes.c_void_p
        u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int

    def _mouse(self, flags: int, x: Optional[float] = None, y: Optional[float] = None,
               data: int = 0) -> None:
        if x is not None and y is not None:
            self.user32.SetCursorPos(int(round(x)), int(round(y)))
        self.user32.mouse_event(flags, 0, 0, data & 0xFFFFFFFF, 0)

    def move(self, x: float, y: float) -> None:
        self.user32.SetCursorPos(int(round(x)), int(round(y)))

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.move(x, y)
        time.sleep(0.02)
        for _ in range(max(1, count)):
            if button == "right":
                self._mouse(0x0008)
                self._mouse(0x0010)
            elif button == "middle":
                self._mouse(0x0020)
                self._mouse(0x0040)
            else:
                self._mouse(0x0002)
                self._mouse(0x0004)
            time.sleep(0.05)

    def double(self, x: float, y: float) -> None:
        self.click(x, y, "left", 2)

    def drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.move(x1, y1)
        self._mouse(0x0002)
        for i in range(1, 13):
            t = i / 12.0
            self.move(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            time.sleep(0.012)
        self._mouse(0x0004)

    def scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        self.move(x, y)
        clicks = int(round(dy / 120.0)) or (1 if dy > 0 else -1 if dy < 0 else 0)
        # Windows 滚轮正值为向上；命令里 dy>0 表示向下，所以取反
        for _ in range(abs(clicks)):
            self._mouse(0x0800, data=-120 if clicks > 0 else 120)
            time.sleep(0.01)
        if dx:
            hclicks = int(round(dx / 120.0)) or (1 if dx > 0 else -1)
            for _ in range(abs(hclicks)):
                self._mouse(0x1000, data=120 if hclicks > 0 else -120)

    def _vk(self, key: str) -> int:
        if len(key) == 1:
            ch = key.upper()
            if "A" <= ch <= "Z":
                return ord(ch)
            if "0" <= ch <= "9":
                return ord(ch)
        if key in self.VK:
            return self.VK[key]
        raise ValueError("不支持的按键：%s" % key)

    def press(self, combo: str) -> None:
        keys = [k for k in combo.lower().split("+") if k]
        if not keys:
            raise ValueError("组合键为空")
        main = keys[-1]
        mods = keys[:-1]
        down_flags = 0
        for mod in mods:
            vk = self._vk(mod)
            ext = 0x0001 if mod in self.EXTENDED else 0
            self.user32.keybd_event(vk, 0, ext, 0)
        vk = self._vk(main)
        ext = 0x0001 if main in self.EXTENDED else 0
        self.user32.keybd_event(vk, 0, ext, 0)
        self.user32.keybd_event(vk, 0, ext | 0x0002, 0)
        for mod in reversed(mods):
            vk = self._vk(mod)
            ext = 0x0001 if mod in self.EXTENDED else 0
            self.user32.keybd_event(vk, 0, ext | 0x0002, 0)

    # Unicode 剪贴板（纯 ctypes，避免中文被 PowerShell 编码破坏）
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    def _clipboard_set(self, text: str) -> bool:
        opened = False
        handle = None
        try:
            if not self.user32.OpenClipboard(None):
                return False
            opened = True
            if not self.user32.EmptyClipboard():
                return False
            data = (text + "\x00").encode("utf-16-le")
            handle = self.kernel32.GlobalAlloc(self.GMEM_MOVEABLE, len(data))
            if not handle:
                return False
            ptr = self.kernel32.GlobalLock(handle)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                self.kernel32.GlobalUnlock(handle)
            if not self.user32.SetClipboardData(self.CF_UNICODETEXT, handle):
                return False
            handle = None  # 所有权已交给系统剪贴板
            return True
        except Exception:
            return False
        finally:
            if handle:
                try:
                    self.kernel32.GlobalFree(handle)
                except Exception:
                    pass
            if opened:
                try:
                    self.user32.CloseClipboard()
                except Exception:
                    pass

    def type_text(self, text: str) -> None:
        if not text:
            return
        if not self._clipboard_set(text):
            raise RuntimeError("无法写入剪贴板")
        time.sleep(0.05)
        self.press("ctrl+v")

    @staticmethod
    def _find_start_menu_shortcut(name: str) -> Optional[str]:
        """在开始菜单里找中文应用快捷方式（如“微信”“企业微信”“钉钉”）。"""
        roots = []
        for env in ("APPDATA", "PROGRAMDATA"):
            base = os.environ.get(env)
            if base:
                roots.append(os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs"))
        needle = name.strip().casefold()
        if not needle:
            return None
        exact: Optional[str] = None
        partial: Optional[str] = None
        for root in roots:
            if not os.path.isdir(root):
                continue
            for dirpath, _dirnames, filenames in os.walk(root):
                for fn in filenames:
                    if not fn.lower().endswith((".lnk", ".url", ".appref-ms")):
                        continue
                    stem = os.path.splitext(fn)[0].casefold()
                    full = os.path.join(dirpath, fn)
                    if stem == needle:
                        exact = exact or full
                    elif needle in stem:
                        partial = partial or full
                if exact:
                    return exact
        return exact or partial

    def open_target(self, target: str) -> None:
        target = target.strip()
        if not target:
            raise RuntimeError("打开目标为空")
        try:
            # ShellExecute 系（os.startfile）支持网址、文件路径、已注册应用名
            try:
                os.startfile(os.path.expanduser(target))  # type: ignore[attr-defined]
                return
            except OSError:
                pass
            # 中文应用名通常不在 PATH / App Paths 里，转而匹配开始菜单快捷方式
            if "://" not in target and not os.path.exists(os.path.expanduser(target)):
                shortcut = self._find_start_menu_shortcut(target)
                if shortcut:
                    os.startfile(shortcut)  # type: ignore[attr-defined]
                    return
                # 最后才退回 cmd start；先拒绝会被 cmd 解释的元字符，避免命令注入
                if not re.match(r"^[\w\u4e00-\u9fff ._\-]+$", target, re.UNICODE):
                    raise OSError("包含不安全字符，拒绝交给 cmd 解析")
                subprocess.Popen(
                    ["cmd", "/c", "start", "", target],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return
            raise OSError("系统无法打开该目标")
        except Exception as exc:
            raise RuntimeError("打开失败：%s" % exc)

    def front_app(self) -> str:
        try:
            hwnd = self.user32.GetForegroundWindow()
            if not hwnd:
                return ""
            buf = ctypes.create_unicode_buffer(512)
            self.user32.GetWindowTextW(hwnd, buf, 512)
            return buf.value.strip()
        except Exception:
            return ""


# ---------------------------------------------------------------------------
# Linux / 国产系统
# ---------------------------------------------------------------------------


def _find_desktop_entry(name: str) -> Optional[str]:
    """按中文/英文应用名在 XDG applications 目录里匹配 .desktop 文件，返回完整路径。

    国产 Linux（UOS / 麒麟 / deepin）的微信、钉钉、WPS 等大多只有中文 Name，
    直接 xdg-open “微信” 往往失败，匹配到 .desktop 后再交给 gtk-launch / gio launch。
    """
    wanted = name.strip().casefold()
    if wanted.endswith(".desktop"):
        wanted = wanted[:-8]
    if not wanted:
        return None
    roots: List[str] = [
        os.path.expanduser("~/.local/share/applications"),
        "/usr/local/share/applications",
        "/usr/share/applications",
        "/var/lib/flatpak/exports/share/applications",
        os.path.expanduser("~/.local/share/flatpak/exports/share/applications"),
        "/var/lib/snapd/desktop/applications",
    ]
    # 按 os.pathsep 切分（POSIX 为 ":"，Windows 为 ";"）：Windows 盘符路径自带冒号，硬编码 ":" 会把 C:\ 截断。
    for extra in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(os.pathsep):
        if extra.strip():
            roots.append(os.path.join(extra.strip(), "applications"))
    seen = set()
    partial: Optional[str] = None
    for root in roots:
        real = os.path.realpath(root)
        if real in seen or not os.path.isdir(root):
            continue
        seen.add(real)
        try:
            filenames = sorted(os.listdir(root))
        except OSError:
            continue
        for fn in filenames:
            if not fn.endswith(".desktop"):
                continue
            path = os.path.join(root, fn)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read(65536)
            except OSError:
                continue
            names: List[str] = []
            hidden = False
            in_entry = False
            for raw in text.splitlines():
                line = raw.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                value = value.strip().casefold()
                if key in ("Name", "Name[zh_CN]", "Name[zh_TW]", "Name[zh_HK]") or key.startswith("Name[zh"):
                    if value:
                        names.append(value)
                elif key == "Hidden" and value == "true":
                    hidden = True
                elif key == "NoDisplay" and value == "true":
                    hidden = True
            if hidden:
                continue
            file_id = fn[:-8].casefold()
            if file_id == wanted or wanted in names:
                return path
            if partial is None and any(wanted in n for n in names):
                partial = path
    return partial


class LinuxBackend(InputBackend):
    """X11 使用 XTest；Wayland 使用 ydotool（需安装并运行 ydotoold）。"""

    X11_KEYSYM = {
        "return": "Return", "enter": "Return", "tab": "Tab", "esc": "Escape",
        "space": "space", "backspace": "BackSpace", "delete": "Delete",
        "up": "Up", "down": "Down", "left": "Left", "right": "Right",
        "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
        "ctrl": "Control_L", "alt": "Alt_L", "shift": "Shift_L",
        "win": "Super_L", "cmd": "Super_L", "fn": "Fn",
    }

    def __init__(self) -> None:
        self.xlib = None
        self.xtst = None
        self.display = None
        self.wayland = is_wayland()
        self.ydotool = _which("ydotool")
        if self.wayland:
            if self.ydotool:
                self.info = BackendInfo(
                    name="Wayland ydotool", available=True, can_click=True,
                    can_type=True, can_key=True, can_clipboard=bool(_which("wl-copy")),
                    note="Wayland 需安装 ydotool 并启动 ydotoold；中文输入依赖 wl-copy。",
                )
            else:
                self.info = BackendInfo(
                    name="Wayland", available=False,
                    note="Wayland 下请安装 ydotool + ydotoold，或切换 X11 会话。",
                )
            return
        try:
            self.xlib = ctypes.CDLL(ctypes.util.find_library("X11"))
            self.xtst = ctypes.CDLL(ctypes.util.find_library("Xtst"))
            self.xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.xlib.XOpenDisplay.restype = ctypes.c_void_p
            self.xlib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            self.xlib.XKeysymToKeycode.restype = ctypes.c_uint
            self.xlib.XStringToKeysym.argtypes = [ctypes.c_char_p]
            self.xlib.XStringToKeysym.restype = ctypes.c_ulong
            self.xlib.XFlush.argtypes = [ctypes.c_void_p]
            self.xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            self.xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_bool, ctypes.c_ulong]
            self.xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_bool, ctypes.c_ulong]
            self.display = self.xlib.XOpenDisplay(None)
            if not self.display:
                raise RuntimeError("无法连接 X11 DISPLAY")
            self.info = BackendInfo(
                name="Linux X11 XTest", available=True, can_click=True, can_type=True,
                can_key=True, can_clipboard=bool(_which("xclip") or _which("xsel")),
                note="X11 原生工作；若使用 Wayland，请改用 ydotool。",
            )
        except Exception as exc:
            self.info = BackendInfo(name="Linux X11", available=False,
                                    note="无法连接 X11：%s" % exc)

    def _motion(self, x: float, y: float) -> None:
        self.xtst.XTestFakeMotionEvent(self.display, -1, int(round(x)), int(round(y)), 0)
        self.xlib.XFlush(self.display)

    def _button(self, button: int, down: bool) -> None:
        self.xtst.XTestFakeButtonEvent(self.display, button, bool(down), 0)
        self.xlib.XFlush(self.display)

    def _key(self, key: str, down: bool) -> None:
        keysym_name = self.X11_KEYSYM.get(key, key)
        keysym = self.xlib.XStringToKeysym(keysym_name.encode("utf-8"))
        if not keysym:
            raise ValueError("不支持的按键：%s" % key)
        keycode = self.xlib.XKeysymToKeycode(self.display, keysym)
        if not keycode:
            raise ValueError("不支持的按键：%s" % key)
        self.xtst.XTestFakeKeyEvent(self.display, keycode, bool(down), 0)
        self.xlib.XFlush(self.display)

    def _yolo(self, args: List[str]) -> None:
        proc = run_cmd([self.ydotool] + args, timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(decode_process_output(proc.stderr)[:300] or "ydotool 执行失败")

    def move(self, x: float, y: float) -> None:
        if self.wayland:
            self._yolo(["mousemove", "--absolute", str(int(x)), str(int(y))])
        else:
            self._motion(x, y)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.move(x, y)
        time.sleep(0.02)
        if self.wayland:
            code = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}.get(button, "0xC0")
            for _ in range(max(1, count)):
                self._yolo(["click", code])
                time.sleep(0.05)
        else:
            btn = {"left": 1, "right": 3, "middle": 2}.get(button, 1)
            for _ in range(max(1, count)):
                self._button(btn, True)
                self._button(btn, False)
                time.sleep(0.05)

    def double(self, x: float, y: float) -> None:
        self.click(x, y, "left", 2)

    def drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self.wayland:
            self._yolo(["mousemove", "--absolute", str(int(x1)), str(int(y1))])
            self._yolo(["mousedown", "0x40"])
            for i in range(1, 13):
                t = i / 12.0
                self._yolo(["mousemove", "--absolute",
                            str(int(x1 + (x2 - x1) * t)), str(int(y1 + (y2 - y1) * t))])
            self._yolo(["mouseup", "0x40"])
        else:
            self._motion(x1, y1)
            self._button(1, True)
            for i in range(1, 13):
                t = i / 12.0
                self._motion(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
                time.sleep(0.012)
            self._button(1, False)

    def scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        self.move(x, y)
        clicks_v = max(1, abs(dy) // 120) if dy else 0
        clicks_h = max(1, abs(dx) // 120) if dx else 0
        if self.wayland:
            # ydotool 滚轮：0x00 上，0x01 下，0x02 左，0x03 右
            for _ in range(clicks_v):
                self._yolo(["click", "0x01" if dy > 0 else "0x00"])
            for _ in range(clicks_h):
                self._yolo(["click", "0x03" if dx > 0 else "0x02"])
            return
        if clicks_v:
            btn = 5 if dy > 0 else 4
            for _ in range(clicks_v):
                self._button(btn, True)
                self._button(btn, False)
        if clicks_h:
            hbtn = 7 if dx > 0 else 6
            for _ in range(clicks_h):
                self._button(hbtn, True)
                self._button(hbtn, False)

    def _clipboard_set(self, text: str) -> bool:
        if self.wayland and _which("wl-copy"):
            try:
                proc = run_cmd(["wl-copy"], timeout=8, input_bytes=text.encode("utf-8"))
                return proc.returncode == 0
            except Exception:
                return False
        if _which("xclip"):
            try:
                proc = run_cmd(["xclip", "-selection", "clipboard"], timeout=8,
                               input_bytes=text.encode("utf-8"))
                return proc.returncode == 0
            except Exception:
                return False
        if _which("xsel"):
            try:
                proc = run_cmd(["xsel", "--clipboard", "--input"], timeout=8,
                               input_bytes=text.encode("utf-8"))
                return proc.returncode == 0
            except Exception:
                return False
        return False

    def type_text(self, text: str) -> None:
        if not text:
            return
        if self._clipboard_set(text):
            time.sleep(0.05)
            self.press("ctrl+v")
            return
        # 无剪贴板工具：仅对无需 Shift 的 ASCII 直接键入（避免把 ! 打成 1 这类错字）
        safe = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,;'-/=")
        if all(ch in safe for ch in text):
            shift_code = self.xlib.XKeysymToKeycode(
                self.display, self.xlib.XStringToKeysym(b"Shift_L")
            )
            for ch in text:
                upper = ch.isalpha() and ch.isupper()
                base = ch.lower() if upper else ch
                if upper and shift_code:
                    self.xtst.XTestFakeKeyEvent(self.display, shift_code, True, 0)
                    self.xlib.XFlush(self.display)
                try:
                    self._key(base, True)
                    self._key(base, False)
                finally:
                    if upper and shift_code:
                        self.xtst.XTestFakeKeyEvent(self.display, shift_code, False, 0)
                        self.xlib.XFlush(self.display)
            return
        raise RuntimeError("缺少剪贴板工具（xclip / xsel / wl-copy），无法输入中文或符号")

    def press(self, combo: str) -> None:
        keys = [k for k in combo.lower().split("+") if k]
        if not keys:
            raise ValueError("组合键为空")
        if self.wayland:
            keycodes = {
                "ctrl": "29", "shift": "42", "alt": "56", "win": "125", "cmd": "125",
                "return": "28", "tab": "15", "esc": "1", "space": "57", "backspace": "14",
                "delete": "111", "up": "103", "down": "108", "left": "105", "right": "106",
                "a": "30", "b": "48", "c": "46", "d": "32", "e": "18", "f": "33", "g": "34",
                "h": "35", "i": "23", "j": "36", "k": "37", "l": "38", "m": "50", "n": "49",
                "o": "24", "p": "25", "q": "16", "r": "19", "s": "31", "t": "20", "u": "22",
                "v": "47", "w": "17", "x": "45", "y": "21", "z": "44",
            }
            codes = []
            for k in keys:
                if k not in keycodes:
                    raise ValueError("Wayland 下暂不支持按键：%s" % k)
                codes.append(keycodes[k])
            seq: List[str] = []
            for c in codes[:-1]:
                seq.append("%s:1" % c)
            seq.append("%s:1" % codes[-1])
            seq.append("%s:0" % codes[-1])
            for c in reversed(codes[:-1]):
                seq.append("%s:0" % c)
            self._yolo(["key"] + seq)
            return
        for k in keys[:-1]:
            self._key(k, True)
        self._key(keys[-1], True)
        self._key(keys[-1], False)
        for k in reversed(keys[:-1]):
            self._key(k, False)

    def open_target(self, target: str) -> None:
        target = target.strip()
        if not target:
            raise RuntimeError("打开目标为空")
        try:
            expanded = os.path.expanduser(target)
            is_location = any(sep in target for sep in ("://", "/", ".")) or os.path.exists(expanded)
            if not is_location:
                # 先用 xdg 的 desktop 文件 ID 直接试；再按中文应用名匹配 .desktop
                if _which("gtk-launch"):
                    proc = run_cmd(["gtk-launch", target], timeout=8)
                    if proc.returncode == 0:
                        return
                entry = _find_desktop_entry(target)
                if entry:
                    if _which("gtk-launch"):
                        proc = run_cmd(
                            ["gtk-launch", os.path.basename(entry)[:-8]], timeout=10
                        )
                        if proc.returncode == 0:
                            return
                    if _which("gio"):
                        proc = run_cmd(["gio", "launch", entry], timeout=10)
                        if proc.returncode == 0:
                            return
            proc = run_cmd(["xdg-open", expanded if os.path.exists(expanded) else target], timeout=10)
            if proc.returncode != 0:
                raise RuntimeError(decode_process_output(proc.stderr)[:300] or "打开失败")
        except Exception as exc:
            raise RuntimeError("打开失败：%s" % exc)

    def front_app(self) -> str:
        try:
            if _which("xdotool"):
                proc = run_cmd(["xdotool", "getactivewindow", "getwindowname"], timeout=5)
                return decode_process_output(proc.stdout).strip()
        except Exception:
            pass
        return ""


def _which(name: str) -> Optional[str]:
    from .util import which

    return which(name)


class DryRunBackend(InputBackend):
    def __init__(self) -> None:
        self.info = BackendInfo(
            name="演练（不注入事件）", available=True, can_click=True, can_type=True,
            can_key=True, can_clipboard=False, note="只展示动作，不操作电脑。",
        )


class Executor:
    """执行器：把 Command 变成真实事件；演练模式只返回“将执行”。"""

    def __init__(self, cfg: Dict[str, Any], demo: bool = False, watcher: Any = None) -> None:
        self.cfg = cfg
        self.demo = demo
        self.watcher = watcher
        self._backend = self._build_backend()
        self._lock = threading.Lock()

    def _build_backend(self) -> InputBackend:
        if self.demo:
            return DryRunBackend()
        key = platform_key()
        if key == "macos":
            return MacBackend()
        if key == "windows":
            return WinBackend()
        return LinuxBackend()

    @property
    def info(self) -> BackendInfo:
        return self._backend.info

    def execute(self, cmd: Command, frame: Optional[Frame], mode: str = "auto") -> ActionResult:
        if mode == "dry_run":
            return ActionResult(True, "演练：%s（未真正操作）" % cmd.describe(),
                                detail={"dry_run": True})
        if mode == "guide" and cmd.verb not in ("wait",):
            return ActionResult(False, "指导模式不会操作电脑", detail={"guide": True})
        if not self._backend.info.available:
            return ActionResult(False, "输入后端不可用：%s" % self._backend.info.note)

        start = time.time()
        with self._lock:
            try:
                result = self._dispatch(cmd, frame)
            except Exception as exc:
                result = ActionResult(False, "执行失败：%s" % str(exc)[:300])
        result.latency_ms = int((time.time() - start) * 1000)
        return result

    def _screen_xy(self, cmd: Command, frame: Optional[Frame]) -> Tuple[float, float]:
        x = float(cmd.args.get("x", 0))
        y = float(cmd.args.get("y", 0))
        if frame is not None:
            if not frame.in_bounds(x, y):
                raise ValueError("坐标 (%s, %s) 超出截图范围 %dx%d" % (x, y, frame.width, frame.height))
            sx, sy = frame.to_screen(x, y)
        else:
            sx, sy = x, y
        # 告诉看门狗：接下来这次鼠标移动是扶摇自己做的
        if self.watcher is not None:
            try:
                self.watcher.expect(sx, sy)
            except Exception:
                pass
        return sx, sy

    def _dispatch(self, cmd: Command, frame: Optional[Frame]) -> ActionResult:
        verb = cmd.verb
        b = self._backend
        if verb == "click":
            x, y = self._screen_xy(cmd, frame)
            b.click(x, y, str(cmd.args.get("button", "left")), int(cmd.args.get("count", 1)))
            return ActionResult(True, "已点击 (%s, %s)" % (int(x), int(y)))
        if verb == "double":
            x, y = self._screen_xy(cmd, frame)
            b.double(x, y)
            return ActionResult(True, "已双击 (%s, %s)" % (int(x), int(y)))
        if verb == "move":
            x, y = self._screen_xy(cmd, frame)
            b.move(x, y)
            return ActionResult(True, "已移动鼠标")
        if verb == "drag":
            x1 = float(cmd.args.get("x1", 0)); y1 = float(cmd.args.get("y1", 0))
            x2 = float(cmd.args.get("x2", 0)); y2 = float(cmd.args.get("y2", 0))
            if frame is not None:
                if not frame.in_bounds(x1, y1) or not frame.in_bounds(x2, y2):
                    raise ValueError("拖动坐标超出截图范围 %dx%d" % (frame.width, frame.height))
                x1, y1 = frame.to_screen(x1, y1)
                x2, y2 = frame.to_screen(x2, y2)
            if self.watcher is not None:
                try:
                    self.watcher.expect(x1, y1, 3.0)
                except Exception:
                    pass
            b.drag(x1, y1, x2, y2)
            return ActionResult(True, "已拖动")
        if verb == "scroll":
            x, y = self._screen_xy(cmd, frame)
            b.scroll(x, y, int(cmd.args.get("dx", 0)), int(cmd.args.get("dy", 0)))
            return ActionResult(True, "已滚动")
        if verb == "type":
            b.type_text(str(cmd.args.get("text", "")))
            return ActionResult(True, "已输入文本")
        if verb == "press":
            b.press(str(cmd.args.get("keys", "")))
            return ActionResult(True, "已按键 %s" % cmd.args.get("keys", ""))
        if verb == "open":
            target = str(cmd.args.get("target", ""))
            b.open_target(target)
            return ActionResult(True, "已打开「%s」" % target)
        if verb == "wait":
            ms = int(cmd.args.get("ms", 0))
            if ms > 0:
                time.sleep(ms / 1000.0)
            return ActionResult(True, "已等待 %d 毫秒" % ms)
        if verb in ("say", "note", "point", "done"):
            return ActionResult(True, cmd.describe())
        return ActionResult(False, "不支持的指令：%s" % verb)

    def front_app(self) -> str:
        try:
            return self._backend.front_app()
        except Exception:
            return ""