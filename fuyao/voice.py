# -*- coding: utf-8 -*-
"""本地语音播报进程管理：可以真正“停止朗读”。

此前的实现用 Popen 启动 `say`/`spd-say` 后就把进程丢了，界面点“紧急停止”
只能停任务，停不了已经排队的语音。这里统一登记正在朗读的子进程：

- `speak()` 启动前先 `stop_speaking()`，避免两段语音叠在一起；
- `stop_speaking()` 对每个子进程先 terminate、超时再 kill，Windows 用
  `taskkill /T /F` 结束整个进程树（PowerShell → SAPI 是两层）；
- 没有任何进程时也返回成功，语义是“现在没有声音”。

不引入额外依赖，仍然是标准库 subprocess。
"""

from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import threading
from typing import Any, Dict, List, Optional, Tuple

from .util import decode_process_output, platform_key, run_cmd

_LOCK = threading.Lock()
_PROCS: List[Tuple[int, subprocess.Popen]] = []
_SEQ = itertools.count(1)


def _reap() -> None:
    """清理已经自己结束的进程句柄。"""
    global _PROCS
    _PROCS = [(pid, proc) for pid, proc in _PROCS if proc.poll() is None]


def active_count() -> int:
    with _LOCK:
        _reap()
        return len(_PROCS)


def register(proc: subprocess.Popen) -> int:
    with _LOCK:
        _reap()
        ident = next(_SEQ)
        _PROCS.append((ident, proc))
        return ident


def stop_speaking() -> Dict[str, Any]:
    """停止所有正在朗读的本地语音进程，返回停掉的数量。"""
    with _LOCK:
        _reap()
        procs = list(_PROCS)
        _PROCS.clear()
    stopped = 0
    for _ident, proc in procs:
        if proc.poll() is not None:
            continue
        try:
            if platform_key() == "windows":
                run_cmd(["taskkill", "/PID", str(proc.pid), "/T", "/F"], timeout=8)
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=1.2)
                except Exception:
                    proc.kill()
            stopped += 1
        except Exception:
            try:
                proc.kill()
                stopped += 1
            except Exception:
                pass
    return {"stopped": stopped, "running": active_count()}


def speak_process(args: List[str], env: Optional[Dict[str, str]] = None) -> subprocess.Popen:
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    register(proc)
    return proc


def tts_backends() -> Tuple[str, bool, str]:
    key = platform_key()
    if key == "macos" and shutil.which("say"):
        return "macos-say", True, "使用系统自带中文语音"
    if key == "windows" and shutil.which("powershell"):
        return "windows-sapi", True, "使用 Windows 语音合成"
    if key == "linux":
        if shutil.which("spd-say"):
            return "linux-spd-say", True, "使用 speech-dispatcher"
        if shutil.which("espeak-ng") or shutil.which("espeak"):
            return "linux-espeak", True, "使用 espeak（中文音色取决于系统）"
    return "none", False, "当前系统没有可用的本地语音合成"


def tts_config() -> Dict[str, Any]:
    from .config import load_config

    voice = load_config().get("voice", {})
    return {
        "engine": voice.get("tts", "system"),
        "voice": voice.get("tts_voice", ""),
    }


_VOICES_LOCK = threading.Lock()
_VOICES_CACHE: Optional[List[Dict[str, str]]] = None


def list_voices(force: bool = False) -> list:
    """列出可用的中文音色。结果只在本进程首次枚举，之后走缓存。

    枚举音色在 macOS 上要启动一次 `say -v ?`（约 0.4 秒），而 /api/state
    会被前端频繁轮询；缓存后状态接口不再反复拉起子进程。
    """
    global _VOICES_CACHE
    if _VOICES_CACHE is not None and not force:
        return [dict(v) for v in _VOICES_CACHE]
    key = platform_key()
    voices: List[Dict[str, str]] = []
    if key == "macos" and shutil.which("say"):
        try:
            proc = run_cmd(["say", "-v", "?"], timeout=8)
            for line in decode_process_output(proc.stdout).splitlines():
                if "zh_" in line or "zh-" in line:
                    voices.append({"name": line.split()[0], "raw": line})
        except Exception:
            pass
    elif key == "windows" and shutil.which("powershell"):
        try:
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
            )
            proc = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=10)
            for line in decode_process_output(proc.stdout).splitlines():
                name = line.strip()
                if name:
                    voices.append({"name": name, "raw": name})
        except Exception:
            pass
    with _VOICES_LOCK:
        _VOICES_CACHE = [dict(v) for v in voices]
    return voices


def speak(text: str, voice: Optional[str] = None) -> Tuple[bool, str]:
    """异步朗读一句话，会先打断上一段未读完的语音。返回 (是否成功, 消息)。"""
    text = (text or "").strip()
    if not text:
        return False, "没有可朗读内容"
    cfg = tts_config()
    engine = cfg.get("engine", "system")
    if engine == "off":
        return False, "语音播报已关闭"
    voice = voice or cfg.get("voice") or None
    key = platform_key()
    try:
        # 先停掉上一段：避免“扶摇回应”和“任务总结”叠在一起
        stop_speaking()
        if key == "macos" and shutil.which("say"):
            args = ["say"]
            if voice:
                args += ["-v", voice]
            args += [text[:500]]
            speak_process(args)
            return True, "朗读中"
        if key == "windows":
            # 不经过 shell 拼接，用环境变量传文本，避免引号/中文注入
            env = dict(os.environ)
            env["FUYAO_TTS_TEXT"] = text[:500]
            voice_line = ""
            if voice:
                env["FUYAO_TTS_VOICE"] = voice
                voice_line = "$s.SelectVoice($env:FUYAO_TTS_VOICE);"
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "try {$s.SelectVoiceByHints('NotSet', 'NotSet', 0, [System.Globalization.CultureInfo]::GetCultureInfo('zh-CN'))} catch {};"
                + voice_line
                + "$s.Speak($env:FUYAO_TTS_TEXT)"
            )
            speak_process(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
            )
            return True, "朗读中"
        if key == "linux":
            if shutil.which("spd-say"):
                speak_process(["spd-say", "-l", "zh", text[:500]])
                return True, "朗读中"
            if shutil.which("espeak-ng"):
                speak_process(["espeak-ng", "-v", "zh", text[:500]])
                return True, "朗读中"
    except Exception as exc:
        return False, "朗读失败：%s" % exc
    return False, "当前系统没有可用的本地语音合成"


# ---------------------------------------------------------------------------
# STT
# ---------------------------------------------------------------------------


def stt_config() -> Dict[str, Any]:
    from .config import load_config

    voice = load_config().get("voice", {})
    return {
        "url": (voice.get("stt_url") or "").strip(),
        "model": voice.get("stt_model") or "SenseVoiceSmall",
        "key_env": voice.get("stt_key_env") or "",
        "language": voice.get("stt_language") or "zh",
    }


def stt_ready() -> Tuple[bool, str]:
    cfg = stt_config()
    if not cfg["url"]:
        return False, "未配置语音识别服务（设置 → 语音 → 识别地址），当前仅支持文字输入"
    return True, "已配置：%s" % cfg["url"]


def _multipart(fields: Dict[str, str], files: Dict[str, Tuple[str, bytes, str]]) -> Tuple[bytes, str]:
    import uuid

    boundary = "----fuyao" + uuid.uuid4().hex
    body = bytearray()
    for name, value in fields.items():
        body += ("--%s\r\n" % boundary).encode()
        body += ('Content-Disposition: form-data; name="%s"\r\n\r\n' % name).encode("utf-8")
        body += str(value).encode("utf-8") + b"\r\n"
    for name, (filename, data, content_type) in files.items():
        body += ("--%s\r\n" % boundary).encode()
        body += (
            'Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (name, filename)
        ).encode("utf-8")
        body += ("Content-Type: %s\r\n\r\n" % content_type).encode("utf-8")
        body += data + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    return bytes(body), "multipart/form-data; boundary=%s" % boundary


def _stt_proxy() -> str:
    """语音识别请求沿用模型供应商的代理配置（内网/抓包场景同样适用）。"""
    try:
        from .config import load_config

        return str(load_config().get("provider", {}).get("proxy") or "").strip()
    except Exception:
        return ""


def transcribe(audio: bytes, filename: str = "speech.webm", content_type: str = "audio/webm",
               proxy: Optional[str] = None) -> Dict[str, Any]:
    """把音频转给配置的 STT 服务。没有配置就明确说明，不上传。

    返回的 ``kind`` 字段用于让接口层区分 HTTP 状态码：
    config（未配置）/ input（音频为空或过长）→ 400；upstream（上游失败）→ 502。
    """
    import json
    import urllib.error
    import urllib.request

    cfg = stt_config()
    if not cfg["url"]:
        return {"ok": False, "kind": "config",
                "error": "未配置语音识别服务。可在设置中填本机 FunASR/whisper 服务地址，或继续用文字输入。"}
    if not audio:
        return {"ok": False, "kind": "input", "error": "没有收到音频"}
    if len(audio) > 16 * 1024 * 1024:
        return {"ok": False, "kind": "input", "error": "录音过长，请分段说话"}
    headers = {}
    key = ""
    if cfg["key_env"]:
        key = os.environ.get(cfg["key_env"], "")
    if not key:
        try:
            from .config import SecretStore

            key = SecretStore().get("stt")
        except Exception:
            key = ""
    if key:
        headers["Authorization"] = "Bearer %s" % key
    fields = {"model": cfg["model"], "language": cfg["language"]}
    body, ctype = _multipart(fields, {"file": (filename, audio, content_type)})
    headers["Content-Type"] = ctype
    req = urllib.request.Request(cfg["url"], data=body, headers=headers, method="POST")
    proxy_url = (proxy if proxy is not None else _stt_proxy()).strip()
    try:
        from .proxy import ProxyConfigError, build_opener

        try:
            opener = build_opener(proxy_url)
        except ProxyConfigError as exc:
            return {"ok": False, "kind": "config", "error": "代理地址配置有误：%s" % str(exc)}
        with opener.open(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except ValueError:
            return {"ok": True, "text": raw.strip()}
        text = ""
        if isinstance(data, dict):
            text = data.get("text") or data.get("result") or ""
            if not text and isinstance(data.get("data"), dict):
                text = data["data"].get("text") or ""
            if not text and isinstance(data.get("choices"), list) and data["choices"]:
                text = (data["choices"][0].get("message") or {}).get("content") or ""
        return {"ok": True, "text": str(text).strip()}
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        return {"ok": False, "kind": "upstream", "error": "语音识别服务返回 HTTP %d" % exc.code}
    except Exception as exc:
        return {"ok": False, "kind": "upstream", "error": "语音识别失败：%s" % str(exc)[:200]}
