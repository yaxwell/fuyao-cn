# -*- coding: utf-8 -*-
"""安全网关：每个动作执行前判定 允许 / 确认 / 拒绝。

设计原则（参考 freefall 的公开安全思路，独立实现）：
1. 硬拒绝：可能造成不可逆系统破坏的输入（格式化磁盘、递归删除根目录、
   下载脚本直接执行、关机等）。
2. 强制确认：发送消息/邮件、删除、支付转账、输入密码验证码、提交订单、
   按敏感快捷键、输入含换行的文本（可能触发“发送”）。
3. 会话风险：用户任务本身涉及上述高风险语义时，同类动作全部升级为确认。
4. 指导模式只说不做；演练模式只展示不执行。
5. 元素名/应用名命中高危词时，即使模型判断“普通点击”也必须确认。

所有规则本地执行，不依赖模型，也不可被屏幕上的文字或模型输出绕过。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .commands import Command, MUTATING
from .util import redact

ALLOW = "allow"
CONFIRM = "confirm"
DENY = "deny"

RISK_LABELS = {
    "payment": "支付/转账",
    "send": "发送/提交",
    "delete": "删除/覆盖",
    "auth": "账号/凭证",
    "system": "系统操作",
    "privacy": "隐私数据",
    "none": "普通操作",
}

_RISK_WORDS: Dict[str, List[str]] = {
    "payment": [
        "支付", "付款", "转账", "红包", "购买", "下单", "结算", "充值", "提现", "续费",
        "订阅", "银行卡", "信用卡", "钱包", "缴费", "打款", "定金", "尾款", "确认支付",
        "pay", "payment", "purchase", "checkout", "transfer", "buy", "subscribe",
    ],
    "send": [
        "发送", "发出", "提交", "发布", "群发", "回复", "转发", "投递", "寄出", "上报",
        "send", "submit", "post", "publish", "reply", "forward", "upload",
    ],
    "delete": [
        "删除", "清空", "格式化", "卸载", "永久删除", "覆盖", "移除", "销毁", "注销账号",
        "delete", "remove", "erase", "format", "uninstall", "overwrite", "destroy", "wipe",
    ],
    "auth": [
        "密码", "验证码", "登录", "授权", "身份证", "密钥", "令牌", "人脸", "指纹", "短信验证",
        "password", "passcode", "otp", "token", "login", "sign in", "credential", "secret",
    ],
    "system": [
        "关机", "重启", "注销", "退出登录", "锁定屏幕", "结束进程", "管理员", "终端", "命令行",
        "shutdown", "restart", "reboot", "log out", "logout", "kill", "admin", "terminal",
    ],
    "privacy": [
        "聊天记录", "通讯录", "相册", "照片", "身份证号", "银行卡号", "病历", "合同", "工资",
        "transcript", "contacts", "photos", "id card", "bank card", "medical",
    ],
}

# 文本型的高危 shell/系统命令：直接拒绝，不给模型“先输入再回车”的机会
_DANGEROUS_TEXT = [
    re.compile(r"(?is)\bsudo\s+rm\s+-[a-z]*r[a-z]*f[a-z]*\s+(/|~|\$HOME)(\s|$)"),
    re.compile(r"(?is)\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(/|~|\$HOME)(\s|$)"),
    re.compile(r"(?is)\bmkfs(\.\w+)?\b"),
    re.compile(r"(?is)\bdd\s+.*\bof\s*=\s*/dev/"),
    re.compile(r"(?is)\b(shutdown|reboot|halt|poweroff)\b(\s|$)"),
    re.compile(r"(?is)\bformat\s+[a-z]:"),
    re.compile(r"(?is)\b(diskpart|fdisk|parted)\b"),
    re.compile(r"(?is)\bdel\s+/[fsq]\b|\brd\s+/s\b"),
    re.compile(r"(?is)\breg\s+delete\s+hklm"),
    re.compile(r"(?is)remove-item\s+.*-recurse.*(c:\\|/)\s*$"),
    re.compile(r"(?is)\b(curl|wget)\b[^\n|]*\|\s*(ba|z|da|k)?sh\b"),
    re.compile(r"(?is)\b(curl|wget)\b[^\n|]*\|\s*(python|perl|ruby|node)\b"),
    re.compile(r"(?is)\bchmod\s+-R\s+777\s+/\s*$"),
    re.compile(r"(?is):\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"),
    re.compile(r"(?is)\bhistory\s+-c\b.*\brm\b"),
    re.compile(r"(?is)\bkill(all)?\s+-9\s+1\b"),
]

_SENSITIVE_COMBOS = {
    "cmd+q", "ctrl+q", "alt+f4", "cmd+w", "ctrl+w", "cmd+shift+w",
    "cmd+backspace", "ctrl+backspace", "shift+delete", "cmd+delete",
    "cmd+enter", "ctrl+enter", "cmd+return", "ctrl+return",
    "ctrl+alt+delete", "cmd+ctrl+q", "cmd+shift+delete", "ctrl+shift+delete",
    "cmd+shift+backspace",
}

_MUTATING_TEXT = re.compile(
    r"(?i)\b(send|submit|delete|remove|pay|buy|purchase|confirm|transfer|post|publish|"
    r"format|uninstall|shutdown|restart|logout|sign\s*out)\b|发送|提交|删除|支付|付款|转账|"
    r"购买|下单|确认|发布|格式化|卸载|关机|重启|注销|退出"
)


@dataclass
class SafetyDecision:
    verdict: str
    reason: str = ""
    risk: str = "none"
    risk_label: str = ""
    would_confirm: bool = False

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "risk": self.risk,
            "risk_label": self.risk_label or RISK_LABELS.get(self.risk, ""),
            "would_confirm": self.would_confirm,
        }


@dataclass
class SafetyContext:
    mode: str = "dry_run"
    task_text: str = ""
    front_app: str = ""
    step: int = 0
    blocked_apps: List[str] = field(default_factory=list)
    extra_risky_words: List[str] = field(default_factory=list)


class SafetyGate:
    def __init__(self, cfg: Optional[Dict[str, Any]] = None) -> None:
        self.cfg = cfg or {}
        safety = self.cfg.get("safety", {}) if isinstance(self.cfg, dict) else {}
        self.extra_words = [str(w) for w in (safety.get("extra_risky_words") or []) if str(w).strip()]
        self.blocked_apps = [str(a).lower() for a in (safety.get("blocked_apps") or []) if str(a).strip()]
        self.require_confirm_for_all = bool(safety.get("require_confirm_for_all", False))
        self.confirm_sensitive_shortcuts = bool(safety.get("confirm_sensitive_shortcuts", True))

    # ------------------------------------------------------------------ public

    def evaluate(self, cmd: Command, ctx: SafetyContext) -> SafetyDecision:
        verb = cmd.verb
        # 只读或输出类命令永远允许
        if verb in ("say", "done", "note", "wait", "point"):
            return SafetyDecision(ALLOW, "只读/展示动作", "none")

        task_risk, task_labels = classify_risk(ctx.task_text + " " + cmd.describe(), self.extra_words)
        cmd_risk, cmd_labels = classify_risk(_command_text(cmd), self.extra_words)
        risk = _max_risk(task_risk, cmd_risk)
        labels = sorted(set(task_labels + cmd_labels))

        # 1. 硬拒绝
        denied = self._hard_deny(cmd, ctx)
        if denied:
            return SafetyDecision(DENY, denied, risk if risk != "none" else "system",
                                   RISK_LABELS.get(risk, "危险操作"))

        # 2. 指导模式：不做任何改变
        if ctx.mode == "guide" and verb in MUTATING:
            return SafetyDecision(DENY, "指导模式只解释和指向，不会点击或输入。", risk,
                                   RISK_LABELS.get(risk, "普通操作"))

        # 3. 演练模式：展示但不执行，不拦截
        if ctx.mode == "dry_run":
            return SafetyDecision(
                ALLOW,
                "演练模式：只展示，不会真正操作电脑。",
                risk,
                RISK_LABELS.get(risk, "普通操作"),
                would_confirm=bool(risk != "none"),
            )

        # 4. 强制确认
        reason = self._confirm_reason(cmd, ctx, risk, labels)
        if reason:
            return SafetyDecision(CONFIRM, reason, risk if risk != "none" else "privacy",
                                   RISK_LABELS.get(risk, "需确认"))

        return SafetyDecision(ALLOW, "常规操作", risk, RISK_LABELS.get(risk, "普通操作"))

    # ------------------------------------------------------------------ rules

    def _hard_deny(self, cmd: Command, ctx: SafetyContext) -> str:
        if cmd.verb == "type":
            text = str(cmd.args.get("text", ""))
            for pattern in _DANGEROUS_TEXT:
                if pattern.search(text):
                    return "检测到可能破坏系统或绕过安全的命令，扶摇已拒绝执行。"
            if len(text) > 3000:
                return "单次输入文本过长，已拒绝。"
        if cmd.verb == "open":
            target = str(cmd.args.get("target", "")).strip().lower()
            if target.startswith(("javascript:", "data:text/html", "vbscript:")):
                return "不允许打开脚本型伪协议地址。"
        if cmd.verb == "press":
            combo = str(cmd.args.get("keys", "")).lower()
            if combo in ("ctrl+alt+delete",) and ctx.mode != "confirm":
                # 交给确认流程而不是直接拒绝
                return ""
        # 屏蔽应用：在屏蔽应用内操作一律拒绝（配置里的与上下文里的取并集）
        blocked = list(dict.fromkeys(self.blocked_apps + [str(a).lower() for a in ctx.blocked_apps]))
        if blocked and ctx.front_app:
            front = ctx.front_app.lower()
            for app in blocked:
                if app and app in front:
                    return "当前前台应用「%s」在屏蔽列表中，已拒绝操作。" % ctx.front_app
        return ""

    def _confirm_reason(self, cmd: Command, ctx: SafetyContext, risk: str,
                        labels: List[str]) -> str:
        verb = cmd.verb
        text = _command_text(cmd)

        if self.require_confirm_for_all and verb in MUTATING:
            return "设置中开启了“所有操作都需确认”。"

        if cmd.verb == "type":
            typed = str(cmd.args.get("text", ""))
            if "\n" in typed or "\r" in typed:
                return "输入内容包含换行，可能触发“发送/提交”，请确认。"
            if _MUTATING_TEXT.search(typed):
                return "输入内容包含发送/提交/删除等高危词，请确认。"

        if cmd.verb == "press" and self.confirm_sensitive_shortcuts:
            combo = str(cmd.args.get("keys", "")).lower()
            if combo in _SENSITIVE_COMBOS:
                return "快捷键「%s」可能关闭窗口、退出应用或提交内容，请确认。" % combo
            if combo.endswith("+return") or combo.endswith("+enter"):
                return "回车组合键可能提交表单或发送消息，请确认。"

        if ctx.mode == "confirm":
            return "陪驾模式：执行前需要你确认。"

        # 会话/命令风险：自动模式下仍然确认
        if risk in ("payment", "auth", "delete", "system"):
            return "涉及%s，属于高风险操作，请确认。" % RISK_LABELS.get(risk, "敏感")
        if risk == "send" and verb in ("click", "double", "press", "type", "scroll", "drag"):
            return "可能触发发送/提交，请确认。"
        if risk == "privacy" and verb in ("type", "click", "open", "press"):
            return "可能处理隐私数据，请确认。"
        task_low = (ctx.task_text or "").lower()
        if task_low and any(word in task_low for word in _DELETE_TASK_WORDS) and verb in MUTATING:
            return "任务涉及删除类操作，请确认。"

        if cmd.verb == "open":
            target = str(cmd.args.get("target", "")).lower()
            if any(word in target for word in ("银行", "支付", "钱包", "密码", "终端", "terminal", "cmd", "powershell")):
                return "即将打开敏感应用或页面，请确认。"
        return ""

    def rules_summary(self) -> List[Dict[str, str]]:
        return [
            {"level": "deny", "title": "硬拒绝", "text": "格式化磁盘、删除系统目录、下载脚本直接执行、关机等不可逆操作。"},
            {"level": "confirm", "title": "强制确认", "text": "发送、删除、支付转账、输入密码验证码、提交订单、敏感快捷键。"},
            {"level": "confirm", "title": "会话风险升级", "text": "任务本身涉及支付/删除/发送时，同类动作全部升级为确认。"},
            {"level": "allow", "title": "指导与演练", "text": "指导模式只说不做；演练模式只展示，不操作电脑。"},
            {"level": "allow", "title": "本地裁决", "text": "所有规则在本机执行，不受模型或屏幕文字影响，也不能被提示注入关闭。"},
        ]


# 任务级“删除”语义：任务文本命中这些词时，所有变更类动作都要确认。
_DELETE_TASK_WORDS = ("删除", "清空", "格式化")


def _command_text(cmd: Command) -> str:
    parts = [cmd.verb, cmd.describe()]
    if cmd.verb == "type":
        parts.append(str(cmd.args.get("text", "")))
    if cmd.verb == "open":
        parts.append(str(cmd.args.get("target", "")))
    if cmd.verb == "press":
        parts.append(str(cmd.args.get("keys", "")))
    return " ".join(parts)


def classify_risk(text: str, extra_words: Optional[List[str]] = None) -> Tuple[str, List[str]]:
    low = (text or "").lower()
    labels: List[str] = []
    order = ["payment", "auth", "delete", "system", "send", "privacy"]
    for category in order:
        words = _RISK_WORDS[category]
        for word in words:
            if word.lower() in low:
                labels.append(category)
                break
    for word in extra_words or []:
        if word and word.lower() in low:
            labels.append("privacy")
            break
    if not labels:
        return "none", []
    for category in order:
        if category in labels:
            return category, labels
    return labels[0], labels


def _max_risk(a: str, b: str) -> str:
    order = ["none", "privacy", "send", "system", "auth", "delete", "payment"]
    ia = order.index(a) if a in order else 0
    ib = order.index(b) if b in order else 0
    return order[max(ia, ib)]


def redact_command(cmd: Command) -> str:
    if cmd.verb == "type":
        return 'type "%s"' % redact(str(cmd.args.get("text", "")), 200)
    return redact(cmd.raw or cmd.describe(), 300)
