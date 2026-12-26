# -*- coding: utf-8 -*-
"""核心数据类型。保持无依赖，让捕捉、模型、执行、服务端共享。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


@dataclass
class DisplayInfo:
    """一块显示器。

    截图坐标（模型看到的像素）与系统点击坐标（macOS 为逻辑点，Windows/Linux 为像素）
    通过 Frame.to_screen 换算，解决 Retina / 高 DPI / 多屏缩放问题。
    """

    index: int = 0
    name: str = "主显示器"
    origin_x: float = 0.0
    origin_y: float = 0.0
    width_pt: float = 1920.0
    height_pt: float = 1080.0
    width_px: int = 1920
    height_px: int = 1080
    scale: float = 1.0
    is_main: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "origin_x": self.origin_x,
            "origin_y": self.origin_y,
            "width_pt": self.width_pt,
            "height_pt": self.height_pt,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "scale": self.scale,
            "is_main": self.is_main,
        }


@dataclass
class Frame:
    """一帧经过缩放与压缩的屏幕截图。"""

    data: bytes
    mime: str = "image/jpeg"
    width: int = 1280
    height: int = 720
    ts: float = 0.0
    seq: int = 0
    display: Optional[DisplayInfo] = None
    demo: bool = False
    label: str = ""
    changed: bool = True     # 与上一帧相比是否有实质变化（变化检测）
    diff: float = 1.0        # 变化像素占比 0~1
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_screen(self, x: float, y: float) -> Tuple[float, float]:
        """截图坐标 → 系统点击坐标。截图视为完整覆盖 display。"""
        if self.width <= 0 or self.height <= 0:
            return x, y
        if not self.display:
            return x, y
        fx = x / float(self.width)
        fy = y / float(self.height)
        return (
            self.display.origin_x + fx * self.display.width_pt,
            self.display.origin_y + fy * self.display.height_pt,
        )

    def in_bounds(self, x: float, y: float, margin: int = 2) -> bool:
        return -margin <= x <= self.width + margin and -margin <= y <= self.height + margin

    @property
    def ext(self) -> str:
        return "png" if "png" in self.mime else "jpg"


@dataclass
class Command:
    """一行命令。verb 为英文规范动词，参数已校验。"""

    verb: str
    args: Dict[str, Any]
    raw: str = ""
    line_no: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {"verb": self.verb, "args": self.args, "raw": self.raw, "line_no": self.line_no}

    def describe(self) -> str:
        """给界面看的中文动作描述。"""
        a = self.args
        verb = self.verb
        if verb == "click":
            names = {"left": "左键", "right": "右键", "middle": "中键"}
            return "点击 (%s, %s) %s" % (a.get("x"), a.get("y"), names.get(a.get("button", "left"), ""))
        if verb == "double":
            return "双击 (%s, %s)" % (a.get("x"), a.get("y"))
        if verb == "drag":
            return "拖动 (%s, %s) → (%s, %s)" % (a.get("x1"), a.get("y1"), a.get("x2"), a.get("y2"))
        if verb == "scroll":
            direction = "向下" if a.get("dy", 0) > 0 else "向上"
            return "在 (%s, %s) %s滚动 %s" % (a.get("x"), a.get("y"), direction, abs(a.get("dy", 0)))
        if verb == "type":
            text = a.get("text", "")
            preview = text.replace("\n", "⏎")
            return "输入「%s」" % (preview[:40] + ("…" if len(preview) > 40 else ""))
        if verb == "press":
            return "按下快捷键 %s" % a.get("keys", "")
        if verb == "open":
            return "打开「%s」" % a.get("target", "")
        if verb == "wait":
            return "等待 %s 毫秒" % a.get("ms", 0)
        if verb == "say":
            return "回应：%s" % str(a.get("text", ""))[:80]
        if verb == "done":
            return "任务完成：%s" % str(a.get("summary", ""))[:80]
        if verb == "point":
            label = ("「%s」" % a.get("label")) if a.get("label") else ""
            return "指向 (%s, %s) %s" % (a.get("x"), a.get("y"), label)
        if verb == "note":
            return "记下：%s" % str(a.get("text", ""))[:80]
        return verb


@dataclass
class ActionResult:
    ok: bool
    message: str = ""
    latency_ms: int = 0
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "latency_ms": self.latency_ms,
            "detail": self.detail,
        }


@dataclass
class LogEntry:
    kind: str
    title: str
    detail: str = ""
    status: str = "info"  # info | ok | warn | error | risk
    ts: str = ""
    risk: str = ""
    command: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)
    id: int = 0

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "status": self.status,
            "ts": self.ts,
            "id": self.id,
            "risk": self.risk,
            "command": self.command,
        }
        data.update(self.extra)
        return data


@dataclass
class PendingConfirm:
    id: str
    title: str
    detail: str
    risk: str
    command: str
    created_at: float
    expires_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "detail": self.detail,
            "risk": self.risk,
            "command": self.command,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }