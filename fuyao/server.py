# -*- coding: utf-8 -*-
"""本地 Web 服务：控制台界面 + SSE 事件流 + 配置/密钥/语音接口。

安全前提：
- 只绑定 127.0.0.1（除非显式 FUYAO_HOST）；
- 校验 Host 与 Origin，阻止 DNS Rebinding 与跨站请求；
- 密钥只写不读（接口返回掩码，日志脱敏）；
- 可选 FUYAO_TOKEN 环境变量作为访问令牌。
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
import time
import uuid
import webbrowser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .brain import Brain, BrainEvent
from .config import (
    MODES,
    MODE_DESCRIPTIONS,
    PATCH_FIELDS,
    SecretStore,
    key_status,
    load_config,
    public_config,
    resolve_api_key,
    save_config,
    update_config,
)
from .providers import available_providers, build_provider
from .util import (
    append_jsonl,
    decode_process_output,
    ensure_dir,
    fuyao_home,
    fuyao_home as home_dir,
    linux_distro,
    now_iso,
    platform_key,
    platform_name,
    read_jsonl,
    redact,
    run_cmd,
    which,
)
from .voice import list_voices, speak, stt_ready, stop_speaking, transcribe, tts_backends

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_BODY = 20 * 1024 * 1024
SSE_HEARTBEAT = 12.0
TOKEN_COOKIE = "fuyao_token"


class _PayloadTooLarge(ValueError):
    """请求体超过上限；do_POST 统一转成 413。"""


MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
}


class Hub:
    """事件总线：多客户端 SSE 订阅 + 需确认动作的等待。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.clients: List[queue.Queue] = []
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.logs: List[Dict[str, Any]] = []
        self.run_id: Optional[str] = None
        self.running = False
        self.stop_event: Optional[threading.Event] = None
        self.mode_override: Optional[str] = None

    # -------------------------------------------------------------- clients

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            try:
                self.clients.remove(q)
            except ValueError:
                pass

    def publish(self, event: Dict[str, Any]) -> None:
        if event.get("type") == "confirm":
            data = event.setdefault("data", {})
            cid = uuid.uuid4().hex[:12]
            data["id"] = cid
            self.pending[cid] = {"event": threading.Event(), "approved": False}
        if event.get("type") == "log":
            data = event.get("data", {})
            self.logs.append(data)
            if len(self.logs) > 300:
                del self.logs[:-300]
        payload = dict(event)
        if self.run_id:
            payload.setdefault("run_id", self.run_id)
        with self._lock:
            clients = list(self.clients)
        raw = "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
        for q in clients:
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(raw)
            except Exception:
                pass

    def resolve_confirm(self, cid: str, approved: bool) -> bool:
        entry = self.pending.pop(cid, None)
        if not entry:
            return False
        entry["approved"] = bool(approved)
        entry["event"].set()
        return True

    def cancel_all_confirms(self) -> None:
        for cid, entry in list(self.pending.items()):
            entry["approved"] = False
            entry["event"].set()
        self.pending.clear()


class AppState:
    def __init__(self, demo_default: bool = False) -> None:
        self.cfg = load_config()
        self.hub = Hub()
        self.demo_default = demo_default
        self._brains: Dict[str, Brain] = {}
        self._brain_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self.started_at = time.time()
        self.dirty = False
        self.hotkey: Optional[Any] = None

    # ---------------------------------------------------------------- hotkey

    def start_hotkey(self) -> None:
        """启动全局急停监听。失败不影响服务，只是没有全局热键。"""
        try:
            from .hotkey import PanicHotkey

            cfg = load_config().get("hotkey", {})
            if self.hotkey is not None:
                try:
                    self.hotkey.stop()
                except Exception:
                    pass
                self.hotkey = None
            if not bool(cfg.get("enabled", True)):
                return
            self.hotkey = PanicHotkey(
                combo=str(cfg.get("combo", "esc,esc")),
                window_ms=int(cfg.get("window_ms", 900)),
                on_panic=lambda: self.panic("全局热键"),
            )
            self.hotkey.start()
        except Exception:
            self.hotkey = None

    def panic(self, source: str = "急停") -> Dict[str, Any]:
        """紧急停止：停任务、取消确认、停语音、切回演练模式。"""
        ev = self.hub.stop_event
        if ev is not None:
            ev.set()
        self.hub.cancel_all_confirms()
        with self._brain_lock:
            for b in self._brains.values():
                try:
                    b.stop_all()
                except Exception:
                    pass
        try:
            stopped_voice = stop_speaking()
        except Exception:
            stopped_voice = {"stopped": 0, "running": 0}
        cfg = load_config()
        cfg.setdefault("agent", {})["mode"] = "dry_run"
        try:
            save_config(cfg)
        except Exception:
            pass
        self.dirty = True
        self.hub.publish({"type": "log", "data": {
            "title": "紧急停止（%s）" % source,
            "detail": "已停止任务与语音，并切回演练模式",
            "status": "risk", "ts": now_iso(),
        }})
        self.hub.publish({"type": "panic", "data": {"source": source}})
        return {"voice": stopped_voice}

    # ----------------------------------------------------------------- brains

    def brain(self, demo: bool) -> Brain:
        key = "demo" if demo else "real"
        with self._brain_lock:
            b = self._brains.get(key)
            if b is None:
                cfg = self._cfg_for_mode()
                b = Brain(cfg, demo=demo)
                self._brains[key] = b
            elif not demo and self.dirty:
                # 配置改了，重建真实执行器
                b = Brain(self._cfg_for_mode(), demo=False)
                self._brains[key] = b
                self.dirty = False
            else:
                b.cfg = self._cfg_for_mode()
                mode = b.cfg.get("agent", {}).get("mode", "dry_run")
                b.mode = mode if not demo else b.mode
            return b

    def _cfg_for_mode(self) -> Dict[str, Any]:
        return load_config()

    def apply_mode(self, mode: Optional[str], demo: bool) -> str:
        cfg = load_config()
        current = str(cfg.get("agent", {}).get("mode", "dry_run"))
        chosen = mode if mode in MODES else current
        if demo:
            chosen = "auto"
        return chosen

    def reset_demo(self) -> None:
        with self._brain_lock:
            self._brains.pop("demo", None)

    def config_changed(self) -> None:
        self.dirty = True


def _host_allowed(host_header: str) -> bool:
    if not host_header:
        return True
    host = host_header.split(":")[0].strip().lower()
    return host in ("127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0")


def _origin_allowed(origin: str, port: int) -> bool:
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
        host = (parsed.hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1") and int(parsed.port or 80) == port
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "FuYao/" + __version__
    protocol_version = "HTTP/1.0"

    # ------------------------------------------------------------- utilities

    def log_message(self, fmt: str, *args: Any) -> None:  # 静默默认访问日志
        return

    @property
    def app(self) -> AppState:
        return self.server.app  # type: ignore[attr-defined]

    def _port(self) -> int:
        return int(self.server.server_address[1])  # type: ignore[attr-defined]

    def _expected_token(self) -> str:
        return os.environ.get("FUYAO_TOKEN", "").strip()

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return ""
        try:
            jar = SimpleCookie()
            jar.load(raw)
        except CookieError:
            return ""
        morsel = jar.get(TOKEN_COOKIE)
        return unquote(morsel.value) if morsel else ""

    def _query_token(self) -> str:
        try:
            qs = parse_qs(urlparse(self.path).query)
        except Exception:
            return ""
        return (qs.get("token") or [""])[0]

    def _token_ok(self) -> bool:
        """令牌三种携带方式：X-Fuyao-Token 头、Cookie、?token= 查询参数。

        头用于脚本/CLI；?token= 用于浏览器首次打开；服务端随即换成
        HttpOnly Cookie 并重定向，后续 fetch 与 SSE 都会自动带上。
        """
        expected = self._expected_token()
        if not expected:
            return True
        given = (self.headers.get("X-Fuyao-Token", "") or self._cookie_token()
                 or self._query_token())
        if not given:
            return False
        try:
            # 用 UTF-8 字节比较，允许含非 ASCII 字符的强令牌（查询参数方式）
            return hmac.compare_digest(str(given).encode("utf-8"), expected.encode("utf-8"))
        except Exception:
            return False

    def _token_cookie_header(self) -> str:
        jar = SimpleCookie()
        # Cookie 头只允许 ASCII：对令牌做百分号编码，读取时再解码
        jar[TOKEN_COOKIE] = quote(self._expected_token(), safe="")
        jar[TOKEN_COOKIE]["path"] = "/"
        jar[TOKEN_COOKIE]["httponly"] = True
        jar[TOKEN_COOKIE]["samesite"] = "Strict"
        return jar.output(header="").strip()

    def _guard(self) -> bool:
        if not _host_allowed(self.headers.get("Host", "")):
            self._json({"ok": False, "error": "Host 不被允许"}, 403)
            return False
        origin = self.headers.get("Origin", "")
        if origin and not _origin_allowed(origin, self._port()):
            self._json({"ok": False, "error": "Origin 不被允许"}, 403)
            return False
        if not self._token_ok():
            self._json({"ok": False, "error": "缺少或错误的访问令牌"}, 401)
            return False
        return True

    def _read_body(self, limit: int = MAX_BODY) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        if length > limit:
            raise _PayloadTooLarge("请求体过大")
        chunks: List[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _json_body(self) -> Dict[str, Any]:
        raw = self._read_body(2 * 1024 * 1024)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _send(self, code: int, body: bytes, content_type: str,
              extra: Optional[Dict[str, str]] = None) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _json(self, data: Any, code: int = 200,
              extra: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8", extra)

    # --------------------------------------------------------------- routing

    def do_GET(self) -> None:
        try:
            self._route_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._json({"ok": False, "error": "服务内部错误：%s" % redact(str(exc), 200)}, 500)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        try:
            if not self._guard():
                return
            self._route_post()
        except _PayloadTooLarge as exc:
            self._json({"ok": False, "error": str(exc)}, 413)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._json({"ok": False, "error": "服务内部错误：%s" % redact(str(exc), 200)}, 500)

    def _method_not_allowed(self) -> None:
        """未实现的方法统一返回 405 JSON + Allow，而不是 BaseHTTPRequestHandler 默认的 501 HTML 页。"""
        try:
            if not self._guard():
                return
            self._json({"ok": False, "error": "不支持的请求方法：%s" % self.command}, 405,
                       {"Allow": "GET, HEAD, POST"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._json({"ok": False, "error": "服务内部错误：%s" % redact(str(exc), 200)}, 500)

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def _route_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        # 浏览器首次用 ?token=... 打开：校验通过后写入 HttpOnly Cookie，并重定向去掉地址栏里的令牌
        if path in ("/", "/index.html") and self._expected_token() and self._query_token():
            if not _host_allowed(self.headers.get("Host", "")):
                return self._json({"ok": False, "error": "Host 不被允许"}, 403)
            origin = self.headers.get("Origin", "")
            if origin and not _origin_allowed(origin, self._port()):
                return self._json({"ok": False, "error": "Origin 不被允许"}, 403)
            if self._token_ok():
                target = "/"
                if parsed.query:
                    rest = "&".join(
                        part for part in parsed.query.split("&")
                        if not part.startswith("token=")
                    )
                    target += ("?" + rest) if rest else ""
                self._send(302, b"", "text/plain; charset=utf-8", {
                    "Location": target,
                    "Set-Cookie": self._token_cookie_header(),
                })
                return
            return self._json({"ok": False, "error": "访问令牌不正确"}, 401)
        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/"):])
        if path == "/favicon.ico":
            return self._serve_static("favicon.svg")
        if not self._guard():
            return
        if path == "/api/state":
            return self._json(self._state_payload())
        if path == "/api/events":
            return self._sse()
        if path == "/api/logs":
            return self._json({"ok": True, "logs": self.app.hub.logs[-150:]})
        if path == "/api/tasks":
            rows = read_jsonl(os.path.join(fuyao_home(), "tasks.jsonl"), 60)
            rows.reverse()
            return self._json({"ok": True, "tasks": rows})
        if path == "/api/history":
            return self._get_history(parsed)
        if path.startswith("/api/history/"):
            return self._get_history_detail(unquote(path[len("/api/history/"):]))
        if path == "/api/screenshots":
            return self._list_screenshots()
        if path.startswith("/api/screenshots/"):
            return self._serve_screenshot(unquote(path[len("/api/screenshots/"):]))
        if path == "/api/frame":
            demo = parsed.query.find("demo=1") >= 0
            return self._frame(demo)
        if path == "/api/check":
            return self._json({"ok": True, "checks": self._permission_checks()})
        self._json({"ok": False, "error": "接口不存在"}, 404)

    def _route_post(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/config":
            return self._post_config()
        if path == "/api/key":
            return self._post_key()
        if path == "/api/run":
            return self._post_run()
        if path == "/api/confirm":
            return self._post_confirm()
        if path == "/api/stop":
            return self._post_stop()
        if path == "/api/panic":
            return self._post_panic()
        if path == "/api/models":
            return self._post_models()
        if path == "/api/history/export":
            return self._post_history_export()
        if path == "/api/history/clear":
            return self._post_history_clear()
        if path == "/api/voice/speak":
            return self._post_speak()
        if path == "/api/voice/stop":
            return self._post_voice_stop()
        if path == "/api/voice/stt":
            return self._post_stt()
        if path == "/api/check":
            return self._json({"ok": True, "checks": self._permission_checks()})
        if path == "/api/demo/reset":
            self.app.reset_demo()
            return self._json({"ok": True})
        if path == "/api/ping":
            return self._post_ping()
        if path == "/api/shutdown":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        self._json({"ok": False, "error": "接口不存在"}, 404)

    # -------------------------------------------------------------- static

    def _serve_static(self, rel: str) -> None:
        rel = unquote(rel).lstrip("/")
        if ".." in rel or rel.startswith("/") or "\x00" in rel:
            return self._json({"ok": False, "error": "非法路径"}, 400)
        full = os.path.abspath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.abspath(WEB_DIR) + os.sep) and full != os.path.abspath(WEB_DIR):
            return self._json({"ok": False, "error": "非法路径"}, 400)
        if not os.path.isfile(full):
            return self._json({"ok": False, "error": "文件不存在"}, 404)
        ext = os.path.splitext(full)[1].lower()
        ctype = MIME_TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as fh:
                body = fh.read()
            if rel == "index.html":
                html = body.decode("utf-8")
                html = html.replace("__FUYAO_VERSION__", __version__)
                html = html.replace("__FUYAO_DEMO_DEFAULT__", "true" if self.app.demo_default else "false")
                body = html.encode("utf-8")
        except OSError:
            return self._json({"ok": False, "error": "读取失败"}, 500)
        extra = {}
        if rel == "index.html":
            extra["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; font-src 'self' data:"
            )
        self._send(200, body, ctype, extra)

    # --------------------------------------------------------------- state

    def _state_payload(self) -> Dict[str, Any]:
        cfg = load_config()
        key = platform_key()
        # 只构建真实大脑一次：/api/state 会被前端高频轮询，
        # 之前先建演示大脑再丢弃纯属浪费。离线演示任务走 /api/frame?demo=1。
        real_brain = None
        try:
            real_brain = self.app.brain(False)
        except Exception:
            real_brain = None
        exe = real_brain.executor.info if real_brain else None
        cap_backend = real_brain.capturer.backend_name if real_brain else ""
        displays = []
        if real_brain:
            try:
                displays = [d.to_dict() for d in real_brain.capturer.displays]
            except Exception:
                displays = []
        tts_engine, tts_ok, tts_note = tts_backends()
        stt_ok, stt_msg = stt_ready()
        prov = cfg.get("provider", {})
        return {
            "ok": True,
            "version": __version__,
            "home": fuyao_home(),
            "platform": {
                "os": key,
                "name": platform_name(),
                "distro": linux_distro(),
                "arch": "arm64" if _is_arm() else "x86_64",
                "python": sys.version.split()[0],
                "wayland": bool(os.environ.get("WAYLAND_DISPLAY")) if key == "linux" else False,
                "capture_backend": cap_backend,
                "displays": displays,
                "input": {
                    "name": exe.name if exe else "",
                    "available": bool(exe.available) if exe else False,
                    "note": exe.note if exe else "",
                },
            },
            "config": public_config(cfg),
            "mode": self.app.apply_mode(None, False),
            "key": key_status(cfg),
            "provider": {
                "id": prov.get("id", "demo"),
                "name": prov.get("name", ""),
                "model": prov.get("model", ""),
                "base_url": prov.get("base_url", ""),
                "vision": bool(prov.get("vision", True)),
            },
            "providers": [p.__dict__ for p in available_providers()],
            "modes": MODES,
            "mode_descriptions": MODE_DESCRIPTIONS,
            "safety_rules": (real_brain.safety.rules_summary() if real_brain else []),
            "voice": {
                "tts_engine": tts_engine,
                "tts_ok": tts_ok,
                "tts_note": tts_note,
                "voices": list_voices(),
                "stt_ok": stt_ok,
                "stt_message": stt_msg,
            },
            "running": self.app.hub.running,
            "run_id": self.app.hub.run_id,
            "logs": self.app.hub.logs[-120:],
            "demo_default": self.app.demo_default,
            "confirm_timeout": int(cfg.get("agent", {}).get("confirm_timeout", 60) or 60),
            "hotkey": (self.app.hotkey.status() if self.app.hotkey is not None else {
                "describe": "", "available": None, "running": False, "error": "", "triggers": 0,
            }),
            "ocr": _ocr_state(),
            "history_count": len(read_jsonl(os.path.join(fuyao_home(), "tasks.jsonl"), 500)),
        }

    def _frame(self, demo: bool) -> None:
        brain = self.app.brain(demo)
        try:
            frame = brain.capturer.capture()
        except Exception as exc:
            return self._json({"ok": False, "error": "截图失败：%s" % redact(str(exc), 200)}, 500)
        self._send(200, frame.data, frame.mime + ("; charset=utf-8" if "svg" in frame.mime else ""), {
            "X-Frame-Width": str(frame.width),
            "X-Frame-Height": str(frame.height),
            "X-Frame-Label": frame.label.encode("utf-8").decode("latin-1", "replace"),
            "X-Frame-Dummy": "1" if frame.meta.get("dummy") else "0",
        })

    # --------------------------------------------------------------- config

    def _post_config(self) -> None:
        body = self._json_body()
        patch = body.get("patch")
        if not isinstance(patch, dict):
            patch = {}
        patch = _whitelist_patch(patch)
        cfg = update_config(patch)
        self.app.config_changed()
        self._reset_brains()
        if "hotkey" in patch:
            # 开关或连按窗口改了要立即生效，不能等到下次重启服务
            self.app.start_hotkey()
        self.app.hub.publish({"type": "log", "data": {
            "title": "配置已更新", "detail": _describe_patch(patch), "status": "ok", "ts": now_iso(),
        }})
        self._json({"ok": True, "config": public_config(cfg), "key": key_status(cfg)})

    def _post_key(self) -> None:
        body = self._json_body()
        action = str(body.get("action", "set"))
        provider = str(body.get("provider") or load_config().get("provider", {}).get("id", "demo"))
        provider = re.sub(r"[^a-z0-9_\-]", "", provider.lower()) or "demo"
        store = SecretStore()
        if action == "delete":
            store.delete(provider)
            msg = "已删除密钥"
        else:
            key = str(body.get("key", "")).strip()
            if not key:
                return self._json({"ok": False, "error": "密钥为空"}, 400)
            if len(key) > 500 or any(ch.isspace() for ch in key):
                return self._json({"ok": False, "error": "密钥格式不正确"}, 400)
            where = store.set(provider, key)
            msg = "密钥已保存到%s" % ("系统钥匙串" if where == "keychain" else "本机密钥文件（仅本人可读）")
        self.app.config_changed()
        self._reset_brains()
        cfg = load_config()
        self.app.hub.publish({"type": "log", "data": {
            "title": msg, "detail": "供应商：%s" % provider, "status": "ok", "ts": now_iso(),
        }})
        self._json({"ok": True, "message": msg, "key": key_status(cfg, provider)})

    def _reset_brains(self) -> None:
        with self.app._brain_lock:
            self.app._brains.pop("real", None)
            self.app.dirty = False

    # ------------------------------------------------------------------ run

    def _post_run(self) -> None:
        body = self._json_body()
        task = str(body.get("task", "")).strip()
        if not task:
            return self._json({"ok": False, "error": "请先说点什么"}, 400)
        if len(task) > 2000:
            return self._json({"ok": False, "error": "任务描述过长（最多 2000 字）"}, 400)
        demo = bool(body.get("demo")) or self.app.demo_default
        mode = str(body.get("mode", "")).strip() or None
        # 供应商选了内置演示时，强制使用离线模拟桌面，避免固定演示命令点到真实屏幕
        if load_config().get("provider", {}).get("id") == "demo":
            demo = True

        with self.app._run_lock:
            if self.app.hub.running:
                return self._json({"ok": False, "error": "扶摇正在执行上一个任务，请先等待或按 Esc 停止"}, 409)
            self.app.hub.running = True
            run_id = uuid.uuid4().hex[:12]
            self.app.hub.run_id = run_id
            stop_event = threading.Event()
            self.app.hub.stop_event = stop_event

        cfg = load_config()
        if demo:
            run_mode = "auto"
        else:
            run_mode = mode if mode in MODES else cfg.get("agent", {}).get("mode", "dry_run")
            if mode in MODES and mode != cfg.get("agent", {}).get("mode"):
                cfg.setdefault("agent", {})["mode"] = run_mode
                save_config(cfg)
                self._reset_brains()

        brain = self.app.brain(demo)
        brain.mode = run_mode

        self.app.hub.publish({"type": "run_start", "data": {
            "run_id": run_id, "task": task, "mode": run_mode, "demo": demo,
            "ts": now_iso(),
        }})

        def emit(ev: BrainEvent) -> None:
            self.app.hub.publish({"type": ev.type, "data": ev.data})

        def confirm(payload: Dict[str, Any]) -> bool:
            cid = str(payload.get("id", ""))
            if not cid:
                return False
            entry = self.app.hub.pending.get(cid)
            if not entry:
                return False
            timeout = float(cfg.get("agent", {}).get("confirm_timeout", 60) or 60)
            if not entry["event"].wait(timeout):
                # 超时按拒绝处理
                self.app.hub.pending.pop(cid, None)
                return False
            return bool(entry.get("approved"))

        def worker() -> None:
            result: Dict[str, Any] = {}
            try:
                result = brain.run_task(
                    task, mode=run_mode, on_event=emit,
                    stop_event=stop_event, confirm=confirm,
                )
            except Exception as exc:
                result = {"ok": False, "error": redact(str(exc), 300), "summary": "运行异常"}
                self.app.hub.publish({"type": "log", "data": {
                    "title": "运行异常", "detail": redact(str(exc), 300), "status": "error", "ts": now_iso(),
                }})
            finally:
                self.app.hub.cancel_all_confirms()
                self.app.hub.publish({"type": "run_end", "data": {
                    "run_id": run_id, "ok": bool(result.get("ok")),
                    "summary": result.get("summary", ""),
                    "steps": result.get("steps", 0),
                    "elapsed": result.get("elapsed", 0),
                    "command_count": len(result.get("commands", []) or []),
                }})
                with self.app._run_lock:
                    if self.app.hub.run_id == run_id:
                        self.app.hub.running = False
                        self.app.hub.run_id = None
                        self.app.hub.stop_event = None

        threading.Thread(target=worker, daemon=True, name="fuyao-run").start()
        self._json({"ok": True, "run_id": run_id, "mode": run_mode})

    def _post_confirm(self) -> None:
        body = self._json_body()
        cid = str(body.get("id", ""))
        approved = bool(body.get("approve"))
        if not cid:
            return self._json({"ok": False, "error": "缺少确认编号"}, 400)
        if not self.app.hub.resolve_confirm(cid, approved):
            return self._json({"ok": False, "error": "该确认已失效"}, 404)
        self.app.hub.publish({"type": "confirm_result", "data": {
            "id": cid, "approved": approved,
        }})
        self._json({"ok": True})

    def _post_stop(self) -> None:
        body = self._json_body()
        hard = bool(body.get("hard"))
        ev = self.app.hub.stop_event
        if ev is not None:
            ev.set()
        self.app.hub.cancel_all_confirms()
        if hard:
            self.app.panic("紧急停止")
        else:
            self.app.hub.publish({"type": "log", "data": {
                "title": "已请求停止", "detail": "当前任务将在下一步停止", "status": "warn", "ts": now_iso(),
            }})
        self._json({"ok": True, "hard": hard})

    # ------------------------------------------------------------- 急停/模型

    def _post_panic(self) -> None:
        """全局急停接口：脚本、手机快捷指令、全局热键都打到这里。"""
        result = self.app.panic("接口急停")
        self._json({"ok": True, "message": "已紧急停止并切回演练模式", "voice": result.get("voice")})

    def _post_models(self) -> None:
        """列出当前供应商可用模型（GET /models），供前端下拉选择。"""
        cfg = load_config()
        if cfg.get("provider", {}).get("id") == "demo":
            return self._json({"ok": True, "models": ["demo"], "message": "内置演示模式"})
        try:
            provider = build_provider(cfg)
            models = provider.list_models()
        except Exception as exc:
            return self._json({"ok": False, "error": "获取模型列表失败：%s" % redact(str(exc), 300),
                               "models": []})
        self._json({"ok": True, "models": models,
                    "message": "共 %d 个模型" % len(models) if models else "接口未返回模型列表"})

    # ---------------------------------------------------------------- 历史

    def _get_history(self, parsed: Any) -> None:
        from . import history

        qs = parse_qs(parsed.query)
        try:
            limit = max(1, min(200, int((qs.get("limit") or ["60"])[0])))
        except ValueError:
            limit = 60
        keyword = (qs.get("q") or [""])[0][:80]
        self._json({"ok": True, "tasks": history.list_runs(limit=limit, keyword=keyword),
                    "stats": history.stats()})

    def _get_history_detail(self, run_id: str) -> None:
        from . import history

        row = history.get_run(run_id[:80])
        if not row:
            return self._json({"ok": False, "error": "未找到该任务记录"}, 404)
        self._json({"ok": True, "task": row})

    def _post_history_export(self) -> None:
        from . import history

        body = self._json_body()
        # 固定导出到 ~/.fuyao/exports，避免通过接口写任意路径
        folder = ensure_dir(os.path.join(fuyao_home(), "exports"))
        # 同一秒内多次导出也不能互相覆盖：时间戳 + 短随机后缀
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = ""
        dest = ""
        for _ in range(8):
            name = "fuyao-history-%s-%s.json" % (stamp, uuid.uuid4().hex[:6])
            dest = os.path.join(folder, name)
            if not os.path.exists(dest):
                break
        history.export_runs(dest)
        self._json({"ok": True, "path": dest, "name": name,
                    "message": "已导出到 %s" % dest})

    def _post_history_clear(self) -> None:
        from . import history

        removed = history.clear_runs()
        self._json({"ok": True, "removed": removed,
                    "message": "已清空 %d 条任务历史" % removed})

    # ---------------------------------------------------------------- 截图

    def _list_screenshots(self) -> None:
        folder = os.path.join(fuyao_home(), "cache", "shots")
        rows = []
        try:
            names = [n for n in os.listdir(folder) if not n.startswith(".")
                     and os.path.splitext(n)[1].lower() in (".jpg", ".jpeg", ".png", ".webp", ".svg")]
        except OSError:
            names = []
        for name in names:
            full = os.path.join(folder, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rows.append({"name": name, "size": st.st_size, "mtime": st.st_mtime})
        rows.sort(key=lambda r: r["mtime"], reverse=True)
        self._json({"ok": True, "shots": rows[:200],
                    "enabled": bool(load_config().get("privacy", {}).get("store_screenshots", False))})

    def _serve_screenshot(self, name: str) -> None:
        if "/" in name or "\\" in name or ".." in name or "\x00" in name or not name:
            return self._json({"ok": False, "error": "非法文件名"}, 400)
        folder = os.path.abspath(os.path.join(fuyao_home(), "cache", "shots"))
        full = os.path.abspath(os.path.join(folder, name))
        if not full.startswith(folder + os.sep):
            return self._json({"ok": False, "error": "非法路径"}, 400)
        if not os.path.isfile(full):
            return self._json({"ok": False, "error": "截图不存在"}, 404)
        ext = os.path.splitext(full)[1].lower()
        ctype = MIME_TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as fh:
                body = fh.read()
        except OSError:
            return self._json({"ok": False, "error": "读取失败"}, 500)
        self._send(200, body, ctype)

    # ---------------------------------------------------------------- voice

    def _post_speak(self) -> None:
        body = self._json_body()
        text = str(body.get("text", "")).strip()
        ok, msg = speak(text, str(body.get("voice", "") or None))
        self._json({"ok": ok, "message": msg})

    def _post_voice_stop(self) -> None:
        result = stop_speaking()
        self._json({"ok": True, "message": "已停止朗读" if result.get("stopped") else "当前没有正在朗读的语音",
                    "voice": result})

    def _post_stt(self) -> None:
        try:
            audio = self._read_body(MAX_BODY)
        except ValueError as exc:
            return self._json({"ok": False, "error": str(exc)}, 413)
        ctype = self.headers.get("Content-Type", "audio/webm")
        ext = "webm"
        if "wav" in ctype:
            ext = "wav"
        elif "ogg" in ctype:
            ext = "ogg"
        elif "mp4" in ctype or "m4a" in ctype:
            ext = "m4a"
        elif "mpeg" in ctype or "mp3" in ctype:
            ext = "mp3"
        result = transcribe(audio, filename="speech.%s" % ext, content_type=ctype)
        # 用 HTTP 状态码表达失败类型，脚本调用方一眼能分清“没配置”与“上游挂了”。
        # 响应体仍保留 kind 字段，方便前端给出更细的提示。
        kind = result.get("kind")
        if result.get("ok"):
            status = 200
        elif kind in ("config", "input"):
            status = 400
        else:
            status = 502
        self._json(result, status)

    def _post_ping(self) -> None:
        cfg = load_config()
        if cfg.get("provider", {}).get("id") == "demo":
            return self._json({"ok": True, "message": "内置演示模式无需联网，已就绪"})
        provider = build_provider(cfg)
        from .providers import ChatMessage

        start = time.time()
        try:
            reply = provider.chat(
                [ChatMessage("user", "请只回复两个字：在的")],
                temperature=0, max_tokens=20, stream=False,
            )
            elapsed = int((time.time() - start) * 1000)
            return self._json({"ok": True, "message": "连接成功（%d 毫秒）：%s" % (
                elapsed, redact(str(reply).strip().replace("\n", " "), 80))})
        except Exception as exc:
            return self._json({"ok": False, "error": "连接失败：%s" % redact(str(exc), 300)})

    # ------------------------------------------------------------------ sse

    def _sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        q = self.app.hub.subscribe()
        try:
            hello = {"type": "hello", "data": {"version": __version__, "running": self.app.hub.running}}
            self.wfile.write(("data: " + json.dumps(hello, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    raw = q.get(timeout=SSE_HEARTBEAT)
                    self.wfile.write(raw.encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.app.hub.unsubscribe(q)

    # ------------------------------------------------------------- 权限自检

    def _permission_checks(self) -> List[Dict[str, Any]]:
        checks: List[Dict[str, Any]] = []
        key = platform_key()
        real = self.app.brain(False)
        # 1. 屏幕捕捉
        cap_ok = False
        cap_detail = ""
        try:
            frame = real.capturer.capture()
            cap_ok = not frame.meta.get("dummy")
            cap_detail = ("已获取 %dx%d 截图（%s）" % (frame.width, frame.height, frame.label)) if cap_ok \
                else ("无法截图：%s" % frame.label)
        except Exception as exc:
            cap_detail = "截图出错：%s" % redact(str(exc), 120)
        checks.append({
            "id": "capture", "name": "屏幕录制 / 截图", "ok": cap_ok, "detail": cap_detail,
            "howto": _capture_howto(key),
        })
        # 2. 输入控制
        inp = real.executor.info
        checks.append({
            "id": "input", "name": "辅助功能 / 输入控制", "ok": bool(inp.available),
            "detail": ("%s 可用" % inp.name) if inp.available else (inp.note or "输入后端不可用"),
            "howto": _input_howto(key),
        })
        # 3. macOS 辅助功能权限直接探测
        if key == "macos":
            trusted = _mac_ax_trusted()
            checks.append({
                "id": "ax", "name": "macOS 辅助功能权限", "ok": trusted,
                "detail": "已授权" if trusted else "未授权：点击事件可能被系统拦截",
                "howto": "系统设置 → 隐私与安全性 → 辅助功能，勾选“终端”（或你启动扶摇的程序）",
            })
            # 4. 模型密钥
        cfg = load_config()
        prov_id = cfg.get("provider", {}).get("id", "demo")
        has_key = bool(resolve_api_key(cfg))
        checks.append({
            "id": "model", "name": "模型供应商与密钥",
            "ok": (prov_id == "demo") or has_key,
            "detail": ("当前：%s / %s，密钥已配置" % (prov_id, cfg.get("provider", {}).get("model", "")))
            if has_key else ("当前为内置演示（无需密钥）" if prov_id == "demo" else "未配置密钥：请到「设置 → 模型」填写"),
            "howto": "设置 → 模型 → 选择国产供应商（DeepSeek / 通义千问 / 豆包等）→ 粘贴 API Key",
        })
        # 5. 语音
        stt_ok, stt_msg = stt_ready()
        tts_engine, tts_ok, tts_note = tts_backends()
        checks.append({
            "id": "stt", "name": "语音识别（可选）", "ok": stt_ok, "detail": stt_msg,
            "howto": "设置 → 语音 → 识别地址，填写本机 FunASR / whisper 服务或国产云端 ASR 的 OpenAI 兼容地址",
        })
        checks.append({
            "id": "tts", "name": "语音播报（可选）", "ok": tts_ok,
            "detail": tts_note + ("（%s）" % tts_engine if tts_ok else ""),
            "howto": "macOS 自带 say、Windows 自带 SAPI；Linux 安装 speech-dispatcher（spd-say）",
        })
        return checks


def _ocr_state() -> Dict[str, Any]:
    try:
        from . import ocr

        ok, msg = ocr.ocr_available()
        return {"available": ok, "message": msg}
    except Exception:
        return {"available": False, "message": "OCR 不可用"}


def _capture_howto(key: str) -> str:
    if key == "macos":
        return "系统设置 → 隐私与安全性 → 屏幕录制，勾选“终端”；授权后需重启终端"
    if key == "windows":
        return "Windows 10/11 无需单独授权；若截图全黑，请确认没有运行在全屏独占游戏或受保护视频中"
    return ("X11：安装 scrot 或 imagemagick；Wayland：安装 grim；"
            "国产系统可用系统自带截图命令并通过 FUYAO_CAPTURE_CMD 指定")


def _input_howto(key: str) -> str:
    if key == "macos":
        return "系统设置 → 隐私与安全性 → 辅助功能，勾选“终端”；控制其他应用还需“输入监控”"
    if key == "windows":
        return "若目标程序以管理员身份运行，请同样以管理员身份启动扶摇（右键 → 以管理员身份运行）"
    return ("X11：安装 xclip/xsel（中文输入用）；Wayland：安装 ydotool 并运行 ydotoold 服务；"
            "国产系统（UOS/麒麟）建议使用 X11 会话或启用 ydotool")


def _mac_ax_trusted() -> bool:
    try:
        import ctypes

        appserv = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        appserv.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(appserv.AXIsProcessTrusted())
    except Exception:
        return False


def _is_arm() -> bool:
    import platform

    return platform.machine().lower() in ("arm64", "aarch64")


def _whitelist_patch(patch: Dict[str, Any]) -> Dict[str, Any]:
    """只允许已知字段，数组型字段做长度限制，防止脏数据写入配置。"""
    allowed = PATCH_FIELDS
    clean: Dict[str, Any] = {}
    for section, values in patch.items():
        if section not in allowed or not isinstance(values, dict):
            continue
        target: Dict[str, Any] = {}
        for key, value in values.items():
            if key not in allowed[section]:
                continue
            if key in ("extra_risky_words", "blocked_apps"):
                if not isinstance(value, list):
                    continue
                value = [str(v).strip()[:40] for v in value if str(v).strip()][:30]
            elif key == "headers":
                if not isinstance(value, dict):
                    continue
                value = {str(k)[:60]: str(v)[:200] for k, v in list(value.items())[:12]}
            elif key == "base_url":
                value = str(value).strip()[:300]
                if value and not re.match(r"^https?://", value, re.I):
                    continue
            elif key == "proxy":
                value = str(value).strip()[:300]
                if value and not re.match(r"^(http|socks5h?)://", value, re.I):
                    continue
            elif key in ("id", "model", "name", "key_env", "stt_url", "stt_model", "stt_key_env",
                         "stt_language", "tts", "tts_voice", "format", "font_size", "theme",
                         "language", "region", "combo"):
                value = str(value).strip()[:200]
            elif key in ("extra_risky_words",):
                value = value
            target[key] = value
        clean[section] = target
    return clean


def _describe_patch(patch: Dict[str, Any]) -> str:
    bits: List[str] = []
    if "provider" in patch:
        prov = patch["provider"]
        if prov.get("id"):
            bits.append("供应商：%s" % prov.get("id"))
        if prov.get("model"):
            bits.append("模型：%s" % prov.get("model"))
    if "agent" in patch and patch["agent"].get("mode"):
        bits.append("模式：%s" % patch["agent"]["mode"])
    for section in ("capture", "voice", "safety", "ui", "privacy", "server"):
        if section in patch and patch[section]:
            bits.append(section)
    return "，".join(bits) or "已保存"


def make_server(host: str = "127.0.0.1", port: int = 8765,
                demo_default: bool = False) -> Tuple[ThreadingHTTPServer, AppState]:
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    app = AppState(demo_default=demo_default)
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.app = app  # type: ignore[attr-defined]
    return httpd, app


def pick_port(host: str, port: int) -> int:
    """端口被占用时向后寻找可用端口。"""
    for candidate in range(port, port + 20):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, candidate))
            return candidate
        except OSError:
            continue
        finally:
            sock.close()
    raise RuntimeError("端口 %d 起连续 20 个端口都被占用" % port)


def serve(host: Optional[str] = None, port: Optional[int] = None,
          open_browser: bool = True, demo_default: bool = False) -> int:
    cfg = load_config()
    server_cfg = cfg.get("server", {})
    host = host or os.environ.get("FUYAO_HOST") or server_cfg.get("host") or "127.0.0.1"
    if host in ("0.0.0.0", "::"):
        print("⚠️  正在监听所有网卡，请确保已设置 FUYAO_TOKEN 且只在可信网络使用。")
    try:
        port = int(port or os.environ.get("FUYAO_PORT") or server_cfg.get("port") or 8765)
    except ValueError:
        port = 8765
    try:
        port = pick_port(host, port)
    except RuntimeError as exc:
        print("❌ %s" % exc)
        return 1
    httpd, app = make_server(host, port, demo_default=demo_default)
    app.start_hotkey()
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = "http://%s:%d/" % (shown_host, port)
    token = os.environ.get("FUYAO_TOKEN", "").strip()
    open_url = url
    print("=" * 60)
    print("  扶摇 FuYao · 国产桌面语音智能体  v%s" % __version__)
    print("=" * 60)
    print("  控制台地址：%s" % url)
    if token:
        # 浏览器首次访问自动换取 HttpOnly Cookie 并重定向去掉地址栏令牌
        open_url = "%s?token=%s" % (url, quote(token, safe=""))
        print("  已启用访问令牌（FUYAO_TOKEN）。浏览器请直接打开：%s" % open_url)
        print("  脚本/CLI 请带请求头 X-Fuyao-Token: <令牌>。")
    if demo_default:
        print("  当前是离线演示模式：不触碰真实屏幕，可放心体验。")
    print("  按 Ctrl+C 退出服务。")
    print("=" * 60)
    if open_browser and os.environ.get("FUYAO_NO_BROWSER", "") not in ("1", "true"):
        threading.Timer(0.6, lambda: webbrowser.open(open_url)).start()
    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\n正在关闭扶摇服务…")
    finally:
        app.hub.cancel_all_confirms()
        try:
            httpd.server_close()
        except Exception:
            pass
    return 0
