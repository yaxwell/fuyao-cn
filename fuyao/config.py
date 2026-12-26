# -*- coding: utf-8 -*-
"""配置与密钥管理。

配置保存在 ~/.fuyao/config.json（JSON 便于 Python 3.8 读取，中文注释见文档）。
密钥优先从环境变量读取，其次系统钥匙串/密钥环，最后才是 0600 权限的本地文件。
配置文件与界面接口永远不返回明文密钥。
"""

from __future__ import annotations

import copy
import os
import re
import sys
from typing import Any, Dict, Optional

from .util import (
    ensure_dir,
    fuyao_home,
    mask_key,
    platform_key,
    read_json,
    run_cmd,
    write_json_atomic,
)

MODES = {
    "dry_run": "演练",
    "guide": "指导",
    "confirm": "陪驾",
    "auto": "自动",
}

MODE_DESCRIPTIONS = {
    "dry_run": "只规划、只展示将要点击的位置，不真正操作电脑。首次使用建议先用演练。",
    "guide": "只回答、只指向，不点击不输入；适合查资料、教步骤。",
    "confirm": "每一步操作前都在控制台请你确认；最稳妥。",
    "auto": "普通操作自动执行；发送、删除、支付等高风险操作仍会强制确认。",
}

DEFAULTS: Dict[str, Any] = {
    "version": 1,
    "provider": {
        "id": "demo",
        "name": "内置演示（离线）",
        "base_url": "",
        "model": "demo",
        "key_env": "",
        "vision": True,
        "temperature": 0.1,
        "max_tokens": 900,
        "timeout": 90,
        "stream": True,
        "stream_usage": False,
        "proxy": "",
        "headers": {},
    },
    "agent": {
        "mode": "dry_run",
        "max_steps": 12,
        "max_actions": 30,
        "actions_per_turn": 6,
        "settle_ms": 500,
        "change_wait_ms": 2500,
        "confirm_timeout": 60,
        "voice_reply": False,
        "task_history": True,
    },
    "capture": {
        "display": 0,
        "max_edge": 1280,
        "quality": 82,
        "format": "jpeg",
        "region": "",
    },
    "hotkey": {
        "enabled": True,
        "combo": "esc,esc",
        "window_ms": 900,
    },
    "voice": {
        "stt_url": "",
        "stt_model": "SenseVoiceSmall",
        "stt_key_env": "",
        "stt_language": "zh",
        "tts": "system",
        "tts_voice": "",
    },
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "open_browser": True,
    },
    "safety": {
        "extra_risky_words": [],
        "blocked_apps": [],
        "require_confirm_for_all": False,
        "confirm_sensitive_shortcuts": True,
    },
    "ui": {
        "theme": "auto",
        "font_size": "normal",
        "language": "zh-CN",
        "onboarding_done": False,
    },
    "privacy": {
        "telemetry": False,
        "store_screenshots": False,
        "keep_shots": 40,
    },
    "demo": {
        "enabled": False,
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def config_path() -> str:
    return os.path.join(fuyao_home(), "config.json")


def secrets_path() -> str:
    return os.path.join(fuyao_home(), "secrets.json")


def load_config() -> Dict[str, Any]:
    raw = read_json(config_path(), {})
    cfg = _deep_merge(DEFAULTS, raw if isinstance(raw, dict) else {})
    env_overrides = {
        "FUYAO_MODE": ("agent", "mode"),
        "FUYAO_PROVIDER": ("provider", "id"),
        "FUYAO_MODEL": ("provider", "model"),
        "FUYAO_BASE_URL": ("provider", "base_url"),
        "FUYAO_PORT": ("server", "port"),
    }
    for env_name, (section, key) in env_overrides.items():
        value = os.environ.get(env_name, "").strip()
        if not value:
            continue
        if key == "port":
            try:
                cfg[section][key] = int(value)
            except ValueError:
                pass
        else:
            cfg[section][key] = value
    validate_config(cfg)
    return cfg


def validate_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    agent = cfg.setdefault("agent", {})
    if agent.get("mode") not in MODES:
        agent["mode"] = "dry_run"
    try:
        agent["max_steps"] = max(1, min(30, int(agent.get("max_steps", 12))))
    except (TypeError, ValueError):
        agent["max_steps"] = 12
    try:
        agent["max_actions"] = max(1, min(120, int(agent.get("max_actions", 30))))
    except (TypeError, ValueError):
        agent["max_actions"] = 30
    try:
        agent["actions_per_turn"] = max(1, min(12, int(agent.get("actions_per_turn", 6))))
    except (TypeError, ValueError):
        agent["actions_per_turn"] = 6
    try:
        agent["settle_ms"] = max(0, min(5000, int(agent.get("settle_ms", 500))))
    except (TypeError, ValueError):
        agent["settle_ms"] = 500
    try:
        agent["change_wait_ms"] = max(0, min(15000, int(agent.get("change_wait_ms", 2500))))
    except (TypeError, ValueError):
        agent["change_wait_ms"] = 2500
    try:
        agent["confirm_timeout"] = max(10, min(300, int(agent.get("confirm_timeout", 60))))
    except (TypeError, ValueError):
        agent["confirm_timeout"] = 60
    server = cfg.setdefault("server", {})
    try:
        server["port"] = max(1024, min(65535, int(server.get("port", 8765))))
    except (TypeError, ValueError):
        server["port"] = 8765
    if not server.get("host"):
        server["host"] = "127.0.0.1"
    capture = cfg.setdefault("capture", {})
    try:
        capture["max_edge"] = max(480, min(2560, int(capture.get("max_edge", 1280))))
    except (TypeError, ValueError):
        capture["max_edge"] = 1280
    try:
        capture["quality"] = max(40, min(95, int(capture.get("quality", 82))))
    except (TypeError, ValueError):
        capture["quality"] = 82
    if capture.get("format") not in ("jpeg", "png", "webp"):
        capture["format"] = "jpeg"
    capture["region"] = str(capture.get("region", "") or "").strip()[:40]
    try:
        capture["display"] = max(0, int(capture.get("display", 0)))
    except (TypeError, ValueError):
        capture["display"] = 0
    privacy = cfg.setdefault("privacy", {})
    try:
        privacy["keep_shots"] = max(5, min(500, int(privacy.get("keep_shots", 40))))
    except (TypeError, ValueError):
        privacy["keep_shots"] = 40
    hotkey = cfg.setdefault("hotkey", {})
    hotkey["enabled"] = bool(hotkey.get("enabled", True))
    hotkey["combo"] = str(hotkey.get("combo", "esc,esc") or "esc,esc").strip()[:20]
    try:
        hotkey["window_ms"] = max(200, min(3000, int(hotkey.get("window_ms", 900))))
    except (TypeError, ValueError):
        hotkey["window_ms"] = 900
    provider = cfg.setdefault("provider", {})
    provider["proxy"] = str(provider.get("proxy", "") or "").strip()[:300]
    if provider["proxy"] and not re.match(r"^(http|socks5h?)://", provider["proxy"], re.I):
        provider["proxy"] = ""
    provider["stream_usage"] = bool(provider.get("stream_usage", False))
    agent["voice_reply"] = bool(agent.get("voice_reply", False))
    agent["task_history"] = bool(agent.get("task_history", True))
    voice = cfg.setdefault("voice", {})
    if voice.get("tts") not in ("system", "off"):
        voice["tts"] = "system"
    voice["tts_voice"] = str(voice.get("tts_voice", "") or "").strip()[:80]
    voice["stt_url"] = str(voice.get("stt_url", "") or "").strip()[:300]
    if voice["stt_url"] and not re.match(r"^https?://", voice["stt_url"], re.I):
        voice["stt_url"] = ""
    voice["stt_model"] = (str(voice.get("stt_model", "") or "").strip()[:80]) or "SenseVoiceSmall"
    if voice.get("stt_language") not in ("zh", "auto", "en", "yue"):
        voice["stt_language"] = "zh"
    key_env = str(voice.get("stt_key_env", "") or "").strip()
    voice["stt_key_env"] = key_env if re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,64}$", key_env) else ""
    ui = cfg.setdefault("ui", {})
    if ui.get("theme") not in ("auto", "light", "dark"):
        ui["theme"] = "auto"
    if ui.get("font_size") not in ("normal", "large", "xlarge"):
        ui["font_size"] = "normal"
    ui["language"] = str(ui.get("language", "zh-CN") or "zh-CN")[:20]
    ui["onboarding_done"] = bool(ui.get("onboarding_done", False))
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    validate_config(cfg)
    # 永远不把密钥写进 config.json
    clean = copy.deepcopy(cfg)
    clean.get("provider", {}).pop("api_key", None)
    write_json_atomic(config_path(), clean, private=False)


def public_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """给前端的安全视图：不含任何密钥；只告诉前端“有没有配”。"""
    out = copy.deepcopy(cfg)
    prov = out.setdefault("provider", {})
    prov.pop("api_key", None)
    prov["key_set"] = bool(resolve_api_key(out, out["provider"].get("id", "")))
    prov["key_env"] = out["provider"].get("key_env", "")
    out["home"] = fuyao_home()
    out["modes"] = MODES
    out["mode_descriptions"] = MODE_DESCRIPTIONS
    return out


# 前端 / 接口允许修改的字段白名单（update_config 与 server._whitelist_patch 共用）
PATCH_FIELDS: Dict[str, set] = {
    "provider": {"id", "name", "base_url", "model", "key_env", "vision", "temperature",
                 "max_tokens", "timeout", "stream", "stream_usage", "proxy", "headers"},
    "agent": {"mode", "max_steps", "max_actions", "actions_per_turn", "settle_ms",
              "change_wait_ms", "confirm_timeout", "voice_reply", "task_history"},
    "capture": {"display", "max_edge", "quality", "format", "region"},
    "voice": {"stt_url", "stt_model", "stt_key_env", "stt_language", "tts", "tts_voice"},
    "server": {"host", "port", "open_browser"},
    "safety": {"extra_risky_words", "blocked_apps", "require_confirm_for_all",
               "confirm_sensitive_shortcuts"},
    "ui": {"theme", "font_size", "language", "onboarding_done"},
    "privacy": {"telemetry", "store_screenshots", "keep_shots"},
    "hotkey": {"enabled", "combo", "window_ms"},
}


def update_config(patch: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把前端提交的局部配置合并进来，只接受已知字段。"""
    current = cfg if cfg is not None else load_config()
    for section, keys in PATCH_FIELDS.items():
        incoming = patch.get(section)
        if not isinstance(incoming, dict):
            continue
        target = current.setdefault(section, {})
        for key in keys:
            if key in incoming:
                target[key] = copy.deepcopy(incoming[key])
    validate_config(current)
    save_config(current)
    return current


# ---------------------------------------------------------------------------
# 密钥存储
# ---------------------------------------------------------------------------


class SecretStore:
    """密钥存储：环境变量 → 系统钥匙串/密钥环 → 0600 本地文件。

    macOS 使用 `security`（钥匙串），Linux 若有 `secret-tool` 使用 Secret Service，
    Windows 使用 PowerShell DPAPI 加密文件；都不可用时回退到仅本人可读的 JSON。
    绝不打印密钥明文。
    """

    SERVICE = "fuyao"

    def __init__(self, use_keychain: bool = True) -> None:
        self.home = fuyao_home()
        self.file = secrets_path()
        self.use_keychain = use_keychain and os.environ.get("FUYAO_NO_KEYCHAIN", "") not in ("1", "true")

    def _file_all(self) -> Dict[str, str]:
        data = read_json(self.file, {})
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}

    def _file_get(self, name: str) -> str:
        return self._file_all().get(name, "")

    def _file_set(self, name: str, value: str) -> None:
        keys = self._file_all()
        keys[name] = value
        write_json_atomic(self.file, keys, private=True)

    def _keychain_get(self, name: str) -> str:
        try:
            if platform_key() == "macos":
                proc = run_cmd(
                    ["security", "find-generic-password", "-s", self.SERVICE, "-a", name, "-w"],
                    timeout=8,
                )
                if proc.returncode == 0:
                    return proc.stdout.decode("utf-8", "replace").strip()
            elif platform_key() == "linux":
                if not _which("secret-tool"):
                    return ""
                proc = run_cmd(
                    ["secret-tool", "lookup", "service", self.SERVICE, "key", name], timeout=8
                )
                if proc.returncode == 0:
                    return proc.stdout.decode("utf-8", "replace").strip()
            elif platform_key() == "windows":
                # DPAPI：用当前 Windows 用户加密后存到独立文件
                path = os.path.join(self.home, "secrets", name + ".dpapi")
                if not os.path.exists(path):
                    return ""
                script = (
                    "$p = '%s'; $enc = Get-Content -Raw -LiteralPath $p; "
                    "$sec = ConvertTo-SecureString $enc; "
                    "$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec); "
                    "[Console]::Out.Write([Runtime.InteropServices.Marshal]::PtrToStringBSTR($b))"
                ) % _ps_quote(path)
                proc = run_cmd(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=12
                )
                if proc.returncode == 0:
                    return decode_ps(proc.stdout).strip()
        except Exception:
            return ""
        return ""

    def _keychain_set(self, name: str, value: str) -> bool:
        try:
            if platform_key() == "macos":
                proc = run_cmd(
                    ["security", "add-generic-password", "-U", "-s", self.SERVICE, "-a", name, "-w", value],
                    timeout=10,
                )
                return proc.returncode == 0
            if platform_key() == "linux":
                if not _which("secret-tool"):
                    return False
                proc = run_cmd(
                    ["secret-tool", "store", "--label", "FuYao " + name, "service", self.SERVICE, "key", name],
                    timeout=10,
                    input_bytes=value.encode("utf-8"),
                )
                return proc.returncode == 0
            if platform_key() == "windows":
                folder = ensure_dir(os.path.join(self.home, "secrets"))
                path = os.path.join(folder, name + ".dpapi")
                script = (
                    "$s = [Console]::In.ReadToEnd(); $sec = ConvertTo-SecureString $s -AsPlainText -Force; "
                    "ConvertFrom-SecureString $sec | Set-Content -LiteralPath '%s' -Encoding UTF8"
                ) % _ps_quote(path)
                proc = run_cmd(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                    timeout=12,
                    input_bytes=value.encode("utf-8"),
                )
                return proc.returncode == 0
        except Exception:
            return False
        return False

    def get(self, name: str) -> str:
        if not name:
            return ""
        if self.use_keychain:
            value = self._keychain_get(name)
            if value:
                return value
        return self._file_get(name)

    def set(self, name: str, value: str, prefer_keychain: bool = True) -> str:
        """返回实际存储方式：keychain / file。"""
        if not name:
            raise ValueError("缺少密钥名称")
        value = (value or "").strip()
        if not value:
            self.delete(name)
            return "deleted"
        if prefer_keychain and self.use_keychain and self._keychain_set(name, value):
            # 钥匙串成功后清理本地副本，避免两份
            keys = self._file_all()
            if name in keys:
                keys.pop(name, None)
                write_json_atomic(self.file, keys, private=True)
            return "keychain"
        self._file_set(name, value)
        return "file"

    def delete(self, name: str) -> None:
        keys = self._file_all()
        if name in keys:
            keys.pop(name, None)
            write_json_atomic(self.file, keys, private=True)
        try:
            if platform_key() == "macos":
                run_cmd(["security", "delete-generic-password", "-s", self.SERVICE, "-a", name], timeout=8)
            elif platform_key() == "linux" and _which("secret-tool"):
                run_cmd(["secret-tool", "clear", "service", self.SERVICE, "key", name], timeout=8)
            elif platform_key() == "windows":
                path = os.path.join(self.home, "secrets", name + ".dpapi")
                if os.path.exists(path):
                    os.unlink(path)
        except Exception:
            pass

    def has(self, name: str) -> bool:
        return bool(self.get(name))


def resolve_api_key(cfg: Dict[str, Any], provider_id: str = "") -> str:
    """按优先级取密钥：FUYAO_API_KEY → 供应商环境变量 → 系统钥匙串/密钥环 → 本地文件。"""
    current = cfg.get("provider", {})
    pid = provider_id or current.get("id", "")
    if pid == "demo":
        return ""
    global_key = os.environ.get("FUYAO_API_KEY", "").strip()
    if global_key:
        return global_key
    # 只有查询当前供应商时才使用它的 env/legacy 字段，避免串用其他供应商的密钥
    same = (not provider_id) or provider_id == current.get("id")
    env_name = (current.get("key_env") or "").strip() if same else ""
    if env_name:
        env_value = os.environ.get(env_name, "").strip()
        if env_value:
            return env_value
    legacy = (current.get("api_key") or "").strip() if same else ""
    if legacy:
        return legacy
    return SecretStore().get(pid)


def key_status(cfg: Dict[str, Any], provider_id: str = "") -> Dict[str, Any]:
    """密钥状态。provider_id 优先，否则用配置里当前供应商。"""
    provider = cfg.get("provider", {})
    pid = provider_id or provider.get("id", "")
    key = resolve_api_key(cfg, pid)
    return {
        "set": bool(key),
        "masked": mask_key(key) if key else "",
        "env": provider.get("key_env", ""),
        "provider": pid,
    }


def saved_key_providers() -> list:
    """本机已存过密钥的供应商（只列名字，不含密钥）。"""
    store = SecretStore()
    names = set(store._file_all().keys())  # 本地文件
    for known in ("deepseek", "doubao", "qwen", "moonshot", "zhipu", "baichuan",
                  "ernie", "hunyuan", "xinghuo", "openai", "custom", "stt"):
        try:
            if store.get(known):
                names.add(known)
        except Exception:
            continue
    return sorted(n for n in names if n)


def _ps_quote(text: str) -> str:
    return str(text).replace("'", "''")


def _which(name: str) -> Optional[str]:
    from .util import which

    return which(name)


def decode_ps(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16-le", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")
