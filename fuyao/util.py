# -*- coding: utf-8 -*-
"""通用工具：路径、配置读写、脱敏、子进程、平台识别。

全部使用标准库，兼容 Python 3.8，兼容中文路径与中文用户名。
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

APP_DIR_NAME = ".fuyao"
LOG_MAX_BYTES = 4 * 1024 * 1024


def fuyao_home() -> str:
    """扶摇的数据目录。FUYAO_HOME 优先，便于国产化私有化部署。"""
    custom = os.environ.get("FUYAO_HOME", "").strip()
    path = os.path.abspath(os.path.expanduser(custom)) if custom else os.path.join(
        os.path.expanduser("~"), APP_DIR_NAME
    )
    ensure_dir(path)
    ensure_dir(os.path.join(path, "logs"))
    ensure_dir(os.path.join(path, "cache"))
    return path


def ensure_dir(path: str) -> str:
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        os.makedirs(path, exist_ok=True)
    return path


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_str() -> str:
    return datetime.now().strftime("%Y%m%d")


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json_atomic(path: str, data: Any, private: bool = False) -> None:
    """原子写入，避免断电/中文路径下写坏配置。"""
    folder = os.path.dirname(os.path.abspath(path))
    ensure_dir(folder)
    fd, tmp = tempfile.mkstemp(prefix=".fuyao-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        if private:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def append_jsonl(path: str, record: Dict[str, Any], private: bool = True) -> None:
    """追加一行 JSON；超过上限自动轮转，日志不无限增长。"""
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        if private:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except OSError:
        pass


def read_jsonl(path: str, limit: int = 200) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    if limit > 0:
        return rows[-limit:]
    return rows


_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(sk|ak|api[_-]?key|token|secret|password|passwd|pwd)\s*[:=]\s*['\"]?([A-Za-z0-9_\-\.]{8,})"),
    # 常见密钥前缀：即使没有 "api_key=" 这样的前缀，也不能把密钥原样写进日志或任务历史。
    re.compile(r"\b(sk|ak|rk|pk)-[A-Za-z0-9_\-\.]{8,}", re.I),
    re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}", re.I),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}", re.I),
    re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.=]{8,}", re.I),
    re.compile(r"\b[A-Za-z0-9_\-]{28,}\b"),
]


def redact(text: str, limit: int = 4000) -> str:
    """日志脱敏：API Key、口令、超长随机串不落盘。"""
    if not text:
        return ""
    out = str(text)[:limit]
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(lambda m: (m.group(1) + ": ***") if m.groups() else "***", out)
    return out


def mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return key[:4] + "…" + key[-4:]


def which(name: str) -> Optional[str]:
    return shutil.which(name)


def run_cmd(
    args: List[str],
    timeout: float = 20.0,
    input_bytes: Optional[bytes] = None,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    """运行外部命令。不经过 shell，杜绝拼接注入；中文参数按 UTF-8 传递。"""
    return subprocess.run(
        args,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        env=env,
        check=False,
    )


def decode_process_output(data: bytes) -> str:
    for encoding in ("utf-8", sys.getfilesystemencoding() or "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def platform_key() -> str:
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    return "linux"


def platform_name() -> str:
    return {"macos": "macOS", "windows": "Windows", "linux": "Linux/国产系统"}.get(
        platform_key(), platform.system()
    )


def linux_distro() -> str:
    """识别统信 UOS、麒麟、openKylin、Deepin。"""
    if sys.platform != "linux":
        return ""
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            name = ""
            version = ""
            for line in text.splitlines():
                if line.startswith("PRETTY_NAME="):
                    name = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith("VERSION_ID="):
                    version = line.split("=", 1)[1].strip().strip('"')
            return (name + (" " + version if version else "")).strip()
        except OSError:
            continue
    return ""


def is_wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY")) and not os.environ.get("FUYAO_FORCE_X11")


def is_retina_like() -> bool:
    return platform_key() == "macos"


def human_bytes(num: int) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "%.1f %s" % (value, unit)
        value /= 1024.0
    return "%.1f GB" % value


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def truncate(text: str, limit: int) -> str:
    if text is None:
        return ""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def setup_logger(name: str = "fuyao") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    try:
        handler = logging.FileHandler(
            os.path.join(fuyao_home(), "logs", "fuyao.log"), encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger


def uptime_human(start_ts: float) -> str:
    seconds = max(0, int(time.time() - start_ts))
    if seconds < 60:
        return "%d 秒" % seconds
    minutes = seconds // 60
    if minutes < 60:
        return "%d 分钟" % minutes
    return "%d 小时 %d 分钟" % (minutes // 60, minutes % 60)


def open_url(url: str) -> bool:
    """打开系统默认浏览器，失败不抛出。"""
    try:
        if platform_key() == "macos":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif platform_key() == "windows":
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(
                ["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        return True
    except Exception:
        return False