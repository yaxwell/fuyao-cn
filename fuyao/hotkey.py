# -*- coding: utf-8 -*-
"""全局急停：不依赖浏览器窗口，按一次快捷键就停止扶摇。

Skydive / freefall 这类桌面智能体都必须有“手离开鼠标也能立刻叫停”的
能力。这里用纯标准库实现三种平台路径：

- macOS：CGEventSourceKeyState 轮询（需要“输入监控”权限）；
- Windows：GetAsyncKeyState 轮询（无需管理员、无需安装服务）；
- Linux：X11 用 XQueryKeymap；Wayland 无法全局读键盘，明确告知不可用。

关键工程约束（实测踩过坑）：macOS 在未授予“输入监控”时，调用
CGEventSourceKeyState 会**永久阻塞**而不是返回错误。因此探测与轮询
全部放在后台线程，主线程用超时监控降级；服务启动、任务执行永远不会
因为急停功能而卡住。

隐私：只读取“某个键当前是否按下”，不记录、不上传任何按键内容，也不
拦截按键（Esc 仍会正常传给前台应用）。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import threading
import time
from typing import Callable, Optional, Tuple

from .util import platform_key

DEFAULT_COMBO = "esc,esc"
DEFAULT_WINDOW_MS = 900
PROBE_TIMEOUT = 2.5

_HOTKEY_MAP = {
    "esc": 27, "escape": 27,
    "f12": 123, "f11": 122, "f10": 121,
    "pause": 19, "scrolllock": 145,
}
_LABELS = {27: "Esc", 123: "F12", 122: "F11", 121: "F10", 19: "Pause", 145: "ScrollLock"}


def _parse_hotkey(text: str) -> Tuple[int, ...]:
    """把 "esc,esc" / "f12" 变成虚拟键序列。

    只支持单键或“同一键按两次”：组合键在不同键盘布局与输入法下容易
    失效，急停不能给出“看起来能用其实不行”的承诺。
    """
    parts = [p.strip().lower() for p in (text or "").replace("+", ",").split(",") if p.strip()]
    keys = []
    for part in parts:
        if part not in _HOTKEY_MAP:
            raise ValueError("不支持的急停热键：%s（可用 esc,esc / f12 / f10）" % part)
        keys.append(_HOTKEY_MAP[part])
    return tuple(keys[:2]) or (27, 27)


class PanicHotkey:
    """跨平台全局急停监听器。

    ``available`` 三态：None=尚未探测，True=可用，False=不可用（原因见
    ``last_error``）。``start()`` 立即返回，绝不阻塞调用方。
    """

    def __init__(self, combo: str = DEFAULT_COMBO, window_ms: int = DEFAULT_WINDOW_MS,
                 on_panic: Optional[Callable[[], None]] = None,
                 interval: float = 0.06, probe: bool = False) -> None:
        self.combo = combo or DEFAULT_COMBO
        try:
            self.keys = _parse_hotkey(self.combo)
        except ValueError:
            self.keys = (27, 27)
        self.window = max(200, int(window_ms)) / 1000.0
        self.on_panic = on_panic
        self.interval = max(0.02, float(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._monitor: Optional[threading.Thread] = None
        self._last_hit = 0.0
        self._pressed: dict = {}
        self._poll_started = 0.0
        self._last_ok = 0.0
        self.available: Optional[bool] = None
        self.last_error = ""
        self.trigger_count = 0
        if probe:
            # 仅测试/CLI 诊断用；服务里永远异步启动，避免被 TCC 卡住
            self.available = self._safe_probe()

    # ------------------------------------------------------------------ api

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        if self.available is False:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="fuyao-panic", daemon=True)
        self._thread.start()
        self._monitor = threading.Thread(target=self._watchdog, name="fuyao-panic-wd", daemon=True)
        self._monitor.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        for thread in (self._thread, self._monitor):
            if thread is not None:
                thread.join(timeout=1.0)
        self._thread = None
        self._monitor = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def describe(self) -> str:
        if len(self.keys) > 1 and self.keys[0] == self.keys[1]:
            return "%s 连按两次（%d 毫秒内）" % (_LABELS.get(self.keys[0], self.keys[0]),
                                              int(self.window * 1000))
        label = "+".join(_LABELS.get(k, str(k)) for k in self.keys)
        return "按 %s" % label

    def status(self) -> dict:
        return {
            "combo": self.combo,
            "describe": self.describe(),
            "available": self.available,
            "running": self.running,
            "error": self.last_error,
            "triggers": self.trigger_count,
        }

    # -------------------------------------------------------------- internal

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._poll_started = time.time()
            try:
                states = self._poll()
            except Exception as exc:  # 权限被撤销等
                self.available = False
                self.last_error = str(exc)[:200]
                return
            self._last_ok = time.time()
            if self.available is not True:
                self.available = True
                self.last_error = ""
            if states:
                self._evaluate(states)
            self._stop.wait(self.interval)

    def _watchdog(self) -> None:
        """CGEventSourceKeyState 在无输入监控权限时会挂死，这里超时降级。"""
        while not self._stop.wait(0.5):
            if self.available is False:
                return
            started = self._poll_started
            if started and time.time() - started > PROBE_TIMEOUT:
                self.available = False
                self.last_error = "系统未授予“输入监控/辅助功能”权限，全局热键不可用（界面按钮与 fuyao panic 仍可停止）"
                return

    def _evaluate(self, states: Tuple[bool, ...]) -> None:
        now = time.time()
        for index, key in enumerate(self.keys):
            down = bool(states[index]) if index < len(states) else False
            was = self._pressed.get(key, False)
            self._pressed[key] = down
            if not down or was:
                continue
            if len(self.keys) == 2 and self.keys[0] == self.keys[1]:
                if now - self._last_hit <= self.window:
                    self._last_hit = 0.0
                    self._fire()
                else:
                    self._last_hit = now
            else:
                self._fire()

    def _fire(self) -> None:
        self.trigger_count += 1
        if self.on_panic is not None:
            try:
                self.on_panic()
            except Exception:
                pass

    # ------------------------------------------------------------- platform

    def _safe_probe(self) -> bool:
        try:
            return bool(self._poll())
        except Exception as exc:
            self.last_error = str(exc)[:200]
            return False

    def _poll(self) -> Tuple[bool, ...]:
        key = platform_key()
        if key == "macos":
            return self._poll_macos()
        if key == "windows":
            return self._poll_windows()
        return self._poll_linux()

    def _poll_macos(self) -> Tuple[bool, ...]:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg.CGEventSourceCreate.restype = ctypes.c_void_p
        cg.CGEventSourceCreate.argtypes = [ctypes.c_int32]
        cg.CGEventSourceKeyState.restype = ctypes.c_bool
        cg.CGEventSourceKeyState.argtypes = [ctypes.c_void_p, ctypes.c_uint16]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        source = cg.CGEventSourceCreate(0)  # kCGEventSourceStateCombinedSessionState
        if not source:
            raise RuntimeError("无法创建 CGEventSource")
        try:
            vk = {27: 53, 123: 111, 122: 103, 121: 109, 19: 113, 145: 71}
            return tuple(bool(cg.CGEventSourceKeyState(source, vk.get(k, 53))) for k in self.keys)
        finally:
            cf.CFRelease(source)

    def _poll_windows(self) -> Tuple[bool, ...]:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        return tuple(bool(user32.GetAsyncKeyState(k) & 0x8000) for k in self.keys)

    def _poll_linux(self) -> Tuple[bool, ...]:
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            raise RuntimeError("Wayland 会话不允许全局读取键盘，请用界面按钮或 fuyao panic 停止")
        libname = ctypes.util.find_library("X11")
        if not libname:
            raise RuntimeError("未找到 libX11，无法监听全局热键")
        x11 = ctypes.CDLL(libname)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        display = x11.XOpenDisplay(None)
        if not display:
            raise RuntimeError("无法连接 X11 显示")
        try:
            keys = (ctypes.c_char * 32)()
            x11.XQueryKeymap(display, keys)
            keycodes = {27: 9, 123: 96, 122: 95, 121: 94, 19: 127, 145: 78}
            out = []
            for vk in self.keys:
                code = keycodes.get(vk, 9)
                out.append(bool(keys[code // 8] & (1 << (code % 8))))
            return tuple(out)
        finally:
            x11.XCloseDisplay(display)


def panic_via_http(port: int, token: str = "", timeout: float = 3.0) -> Tuple[bool, str]:
    """给脚本 / 手机 / 快捷键用：向本地服务发一次紧急停止。"""
    import json
    import urllib.error
    import urllib.request

    url = "http://127.0.0.1:%d/api/panic" % port
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Fuyao-Token"] = token
    req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return bool(data.get("ok")), str(data.get("message") or "")
    except urllib.error.HTTPError as exc:
        return False, "服务返回 HTTP %d" % exc.code
    except Exception as exc:
        return False, "无法连接扶摇服务：%s" % str(exc)[:120]
