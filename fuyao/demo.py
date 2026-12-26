# -*- coding: utf-8 -*-
"""离线演示环境：不碰真实屏幕，用一张可交互的模拟桌面跑通全链路。

用途：
1. 首次安装时没有授予屏幕/辅助功能权限也能体验“说一句、它就点”；
2. 没有配置任何大模型 Key 时，仍能验证界面、日志、确认弹窗、停止按钮；
3. CI/自动化测试中验证 Agent 循环与安全网关。

模拟桌面里的按钮被点击后会真的改变状态（搜索框获得文字、开关翻转等），
由 DemoProvider 按任务关键词生成命令，因此是闭环而不是死图。
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .act import DryRunBackend, Executor
from .capture import CaptureConfig, Capturer
from .commands import Command
from .providers import BaseProvider, ChatMessage, ProviderInfo
from .types import ActionResult, Frame

W, H = 1280, 720

# 模拟桌面上的控件（截图坐标系）
HOTSPOTS: List[Tuple[str, int, int, int, int]] = [
    ("search", 900, 96, 250, 44),      # 浏览器顶部搜索/地址框
    ("search_btn", 1158, 96, 84, 44),  # “搜索”按钮
    ("result1", 430, 270, 770, 84),    # 第一条结果
    ("toggle", 320, 250, 72, 36),      # 设置里“语音播报”开关
    ("send", 1150, 610, 88, 44),       # 聊天窗口“发送”按钮
    ("msg_input", 190, 606, 900, 52),  # 聊天输入框
    ("tab_notes", 220, 180, 120, 40),  # 预留：侧边栏标签
    ("app_btn", 1100, 62, 112, 30),    # 顶栏“+ 新建”
]


@dataclass
class DemoState:
    query: str = ""
    page: str = "browser"        # browser | settings | chat
    toggled: bool = False
    typed: str = ""
    sent: List[str] = field(default_factory=list)
    clicks: List[Tuple[int, int]] = field(default_factory=list)
    pointer: Tuple[int, int] = (640, 360)
    toast: str = ""
    step: int = 0

    def reset(self) -> None:
        self.query = ""
        self.page = "browser"
        self.toggled = False
        self.typed = ""
        self.sent = []
        self.clicks = []
        self.pointer = (640, 360)
        self.toast = ""

    def hit(self, x: float, y: float, pad: int = 6) -> str:
        for name, hx, hy, hw, hh in HOTSPOTS:
            if hx - pad <= x <= hx + hw + pad and hy - pad <= y <= hy + hh + pad:
                if name in ("toggle", "send", "tab_notes") and self.page != _page_of(name):
                    continue
                if name in ("search", "search_btn", "result1", "app_btn") and self.page != "browser":
                    continue
                if name in ("msg_input",) and self.page != "chat":
                    continue
                return name
        return ""


def _page_of(name: str) -> str:
    if name == "toggle":
        return "settings"
    if name in ("send", "msg_input"):
        return "chat"
    return "browser"


def _hotspot(name: str) -> Tuple[int, int, int, int]:
    for n, x, y, w, h in HOTSPOTS:
        if n == name:
            return x, y, w, h
    return 0, 0, 0, 0


class DemoCapturer(Capturer):
    """不抓真屏幕，渲染 DemoState 为 SVG 帧。"""

    def __init__(self, state: DemoState, config: Optional[CaptureConfig] = None) -> None:
        self.state = state
        super().__init__(config or CaptureConfig(max_edge=1280, quality=80))
        self._backend = "demo"
        self._displays = self._displays_linux()

    def capture(self, force: bool = True) -> Frame:
        self.state.step += 1
        self._seq += 1
        svg = render_svg(self.state)
        display = self._main_display()
        return Frame(
            data=svg.encode("utf-8"), mime="image/svg+xml", width=W, height=H,
            ts=time.time(), seq=self._seq, display=display, label="演示桌面（离线模拟）",
            meta={"demo": True, "state": self.state},
        )


class DemoExecutor(Executor):
    """在 DemoState 上执行动作，让模拟桌面真的产生变化。"""

    def __init__(self, state: DemoState, cfg: Optional[Dict[str, Any]] = None) -> None:
        self.cfg = cfg or {}
        self.state = state
        self.demo = True
        self._backend = DryRunBackend()
        self._lock = _DummyLock()

    # 覆盖 execute：不走真实输入，也不走纯演练
    def execute(self, cmd: Command, frame: Optional[Frame], mode: str = "auto") -> ActionResult:
        if mode == "guide":
            return ActionResult(False, "指导模式不会操作电脑")
        start = time.time()
        st = self.state
        try:
            if cmd.verb in ("click", "double"):
                x, y = float(cmd.args.get("x", 0)), float(cmd.args.get("y", 0))
                st.pointer = (int(x), int(y))
                st.clicks.append((int(x), int(y)))
                if st.clicks and len(st.clicks) > 40:
                    st.clicks = st.clicks[-40:]
                hit = st.hit(x, y)
                if cmd.verb == "click" and cmd.args.get("button") == "right":
                    st.toast = "（演示）右键菜单：这里不展开"
                elif hit == "search_btn":
                    st.toast = "已搜索「%s」" % (st.query or "（空）")
                elif hit == "search":
                    st.toast = "已聚焦搜索框"
                elif hit == "result1":
                    st.toast = "已打开第一条结果"
                elif hit == "toggle":
                    st.toggled = not st.toggled
                    st.toast = "语音播报：%s" % ("开" if st.toggled else "关")
                elif hit == "tab_notes":
                    st.page = "chat"
                    st.toast = "已切换到对话"
                elif hit == "app_btn":
                    st.toast = "新建标签页"
                elif hit == "send":
                    text = st.typed.strip()
                    if text:
                        st.sent.append(text)
                        st.typed = ""
                        st.toast = "已发送（演示）：%s" % text[:20]
                    else:
                        st.toast = "输入框是空的"
                elif hit == "msg_input":
                    st.toast = "已聚焦输入框"
                else:
                    st.toast = "点击了空白处 (%d, %d)" % (x, y)
                msg = st.toast
            elif cmd.verb == "move":
                st.pointer = (int(float(cmd.args.get("x", 0))), int(float(cmd.args.get("y", 0))))
                msg = "移动指针"
            elif cmd.verb == "type":
                text = str(cmd.args.get("text", ""))
                if st.page == "chat":
                    st.typed += text
                elif st.page == "browser":
                    # 点过“搜索”输入框：默认搜索
                    st.query += text.replace("\n", "")
                elif st.page == "settings":
                    pass
                msg = "输入「%s」" % text[:20]
            elif cmd.verb == "press":
                combo = str(cmd.args.get("keys", ""))
                if combo in ("return", "enter"):
                    if st.page == "browser":
                        st.toast = "已搜索「%s」" % (st.query or "（空）")
                    elif st.page == "chat" and st.typed.strip():
                        st.sent.append(st.typed.strip())
                        st.typed = ""
                elif combo in ("ctrl+a", "cmd+a"):
                    if st.page == "browser":
                        st.query = ""
                    elif st.page == "chat":
                        st.typed = ""
                elif combo in ("backspace", "delete"):
                    if st.page == "browser":
                        st.query = st.query[:-1]
                    elif st.page == "chat":
                        st.typed = st.typed[:-1]
                else:
                    st.toast = "（演示）按键 %s" % combo
                msg = "按键 %s" % combo
            elif cmd.verb == "scroll":
                dy = int(cmd.args.get("dy", 0))
                st.toast = "（演示）%s滚动" % ("向下" if dy > 0 else "向上")
                msg = st.toast
            elif cmd.verb == "drag":
                st.toast = "（演示）拖动"
                msg = st.toast
            elif cmd.verb == "open":
                target = str(cmd.args.get("target", ""))
                if "设置" in target or "setting" in target.lower():
                    st.page = "settings"
                elif "聊天" in target or "消息" in target or "微信" in target or "chat" in target.lower():
                    st.page = "chat"
                elif "浏览器" in target or "搜索" in target or "browser" in target.lower():
                    st.page = "browser"
                st.toast = "（演示）打开「%s」" % target
                msg = st.toast
            elif cmd.verb == "wait":
                time.sleep(min(float(cmd.args.get("ms", 0)), 300) / 1000.0)
                msg = "等待完成"
            elif cmd.verb == "open":
                msg = "已打开"
            else:
                msg = cmd.describe()
            return ActionResult(True, msg, int((time.time() - start) * 1000))
        except Exception as exc:
            return ActionResult(False, "演示执行失败：%s" % exc)


class _DummyLock:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


# ---------------------------------------------------------------------------
# 离线演示模型：根据任务与当前模拟屏幕“规划”命令
# ---------------------------------------------------------------------------


class DemoProvider(BaseProvider):
    def __init__(self, info: Optional[ProviderInfo] = None, cfg: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(
            info or ProviderInfo("demo", "内置演示（离线）", "", "demo", vision=True),
            cfg or {"provider": {"id": "demo"}},
        )

    def chat(self, messages, temperature=0.1, max_tokens=900, stream=False, on_chunk=None) -> str:
        prompt = messages[-1].content if messages else ""
        task = ""
        m = re.search(r"【用户任务】(.*?)(?:\n\n|$)", prompt, re.S)
        if m:
            task = m.group(1).strip()
        history = ""
        m = re.search(r"【最近几轮】\n(.*)", prompt, re.S)
        if m:
            history = m.group(1)
        turns = max(1, history.count("第") + 1)
        commands = self._plan(task, turns, history)
        text = "\n".join(commands)
        if stream and on_chunk:
            for chunk in _chunks(text, 18):
                on_chunk(chunk)
                time.sleep(0.01)
        return text

    def _plan(self, task: str, turn: int, history: str) -> List[str]:
        t = task.lower()
        # 搜索
        if "搜索" in t or "搜" in t or "查找" in t or "search" in t:
            q = task
            m = re.search(r"(?:搜索|搜一下|搜|查找)\s*[「\"“]?([^」\"”]+)", task)
            if m:
                q = m.group(1).strip()
            if turn == 1:
                return ["click 1024 118", 'type "%s"' % q.replace('"', ""), "wait 300"]
            if turn == 2:
                return ["click 1200 118", "wait 600", 'say "已为你搜索 %s。"' % q.replace('"', ""), 'done "搜索完成"']
        # 打开设置 → 打开语音播报
        if "设置" in t:
            if "语音" in t or "播报" in t or "开关" in t:
                if turn == 1:
                    return ['open "系统设置"', "wait 400"]
                if turn == 2:
                    return ["click 356 268", "wait 300"]
                return ['say "已在设置中切换语音播报开关。"', 'done "设置已调整"']
            if turn == 1:
                return ['open "系统设置"', "wait 400"]
            return ['say "设置窗口已打开。"', 'done "已打开设置"']
        # 发消息
        if "发送" in t or "发消息" in t or "发一句" in t or "输入" in t:
            msg = "你好，扶摇"
            m = re.search(r"(?:发送|输入|发消息|发一句)\s*[：:「\"“]?([^」\"”]+)", task)
            if m:
                msg = m.group(1).strip()
            if turn == 1:
                return ['open "聊天"', "wait 400"]
            if turn == 2:
                return ["click 640 632", 'type "%s"' % msg.replace('"', "")]
            if turn == 3:
                return ["click 1194 632", "wait 500", 'say "消息已发送。"', 'done "消息已发送"']
        # 查看对话 / 笔记
        if "聊天" in t or "消息" in t or "笔记" in t:
            if turn == 1:
                return ['open "聊天"', "wait 400"]
            return ['say "已打开对话页面。"', 'done "已打开"']
        # 滚动
        if "滚动" in t or "下滑" in t or "scroll" in t:
            if turn == 1:
                return ["scroll 640 400 0 420", "wait 200"]
            return ['say "已向下滚动。"', 'done "滚动完成"']
        # 兜底
        if turn == 1:
            return [
                'say "演示模式已收到任务。可以试试：搜索「扶摇」、打开设置并切换语音播报、发消息「你好」。配置真实模型后可操作真实桌面。"',
            ]
        return ['done "演示结束"']


def _chunks(text: str, size: int):
    for i in range(0, len(text), size):
        yield text[i: i + size]


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------

_FONT = "PingFang SC, Microsoft YaHei, Noto Sans CJK SC, WenQuanYi Micro Hei, sans-serif"


def render_svg(st: DemoState) -> str:
    w, h = W, H
    esc = html.escape
    parts: List[str] = []
    parts.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (w, h, w, h)
    )
    parts.append(
        "<defs>"
        '<linearGradient id="wall" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#dfe8f3"/><stop offset="1" stop-color="#eef2f7"/></linearGradient>'
        '<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="8" stdDeviation="16" flood-opacity="0.16"/></filter>'
        "</defs>"
    )
    parts.append('<rect width="%d" height="%d" fill="url(#wall)"/>' % (w, h))
    # 顶部菜单栏
    parts.append('<rect x="0" y="0" width="%d" height="34" fill="#111827" opacity="0.92"/>' % w)
    parts.append(_text(20, 22, "扶摇演示桌面 · 国产系统风格 · 离线模拟", 13, "#e5e7eb"))
    parts.append(_text(w - 250, 22, "周四 12月18日  10:24", 13, "#cbd5e1"))
    # 左侧 Dock
    dock = [("浏览器", "#2563eb", 70), ("设置", "#64748b", 138), ("对话", "#0f766e", 206), ("文件", "#d97706", 274)]
    parts.append('<rect x="14" y="60" width="80" height="330" rx="20" fill="#ffffff" opacity="0.72" filter="url(#shadow)"/>')
    for name, color, y in dock:
        parts.append('<rect x="28" y="%d" width="52" height="52" rx="14" fill="%s"/>' % (y, color))
        parts.append(_text(54, y + 31, name[0], 20, "#ffffff", anchor="middle"))
        parts.append(_text(54, y + 66, name, 11, "#334155", anchor="middle"))

    # 主窗口
    parts.append('<rect x="118" y="54" width="1130" height="640" rx="16" fill="#ffffff" filter="url(#shadow)"/>')
    parts.append('<rect x="118" y="54" width="1130" height="46" rx="16" fill="#f8fafc"/>')
    parts.append('<circle cx="142" cy="77" r="6" fill="#f87171"/><circle cx="162" cy="77" r="6" fill="#fbbf24"/><circle cx="182" cy="77" r="6" fill="#34d399"/>')
    parts.append(_text(210, 82, "麒麟应用中心", 14, "#475569"))
    parts.append('<rect x="1100" y="62" width="112" height="30" rx="15" fill="#0f766e"/>')
    parts.append(_text(1156, 82, "＋ 新建", 13, "#ffffff", anchor="middle"))

    if st.page == "browser":
        parts.append('<rect x="118" y="100" width="1130" height="52" fill="#f1f5f9"/>')
        parts.append('<rect x="142" y="110" width="180" height="32" rx="10" fill="#ffffff" stroke="#cbd5e1"/>')
        parts.append(_text(158, 131, "首页", 13, "#334155"))
        parts.append('<rect x="336" y="110" width="120" height="32" rx="10" fill="#ffffff" stroke="#cbd5e1"/>')
        parts.append(_text(352, 131, "国产软件", 13, "#334155"))
        parts.append(_text(148, 188, "扶摇搜索", 26, "#0f172a", bold=True))
        parts.append(_text(148, 218, "安全、快速、懂中文的桌面搜索", 14, "#64748b"))
        parts.append('<rect x="900" y="96" width="250" height="44" rx="12" fill="#ffffff" stroke="#0f766e" stroke-width="2"/>')
        parts.append(_text(916, 124, esc(st.query) or "输入要搜索的内容…", 15, "#0f172a" if st.query else "#94a3b8"))
        parts.append('<rect x="1158" y="96" width="84" height="44" rx="12" fill="#0f766e"/>')
        parts.append(_text(1200, 124, "搜索", 15, "#ffffff", anchor="middle", bold=True))
        results = [
            ("扶摇 FuYao —— 国产桌面语音智能体", "开口即达：看着屏幕、听懂中文、替你点下那一下。支持统信 UOS、麒麟、Windows、macOS。", "#0f766e"),
            ("如何配置国产大模型（DeepSeek / 通义千问 / 豆包）", "在「设置 → 模型」填入你的 API Key，密钥只保存在本机。", "#2563eb"),
            ("中文输入法兼容说明", "中文通过剪贴板粘贴，兼容搜狗、小艺、讯飞、五笔与拼音输入法。", "#7c3aed"),
        ]
        y = 270
        if st.query:
            parts.append('<rect x="430" y="246" width="770" height="34" rx="10" fill="#ecfdf5"/>')
            parts.append(_text(448, 269, "已为「%s」找到 3 条结果" % st.query, 14, "#047857"))
        else:
            y = 300
        for title, desc, color in results:
            parts.append('<rect x="430" y="%d" width="770" height="84" rx="12" fill="%s" opacity="0.06"/>' % (y, color))
            parts.append('<rect x="430" y="%d" width="6" height="84" rx="3" fill="%s"/>' % (y, color))
            parts.append(_text(456, y + 32, title, 18, "#0f172a", bold=True))
            parts.append(_text(456, y + 60, desc, 13, "#475569"))
            y += 100
    elif st.page == "settings":
        parts.append(_text(160, 180, "系统设置", 26, "#0f172a", bold=True))
        parts.append(_text(160, 210, "扶摇 · 语音与权限", 14, "#64748b"))
        parts.append('<rect x="150" y="180" width="0" height="0" fill="none"/>')
        parts.append('<rect x="160" y="240" width="1040" height="90" rx="12" fill="#f8fafc"/>')
        parts.append(_text(190, 278, "语音播报回复", 18, "#0f172a", bold=True))
        parts.append(_text(190, 306, "开启后，扶摇会用系统语音朗读每一条回复（本地合成，不联网）", 13, "#64748b"))
        parts.append('<rect x="320" y="250" width="72" height="36" rx="18" fill="%s"/>' % ("#0f766e" if st.toggled else "#cbd5e1"))
        parts.append('<circle cx="%d" cy="268" r="14" fill="#ffffff"/>' % (370 if st.toggled else 342))
        parts.append(_text(410, 274, "已开启" if st.toggled else "已关闭", 14, "#334155"))
        parts.append('<rect x="160" y="350" width="1040" height="90" rx="12" fill="#f8fafc"/>')
        parts.append(_text(190, 388, "屏幕录制权限", 18, "#0f172a", bold=True))
        parts.append(_text(190, 416, "用于查看当前屏幕内容，只保存在内存中，不落盘、不上传", 13, "#64748b"))
        parts.append('<rect x="1050" y="372" width="118" height="42" rx="10" fill="#ecfdf5" stroke="#0f766e"/>')
        parts.append(_text(1109, 399, "已授权", 14, "#047857", anchor="middle"))
        parts.append('<rect x="160" y="460" width="1040" height="90" rx="12" fill="#f8fafc"/>')
        parts.append(_text(190, 498, "辅助功能 / 输入控制", 18, "#0f172a", bold=True))
        parts.append(_text(190, 526, "用于代你点击、输入；高风险操作仍会请你确认", 13, "#64748b"))
        parts.append('<rect x="1050" y="482" width="118" height="42" rx="10" fill="#ecfdf5" stroke="#0f766e"/>')
        parts.append(_text(1109, 509, "已授权", 14, "#047857", anchor="middle"))
    else:  # chat
        parts.append(_text(160, 182, "对话", 26, "#0f172a", bold=True))
        parts.append(_text(160, 212, "演示：我替你发送消息", 14, "#64748b"))
        y = 240
        if not st.sent:
            parts.append(_text(400, 380, "还没有消息，在下方输入后点击「发送」", 15, "#94a3b8", anchor="middle"))
        for item in st.sent[-5:]:
            parts.append('<rect x="820" y="%d" width="440" height="46" rx="14" fill="#0f766e"/>' % y)
            parts.append(_text(1210, y + 29, item[:28], 15, "#ffffff", anchor="end"))
            y += 58
        parts.append('<rect x="640" y="600" width="620" height="60" fill="#ffffff" opacity="0.01"/>')
        parts.append('<rect x="190" y="606" width="900" height="52" rx="14" fill="#f1f5f9" stroke="#cbd5e1"/>')
        parts.append(_text(210, 638, esc(st.typed) or "输入消息…", 15, "#0f172a" if st.typed else "#94a3b8"))
        parts.append('<rect x="1150" y="610" width="88" height="44" rx="12" fill="#0f766e"/>')
        parts.append(_text(1194, 638, "发送", 15, "#ffffff", anchor="middle", bold=True))

    # 提示条
    if st.toast:
        parts.append('<rect x="%d" y="660" width="%d" height="36" rx="18" fill="#0f172a" opacity="0.86"/>' % (560 - max(60, len(st.toast) * 7), max(160, len(st.toast) * 14 + 60)))
        parts.append(_text(560, 684, esc(st.toast), 13, "#ffffff", anchor="middle"))

    # 点击波纹
    for i, (cx, cy) in enumerate(st.clicks[-6:]):
        r = 10 + (len(st.clicks[-6:]) - i) * 2
        parts.append('<circle cx="%d" cy="%d" r="%d" fill="none" stroke="#f97316" stroke-width="2" opacity="0.5"/>' % (cx, cy, r))
        parts.append('<circle cx="%d" cy="%d" r="3" fill="#f97316"/>' % (cx, cy))

    # 指针
    px, py = st.pointer
    parts.append(
        '<g transform="translate(%d,%d)"><path d="M0 0 L0 26 L7 20 L12 31 L17 29 L12 18 L21 18 Z" '
        'fill="#111827" stroke="#ffffff" stroke-width="2"/></g>' % (px, py)
    )
    parts.append("</svg>")
    return "".join(parts)


def _text(x: int, y: int, content: str, size: int = 14, fill: str = "#0f172a",
          anchor: str = "start", bold: bool = False) -> str:
    weight = ' font-weight="700"' if bold else ""
    return (
        '<text x="%d" y="%d" font-family="%s" font-size="%d" fill="%s" text-anchor="%s"%s>%s</text>'
        % (x, y, _FONT, size, fill, anchor, weight, html.escape(str(content)))
    )


def demo_frame() -> Frame:
    """给独立 HTTP 接口用的一张初始演示帧。"""
    st = DemoState()
    return DemoCapturer(st).capture()
