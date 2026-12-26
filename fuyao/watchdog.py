# -*- coding: utf-8 -*-
"""看门狗：用户一动手，扶摇立刻让路。

真实桌面智能体最要紧的一条礼貌规则是「不和你抢鼠标」。本模块只读取光标
位置（不监听按键、不装驱动、不需要额外权限），发现光标在扶摇未操作时
自己动了，就置位 pause 事件，Agent 在下一个命令边界停下。

同时提供 `panic`：任何程序（快捷键、脚本、手机）POST 一下就能紧急停止。
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from typing import Callable, Optional, Tuple

from .util import platform_key, run_cmd, decode_process_output


class PointerWatcher:
    """轮询光标位置，检测“用户自己动了鼠标”。"""

    def __init__(self, threshold: int = 24, interval: float = 0.18) -> None:
        self.threshold = max(4, int(threshold))
        self.interval = max(0.05, float(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._expected: Optional[Tuple[int, int]] = None
        self._expected_until = 0.0
        self._last: Optional[Tuple[int, int]] = None
        self.paused = threading.Event()
        self.on_pause: Optional[Callable[[], None]] = None
        self._available = self._probe()

    # ------------------------------------------------------------------ api

    @property
    def available(self) -> bool:
        return self._available

    def expect(self, x: float, y: float, grace: float = 1.6) -> None:
        """扶摇自己要动鼠标：登记预期位置，宽限期内不算用户干预。"""
        self._expected = (int(x), int(y))
        self._expected_until = time.time() + grace

    def start(self) -> None:
        if not self._available:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        # 复用同一个 watcher 跑下一个任务时，必须清掉上次 stop() 留下的信号
        self._stop.clear()
        self._last = self._position()
        self._thread = threading.Thread(target=self._loop, name="fuyao-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def reset(self) -> None:
        self.paused.clear()
        self._last = self._position()

    # -------------------------------------------------------------- internal

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            if self.paused.is_set():
                continue
            pos = self._position()
            if pos is None:
                continue
            last = self._last
            self._last = pos
            if last is None:
                continue
            dx = abs(pos[0] - last[0])
            dy = abs(pos[1] - last[1])
            if dx + dy < self.threshold:
                continue
            if self._expected is not None and time.time() < self._expected_until:
                ex, ey = self._expected
                if abs(pos[0] - ex) + abs(pos[1] - ey) <= max(80, self.threshold * 3):
                    continue
            self.paused.set()
            if self.on_pause is not None:
                try:
                    self.on_pause()
                except Exception:
                    pass

    def _probe(self) -> bool:
        return self._position() is not None

    def _position(self) -> Optional[Tuple[int, int]]:
        key = platform_key()
        try:
            if key == "macos":
                cg = ctypes.CDLL(
                    "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
                )
                cg.CGEventCreate.restype = ctypes.c_void_p
                cg.CGEventCreate.argtypes = [ctypes.c_void_p]
                cf = ctypes.CDLL(
                    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
                )
                cf.CFRelease.argtypes = [ctypes.c_void_p]

                class CGPoint(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

                cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
                cg.CGEventGetLocation.restype = CGPoint
                ev = cg.CGEventCreate(None)
                if not ev:
                    return None
                try:
                    pt = cg.CGEventGetLocation(ev)
                finally:
                    cf.CFRelease(ev)
                return int(pt.x), int(pt.y)
            if key == "windows":
                class POINT(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

                pt = POINT()
                if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                    return int(pt.x), int(pt.y)
                return None
            # Linux / 国产桌面
            if os.environ.get("WAYLAND_DISPLAY"):
                return None
            if not hasattr(self, "_xdotool"):
                from .util import which

                self._xdotool = which("xdotool")  # type: ignore[attr-defined]
            if getattr(self, "_xdotool", None):
                proc = run_cmd(["xdotool", "getmouselocation", "--shell"], timeout=3)
                if proc.returncode == 0:
                    values = {}
                    for line in decode_process_output(proc.stdout).splitlines():
                        if "=" in line:
                            k, v = line.split("=", 1)
                            values[k.strip()] = v.strip()
                    if "X" in values and "Y" in values:
                        return int(values["X"]), int(values["Y"])
        except Exception:
            return None
        return None


class PauseGate:
    """把看门狗与任务停止逻辑绑在一起的小工具。"""

    def __init__(self, watcher: Optional[PointerWatcher] = None) -> None:
        self.watcher = watcher
        self.reason = ""

    def check(self) -> bool:
        """返回 True 表示应该暂停（用户接管了鼠标）。"""
        if self.watcher is not None and self.watcher.paused.is_set():
            self.reason = "检测到你动了自己鼠标，扶摇已暂停"
            return True
        return False
