# -*- coding: utf-8 -*-
"""命令行语法：解析、校验、流式切分、中文即时指令。

模型每行输出一条命令，行一完整就立即执行：

    click X Y [left|right|middle] [xN]      双击用 double X Y
    drag X1 Y1 X2 Y2
    scroll X Y DX DY
    type "文本"                            中文通过剪贴板粘贴，兼容国产输入法
    press ctrl+l                           组合键
    open "应用名 / 网址 / 路径"
    wait 1000
    say "简短回复"
    point X Y "标注"
    note "记下的事"
    done "任务总结"

解析器对模型常见的“不规范输出”保持宽容：项目符号、编号、代码围栏、反引号、
全角标点、中文逗号、click(10, 20)、中英文动词混写等。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .types import Command

MAX_TYPE_CHARS = 2000
MAX_SAY_CHARS = 600
MAX_OPEN_CHARS = 300
MAX_WAIT_MS = 10000
MAX_COORD = 20000
MAX_LINE_CHARS = 8000
MAX_BUFFER_CHARS = 40000

VERBS = {
    "click",
    "double",
    "drag",
    "scroll",
    "type",
    "press",
    "open",
    "wait",
    "say",
    "point",
    "note",
    "done",
    "move",
}

ALIASES = {
    # 英文别名
    "doubleclick": "double",
    "double_click": "double",
    "dblclick": "double",
    "rightclick": "click",
    "right_click": "click",
    "hover": "move",
    "mousemove": "move",
    "key": "press",
    "hotkey": "press",
    "keypress": "press",
    "shortcut": "press",
    "sleep": "wait",
    "finish": "done",
    "write": "type",
    "input": "type",
    "launch": "open",
    "goto": "open",
    # 中文别名
    "点击": "click",
    "单击": "click",
    "点一下": "click",
    "点": "click",
    "双击": "double",
    "拖动": "drag",
    "拖拽": "drag",
    "滚动": "scroll",
    "滑动": "scroll",
    "下滑": "scroll",
    "上滑": "scroll",
    "输入": "type",
    "键入": "type",
    "打字": "type",
    "按键": "press",
    "按下": "press",
    "快捷键": "press",
    "打开": "open",
    "启动": "open",
    "运行": "open",
    "等待": "wait",
    "等一下": "wait",
    "稍等": "wait",
    "说": "say",
    "回答": "say",
    "指向": "point",
    "标注": "point",
    "标记": "point",
    "备注": "note",
    "记下": "note",
    "完成": "done",
    "结束": "done",
    "移动": "move",
}

MUTATING = {"click", "double", "drag", "scroll", "type", "press", "open", "move"}
GUIDE_ALLOWED = {"say", "done", "point", "note", "wait"}

KEY_ALIASES = {
    "回车": "return",
    "确认": "return",
    "换行": "return",
    "空格": "space",
    "制表": "tab",
    "逃逸": "esc",
    "退出键": "esc",
    "删除": "delete",
    "退格": "backspace",
    "上": "up",
    "下": "down",
    "左": "left",
    "右": "right",
    "上翻页": "pageup",
    "下翻页": "pagedown",
    "首页": "home",
    "末尾": "end",
    "命令": "cmd",
    "苹果键": "cmd",
    "控制": "ctrl",
    "选项": "alt",
    "换挡": "shift",
    "温": "win",
    "窗口键": "win",
    "超级键": "win",
}

MODIFIERS = {"cmd", "ctrl", "alt", "shift", "fn", "win"}
NAMES = {"cmd", "command", "super", "meta", "ctrl", "control", "alt", "option", "shift", "fn", "win", "windows"}
SPECIAL_KEYS = {
    "return", "enter", "tab", "esc", "escape", "space", "backspace", "delete", "del",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "insert",
    "capslock", "printscreen", "pause", "menu",
}
for _i in range(1, 13):
    SPECIAL_KEYS.add("f%d" % _i)

_VERB_RE = re.compile(r"^([A-Za-z_\u4e00-\u9fff]+)\b[\s:：,，]*(.*)$", re.S)
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_STEP_PREFIX = re.compile(r"^\s*(?:步骤|step)\s*\d+\s*[:：.、]\s*", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•·>]+|\d+\s*[.)、]|[（(]\d+[）)])\s*")
_FENCE = re.compile(r"^\s*```[\w-]*\s*$")


class ParseError(ValueError):
    pass


def quote(text: str) -> str:
    s = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return '"%s"' % s


def _normalize(line: str) -> str:
    s = line.replace("\r", "").strip()
    s = _STEP_PREFIX.sub("", s)
    s = _BULLET.sub("", s)
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("，", ",").replace("：", ":").replace("“", '"').replace("”", '"')
    s = s.replace("‘", "'").replace("’", "'").replace("；", ";")
    s = s.replace("（", "(").replace("）", ")")
    if len(s) >= 2 and s.startswith("`") and s.endswith("`") and not s.startswith("```"):
        s = s[1:-1].strip()
    return s


def _strip_prefix(line: str) -> str:
    """只去掉项目符号/编号/步骤前缀，不动正文（保留中文全角标点）。"""
    s = line.replace("\r", "").strip()
    s = _STEP_PREFIX.sub("", s)
    s = _BULLET.sub("", s)
    if len(s) >= 2 and s.startswith("`") and s.endswith("`") and not s.startswith("```"):
        s = s[1:-1].strip()
    return s


def _split_verb(line: str) -> Optional[Tuple[str, str]]:
    """返回 (动词原文, 参数原文)。参数保留用户/模型原始标点，用于 type 等文本。"""
    raw = _strip_prefix(line)
    if not raw:
        return None
    m = re.match(r"^([A-Za-z_\u4e00-\u9fff]+)\b[\s:：,，]*(.*)$", raw, re.S)
    if not m:
        return None
    return m.group(1), m.group(2).strip()


def _numbers(rest: str) -> List[float]:
    return [float(n) for n in _NUM_RE.findall(rest)]


def _int(value: float) -> int:
    return int(round(value))


def _coord(value: float) -> int:
    if value != value or value in (float("inf"), float("-inf")):
        raise ParseError("坐标无效")
    return max(-MAX_COORD, min(MAX_COORD, _int(value)))


def _unquote(rest: str) -> str:
    """解析双引号字符串；没有引号时取整段。支持 \\" \\\\ \\n \\t，兼容中文引号。"""
    s = rest.strip()
    if not s:
        return ""
    if s[0] in "「『“":
        closing = {"「": "」", "『": "』", "“": "”"}.get(s[0], "」")
        end = s.find(closing, 1)
        return s[1:end] if end > 0 else s[1:]
    if s[0] in "'‘":
        end = s.find("'" if s[0] == "'" else "’", 1)
        return s[1:end] if end > 0 else s[1:]
    if s[0] != '"':
        # 去掉可能存在的行尾注释式引号
        return s.strip()
    out: List[str] = []
    i = 1
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            mapping = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "r": "\r"}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            out.append(nxt)
            i += 2
            continue
        if ch == '"':
            break
        out.append(ch)
        i += 1
    return "".join(out)


def normalize_combo(raw: str) -> str:
    """把 'Command+Shift+T' / 'ctrl+t' / '⌘⇧T' 规范成 'cmd+shift+t'。"""
    s = _normalize(raw).strip().strip('"').lower()
    s = s.replace("＋", "+").replace(" ", "")
    s = s.replace("⌘", "cmd+").replace("⇧", "shift+").replace("⌥", "alt+").replace("⌃", "ctrl+")
    s = re.sub(r"\++", "+", s).strip("+")
    if not s:
        raise ParseError("组合键为空")
    parts = [p for p in s.split("+") if p]
    out: List[str] = []
    for part in parts:
        part = KEY_ALIASES.get(part, part)
        if part in ("command", "super", "meta"):
            part = "cmd"
        elif part == "control":
            part = "ctrl"
        elif part == "option":
            part = "alt"
        elif part == "windows":
            part = "win"
        elif part == "enter":
            part = "return"
        elif part == "escape":
            part = "esc"
        elif part == "del":
            part = "delete"
        if part in MODIFIERS:
            if part not in out:
                out.append(part)
            continue
        if not (re.match(r"^[a-z0-9]$", part) or part in SPECIAL_KEYS or len(part) == 1):
            raise ParseError("不认识的按键：%s" % part)
        out.append(part)
    if not out:
        raise ParseError("组合键为空")
    # 修饰键在前，主键在后
    mods = [p for p in out if p in MODIFIERS]
    keys = [p for p in out if p not in MODIFIERS]
    if not keys:
        raise ParseError("组合键缺少主键")
    if len(keys) > 1:
        raise ParseError("一次只能按一个主键")
    return "+".join(mods + keys)


def _parse_json_line(line: str) -> Optional[Command]:
    if not (line.startswith("{") and line.endswith("}")):
        return None
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    verb = str(data.get("action") or data.get("verb") or data.get("type") or "").lower()
    verb = ALIASES.get(verb, verb)
    if verb not in VERBS and verb not in ("rightclick", "doubleclick"):
        return None
    args: Dict[str, Any] = {}
    for key in ("x", "y", "x1", "y1", "x2", "y2", "dx", "dy", "button", "count", "ms"):
        if key in data:
            try:
                args[key] = _coord(float(data[key])) if key.startswith(("x", "y", "d")) else data[key]
            except (TypeError, ValueError):
                pass
    if "text" in data:
        args["text"] = str(data["text"])
    if "target" in data:
        args["target"] = str(data["target"])
    if "keys" in data:
        args["keys"] = normalize_combo(str(data["keys"]))
    if "label" in data:
        args["label"] = str(data["label"])
    if "summary" in data:
        args["summary"] = str(data["summary"])
    if verb == "rightclick":
        verb, args["button"] = "click", "right"
    if verb == "doubleclick":
        verb = "double"
    return _finalize(verb, args, line, 0)


def _finalize(verb: str, args: Dict[str, Any], raw: str, line_no: int) -> Command:
    if verb == "click":
        if "x" not in args or "y" not in args:
            raise ParseError("点击需要 X Y 坐标")
        if args.get("button") not in ("left", "right", "middle", None):
            args["button"] = "left"
        args.setdefault("button", "left")
        args["count"] = max(1, min(3, int(args.get("count", 1) or 1)))
    elif verb == "double":
        if "x" not in args or "y" not in args:
            raise ParseError("双击需要 X Y 坐标")
    elif verb == "move":
        if "x" not in args or "y" not in args:
            raise ParseError("移动需要 X Y 坐标")
    elif verb == "drag":
        for key in ("x1", "y1", "x2", "y2"):
            if key not in args:
                raise ParseError("拖动需要 X1 Y1 X2 Y2")
    elif verb == "scroll":
        if "x" not in args or "y" not in args:
            raise ParseError("滚动需要位置 X Y")
        args.setdefault("dx", 0)
        args.setdefault("dy", 400)
        args["dx"] = max(-5000, min(5000, int(args["dx"])))
        args["dy"] = max(-5000, min(5000, int(args["dy"])))
    elif verb == "type":
        text = str(args.get("text", ""))
        if len(text) > MAX_TYPE_CHARS:
            raise ParseError("输入文本过长（上限 %d 字）" % MAX_TYPE_CHARS)
        args["text"] = text
    elif verb == "press":
        keys = args.get("keys", "")
        if not keys:
            raise ParseError("缺少按键")
        args["keys"] = normalize_combo(str(keys))
    elif verb == "open":
        target = str(args.get("target", "")).strip().strip('"')
        if not target:
            raise ParseError("缺少打开目标")
        if len(target) > MAX_OPEN_CHARS:
            raise ParseError("打开目标过长")
        args["target"] = target
    elif verb == "wait":
        ms = int(args.get("ms", 0) or 0)
        args["ms"] = max(0, min(MAX_WAIT_MS, ms))
    elif verb in ("say", "done"):
        text = str(args.get("text" if verb == "say" else "summary", "")).strip()
        if len(text) > MAX_SAY_CHARS:
            text = text[: MAX_SAY_CHARS - 1] + "…"
        args["text" if verb == "say" else "summary"] = text or ("任务完成" if verb == "done" else "")
    elif verb == "point":
        if "x" not in args or "y" not in args:
            raise ParseError("指向需要 X Y 坐标")
        args["label"] = str(args.get("label", ""))[:80]
    elif verb == "note":
        args["text"] = str(args.get("text", ""))[:600]
    return Command(verb=verb, args=args, raw=raw.strip(), line_no=line_no)


def parse_line(line: str, line_no: int = 0) -> Optional[Command]:
    """解析一行。普通叙述返回 None；语法错误抛 ParseError。"""
    if not line:
        return None
    if len(line) > MAX_LINE_CHARS:
        line = line[:MAX_LINE_CHARS]
    # 文本类命令（type/say/done/note/open/press）保留原始中文标点，只把
    # 动词和分隔符规范化；坐标类命令再走全行规范化。
    raw_split = _split_verb(line)
    if raw_split:
        raw_word, raw_rest = raw_split
        rw = raw_word.lower()
        if rw in ("右击", "右键", "右键点击", "rightclick", "right-click"):
            rverb, forced = "click", "right"
        elif rw in ("中键", "中键点击", "middleclick"):
            rverb, forced = "click", "middle"
        else:
            rverb, forced = ALIASES.get(rw, rw), None
        if rverb in ("type", "say", "done", "note", "open", "press"):
            args: Dict[str, Any] = {}
            text = _unquote(raw_rest)
            if rverb == "type":
                args["text"] = text
            elif rverb == "say":
                args["text"] = text
            elif rverb == "done":
                args["summary"] = text
            elif rverb == "note":
                args["text"] = text
            elif rverb == "open":
                args["target"] = text.strip()
            elif rverb == "press":
                args["keys"] = text
            return _finalize(rverb, args, line, line_no)
    s = _normalize(line)
    if not s or _FENCE.match(s):
        return None
    if s.startswith("//") or s.startswith("#"):
        # “# 注释”不算命令；但 #N 元素编号不在本产品语法里
        return None
    json_cmd = _parse_json_line(s)
    if json_cmd is not None:
        return json_cmd
    match = _VERB_RE.match(s)
    if not match:
        return None
    word = match.group(1).lower()
    rest = match.group(2).strip()
    forced_button: Optional[str] = None
    if word in ("右击", "右键", "右键点击", "rightclick", "right-click"):
        verb = "click"
        forced_button = "right"
    elif word in ("中键", "中键点击", "middleclick"):
        verb = "click"
        forced_button = "middle"
    else:
        verb = ALIASES.get(word, word)
    if verb not in VERBS:
        return None
    args: Dict[str, Any] = {}
    if verb in ("click", "double", "move", "point"):
        nums = _numbers(rest)
        if len(nums) < 2:
            raise ParseError("%s 需要两个坐标数字" % verb)
        args["x"], args["y"] = _coord(nums[0]), _coord(nums[1])
        remainder = _NUM_RE.sub("", rest)
        if verb == "click":
            if forced_button:
                args["button"] = forced_button
            else:
                low = remainder.lower()
                if "right" in low or "右" in remainder:
                    args["button"] = "right"
                elif "middle" in low or "中" in remainder:
                    args["button"] = "middle"
                else:
                    args["button"] = "left"
            count_match = re.search(r"(?:x|×|次)\s*(\d+)", remainder)
            args["count"] = int(count_match.group(1)) if count_match else 1
        if verb == "point":
            label = re.sub(r"[\d,.\-]+", " ", remainder).strip()
            args["label"] = label[:80]
    elif verb == "drag":
        nums = _numbers(rest)
        if len(nums) < 4:
            raise ParseError("拖动需要四个坐标数字")
        args.update(x1=_coord(nums[0]), y1=_coord(nums[1]), x2=_coord(nums[2]), y2=_coord(nums[3]))
    elif verb == "scroll":
        nums = _numbers(rest)
        if len(nums) >= 4:
            args.update(x=_coord(nums[0]), y=_coord(nums[1]), dx=_int(nums[2]), dy=_int(nums[3]))
        elif len(nums) == 3:
            args.update(x=_coord(nums[0]), y=_coord(nums[1]), dx=0, dy=_int(nums[2]))
        elif len(nums) == 2:
            args.update(x=_coord(nums[0]), y=_coord(nums[1]), dx=0, dy=400)
        else:
            raise ParseError("滚动需要位置与方向")
        if "下" in rest and args.get("dy", 0) < 0:
            args["dy"] = -args["dy"]
        if "上" in rest and args.get("dy", 0) > 0:
            args["dy"] = -args["dy"]
    elif verb == "type":
        args["text"] = _unquote(rest)
    elif verb == "press":
        args["keys"] = _unquote(rest)
    elif verb == "open":
        args["target"] = _unquote(rest)
    elif verb == "wait":
        nums = _numbers(rest)
        if not nums:
            args["ms"] = 800
        else:
            ms = nums[0]
            if "秒" in rest or re.search(r"\ds\b", rest, re.I):
                ms *= 1000
            args["ms"] = _int(ms)
    elif verb == "say":
        args["text"] = _unquote(rest)
    elif verb == "done":
        args["summary"] = _unquote(rest)
    elif verb == "note":
        args["text"] = _unquote(rest)
    return _finalize(verb, args, line, line_no)


@dataclass
class CommandStream:
    """流式响应 → 完整命令行。代码围栏与半行会被正确缓冲。"""

    buffer: str = ""
    line_no: int = 0
    in_fence: bool = False
    commands: List[Command] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def feed(self, chunk: str) -> List[Command]:
        if not chunk:
            return []
        self.buffer += chunk
        if len(self.buffer) > MAX_BUFFER_CHARS:
            self.buffer = self.buffer[:MAX_BUFFER_CHARS]
            self.errors.append("模型输出过长，已截断")
        out: List[Command] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            cmd = self._handle_line(line)
            if cmd is not None:
                out.append(cmd)
        return out

    def flush(self) -> List[Command]:
        out: List[Command] = []
        if self.buffer.strip():
            cmd = self._handle_line(self.buffer)
            if cmd is not None:
                out.append(cmd)
        self.buffer = ""
        return out

    def _handle_line(self, line: str) -> Optional[Command]:
        stripped = line.strip()
        if _FENCE.match(stripped):
            self.in_fence = not self.in_fence
            return None
        if self.in_fence and stripped.startswith("```"):
            self.in_fence = False
            return None
        if not stripped:
            return None
        self.line_no += 1
        try:
            cmd = parse_line(line, self.line_no)
        except ParseError as exc:
            self.errors.append("第 %d 行解析失败：%s" % (self.line_no, exc))
            return None
        if cmd is not None:
            self.commands.append(cmd)
        return cmd


# ---------------------------------------------------------------------------
# 中文即时指令（不调用模型，毫秒级执行）
# ---------------------------------------------------------------------------

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn_number(text: str) -> Optional[int]:
    """简单中文数字：十五、二十、三百、一点五（仅用于滚动/等待）。"""
    text = text.strip()
    if not text:
        return None
    if re.match(r"^\d+(?:\.\d+)?$", text):
        return int(float(text))
    total = 0
    section = 0
    num = 0
    for ch in text:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch == "十":
            section += (num or 1) * 10
            num = 0
        elif ch == "百":
            section += (num or 1) * 100
            num = 0
        elif ch == "千":
            section += (num or 1) * 1000
            num = 0
        elif ch == "万":
            total += (section + num) * 10000
            section = 0
            num = 0
        elif ch in "点.、" and section + num >= 0:
            continue
        else:
            return None
    return total + section + num


def parse_instant(text: str, frame_w: int = 1280, frame_h: int = 720) -> Optional[List[Command]]:
    """识别“打开微信”“向下滚动一点”这类高频短指令；不认识返回 None。

    只处理“一句话只有一个动作”的短指令；带“并/然后/再/并且/接着”等多步
    连词的长句交给模型规划，避免把“打开设置并切换语音播报”误判成打开一个
    叫“设置并切换语音播报”的应用。
    """
    s = _normalize(text or "")
    if not s or len(s) > 40:
        return None
    if re.search(r"[，,。；;]|并|然后|接着|之后|再|同时|并且", s):
        return None
    cx, cy = frame_w // 2, frame_h // 2
    # 打开应用 / 网址 / 文件
    m = re.match(r"^(?:打开|启动|运行|open|launch)\s*(.+)$", s, re.I)
    if m:
        target = m.group(1).strip().strip('"').strip("'")
        if target:
            return [_finalize("open", {"target": target}, s, 0)]
    # 点击坐标
    m = re.match(r"^(?:在)?\s*(\d+)\s*[, ]\s*(\d+)\s*(?:处)?\s*(点击|点一下|单击|双击|右击|click)$", s, re.I)
    if m:
        verb = "double" if "双击" in m.group(3) else "click"
        args: Dict[str, Any] = {"x": _coord(float(m.group(1))), "y": _coord(float(m.group(2)))}
        if "右击" in m.group(3):
            args["button"] = "right"
        return [_finalize(verb, args, s, 0)]
    m = re.match(r"^(点击|点一下|单击|双击|右击|click)\s*(?:坐标)?\s*[（(]?\s*(\d+)\s*[, ]\s*(\d+)\s*[）)]?$", s, re.I)
    if m:
        verb = "double" if m.group(1) == "双击" else "click"
        args = {"x": _coord(float(m.group(2))), "y": _coord(float(m.group(3)))}
        if m.group(1) == "右击":
            args["button"] = "right"
        return [_finalize(verb, args, s, 0)]
    # 滚动
    m = re.match(r"^(?:向下|往下|下滑|下滚|向上|往上|上滑|上滚|滚动|scroll)\s*(.*)$", s, re.I)
    if m:
        direction = -1 if re.match(r"^(向上|往上|上滑|上滚)", s) else 1
        tail = m.group(1)
        amount = 400
        num = cn_number(re.sub(r"[^0-9一二两三四五六七八九十百千万\.]", "", tail))
        if tail.strip() in ("一点", "一点点", "一些"):
            amount = 240
        elif num:
            amount = max(50, min(5000, num))
        return [_finalize("scroll", {"x": cx, "y": cy, "dx": 0, "dy": direction * amount}, s, 0)]
    # 输入文本
    m = re.match(r"^(?:输入|键入|打字|type|write)\s*(.+)$", s, re.I)
    if m:
        return [_finalize("type", {"text": _unquote(m.group(1))}, s, 0)]
    # 按键
    m = re.match(r"^(?:按下|按键|快捷键|press|key)\s*(.+)$", s, re.I)
    if m:
        return [_finalize("press", {"keys": _unquote(m.group(1))}, s, 0)]
    # 等待
    m = re.match(r"^(?:等待|等一下|稍等|wait|sleep)\s*(.*)$", s, re.I)
    if m:
        tail = m.group(1)
        num = cn_number(re.sub(r"[^0-9一二两三四五六七八九十百千万\.]", "", tail))
        ms = 1000
        if num:
            ms = num * (1000 if "秒" in tail or not re.search(r"毫秒|ms", tail) else 1)
        return [_finalize("wait", {"ms": ms}, s, 0)]
    # 说 / 完成 / 指向
    m = re.match(r"^(?:说|回答|say)\s*(.+)$", s, re.I)
    if m:
        return [_finalize("say", {"text": _unquote(m.group(1))}, s, 0)]
    m = re.match(r"^(?:完成|结束|done|finish)\s*(.*)$", s, re.I)
    if m:
        return [_finalize("done", {"summary": _unquote(m.group(1)) or "任务完成"}, s, 0)]
    m = re.match(r"^(?:指向|标注|标记|point)\s*(\d+)\s*[, ]\s*(\d+)\s*(.*)$", s, re.I)
    if m:
        return [
            _finalize(
                "point",
                {"x": _coord(float(m.group(1))), "y": _coord(float(m.group(2))), "label": m.group(3)},
                s,
                0,
            )
        ]
    return None


def help_lines() -> List[str]:
    return [
        "click X Y [left|right|middle] [xN]  点击",
        "double X Y  双击",
        "drag X1 Y1 X2 Y2  拖动",
        "scroll X Y DX DY  滚动",
        'type "文本"  输入（中文走剪贴板）',
        "press ctrl+l  组合键",
        'open "应用 / 网址 / 路径"  打开',
        "wait 1000  等待毫秒",
        'point X Y "标注"  指向',
        'say "回复" / note "备注" / done "总结"',
    ]