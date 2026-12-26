# -*- coding: utf-8 -*-
"""品牌/前端契约、SOCKS5 代理、STT 状态码与语音缓存等新增能力的回归测试。"""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("FUYAO_NO_KEYCHAIN", "1")
os.environ.setdefault("FUYAO_HOME", tempfile.mkdtemp(prefix="fuyao-test-"))

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fuyao", "web")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# 最小可用的 SOCKS5 测试服务器（只监听 127.0.0.1）
# ---------------------------------------------------------------------------


def _recv_exact(conn, count):
    buf = b""
    while len(buf) < count:
        chunk = conn.recv(count - len(buf))
        if not chunk:
            raise OSError("closed")
        buf += chunk
    return buf


def _pump(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class _FakeSocks5:
    """支持无认证与用户名密码认证的 SOCKS5 服务器，用来验证握手与转发。"""

    def __init__(self, user=None, password=None):
        self.user = user
        self.password = password
        self.seen = {"methods": [], "targets": [], "auth": 0}
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        upstream = None
        try:
            conn.settimeout(5)
            ver, count = _recv_exact(conn, 2)
            methods = _recv_exact(conn, count)
            self.seen["methods"].append(list(methods))
            if self.user is not None:
                if 2 not in methods:
                    conn.sendall(b"\x05\xff")
                    return
                conn.sendall(b"\x05\x02")
                _ver, ulen = _recv_exact(conn, 2)
                user = _recv_exact(conn, ulen).decode("utf-8")
                plen = _recv_exact(conn, 1)[0]
                password = _recv_exact(conn, plen).decode("utf-8")
                ok = user == self.user and password == self.password
                self.seen["auth"] += 1
                conn.sendall(b"\x01\x00" if ok else b"\x01\x01")
                if not ok:
                    return
            else:
                if 0 not in methods:
                    conn.sendall(b"\x05\xff")
                    return
                conn.sendall(b"\x05\x00")
            _ver, cmd, _rsv, atyp = _recv_exact(conn, 4)
            if atyp == 1:
                host = socket.inet_ntoa(_recv_exact(conn, 4))
            elif atyp == 3:
                length = _recv_exact(conn, 1)[0]
                host = _recv_exact(conn, length).decode("utf-8")
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, _recv_exact(conn, 16))
            else:
                conn.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            port = struct.unpack("!H", _recv_exact(conn, 2))[0]
            self.seen["targets"].append((host, port))
            try:
                upstream = socket.create_connection((host, port), timeout=5)
            except OSError:
                conn.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            conn.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            t1 = threading.Thread(target=_pump, args=(conn, upstream), daemon=True)
            t1.start()
            _pump(upstream, conn)
            t1.join(timeout=3)
        except Exception:
            pass
        finally:
            for sock in (conn, upstream):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def close(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass


class _StubHTTP:
    """本地 HTTP 桩：记录请求头并返回固定 JSON。"""

    def __init__(self, payload=None, status=200):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append({
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                })
                data = json.dumps(payload if payload is not None else {"text": "你好"}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = _reply
            do_POST = _reply

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def close(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 代理模块
# ---------------------------------------------------------------------------


class TestProxyModule(unittest.TestCase):
    def test_parse_proxy_schemes_and_credentials(self):
        from fuyao.proxy import ProxyConfigError, parse_proxy

        self.assertIsNone(parse_proxy(""))
        self.assertIsNone(parse_proxy("   "))
        http = parse_proxy("http://127.0.0.1:7890")
        self.assertEqual((http["scheme"], http["host"], http["port"]), ("http", "127.0.0.1", 7890))
        self.assertEqual(http["username"], "")
        socks = parse_proxy("socks5://u%40x:p%3Ass@10.0.0.2:1080")
        self.assertEqual((socks["scheme"], socks["host"], socks["port"]), ("socks5", "10.0.0.2", 1080))
        self.assertEqual((socks["username"], socks["password"]), ("u@x", "p:ss"))
        self.assertEqual(parse_proxy("socks5h://proxy.local")["port"], 1080)
        self.assertEqual(parse_proxy("http://proxy.local")["port"], 8080)
        self.assertEqual(parse_proxy("127.0.0.1:7890")["scheme"], "http")
        for bad in ("ftp://x:1", "https://x:443", "socks4://x:1", "socks5://", "http://x:notaport"):
            with self.assertRaises(ProxyConfigError, msg=bad):
                parse_proxy(bad)

    def test_socks5_roundtrip_without_auth(self):
        proxy = _FakeSocks5()
        server = _StubHTTP({"text": "语音转文字"})
        try:
            from fuyao.proxy import socks5_connect

            sock = socks5_connect({"host": "127.0.0.1", "port": proxy.port}, "127.0.0.1", server.port, 5)
            try:
                sock.sendall(b"GET /v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                chunks = []
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
            finally:
                sock.close()
            reply = b"".join(chunks)
            self.assertIn(b"200", reply.split(b"\r\n", 1)[0])
            body = json.loads(reply.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
            self.assertEqual(body["text"], "语音转文字")
            self.assertEqual(proxy.seen["targets"], [("127.0.0.1", server.port)])
        finally:
            proxy.close()
            server.close()

    def test_socks5_username_password_auth(self):
        proxy = _FakeSocks5(user="fuy", password="yao2026")
        server = _StubHTTP({"ok": True})
        try:
            from fuyao.proxy import ProxyError, socks5_connect

            spec = {"host": "127.0.0.1", "port": proxy.port, "username": "fuy", "password": "yao2026"}
            sock = socks5_connect(spec, "127.0.0.1", server.port, 5)
            sock.close()
            self.assertEqual(proxy.seen["auth"], 1)
            bad = {"host": "127.0.0.1", "port": proxy.port, "username": "fuy", "password": "wrong"}
            with self.assertRaises(ProxyError):
                socks5_connect(bad, "127.0.0.1", server.port, 5)
        finally:
            proxy.close()
            server.close()

    def test_socks5_dead_host_reports_proxy_error(self):
        from fuyao.proxy import ProxyError, socks5_connect

        # 先占一个端口再释放，保证没人监听
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        dead = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(ProxyError):
            socks5_connect({"host": "127.0.0.1", "port": dead}, "127.0.0.1", 80, 1)

    def test_provider_post_json_goes_through_socks5(self):
        proxy = _FakeSocks5()
        server = _StubHTTP({"choices": [{"message": {"content": "经 SOCKS5 到达"}}]})
        try:
            from fuyao.providers import _post_json

            cfg = {"proxy": "socks5://127.0.0.1:%d" % proxy.port, "timeout": 5}
            out = _post_json(server.base + "/v1/chat/completions", {"model": "x"},
                             {"Content-Type": "application/json"}, 5, cfg=cfg, retries=0)
            self.assertEqual(out["choices"][0]["message"]["content"], "经 SOCKS5 到达")
            self.assertEqual(proxy.seen["targets"], [("127.0.0.1", server.port)])
            self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")
        finally:
            proxy.close()
            server.close()

    def test_provider_invalid_proxy_fails_fast_with_clear_message(self):
        from fuyao.providers import ProviderError, _post_json

        with self.assertRaises(ProviderError) as ctx:
            _post_json("http://127.0.0.1:1/v1/chat/completions", {}, {}, 2,
                       cfg={"proxy": "https://127.0.0.1:3128", "timeout": 2}, retries=0)
        self.assertIn("代理地址配置有误", str(ctx.exception))

    def test_build_opener_variants(self):
        from fuyao.proxy import build_opener

        for spec in ("", "http://127.0.0.1:7890", "socks5://127.0.0.1:1080", "socks5h://127.0.0.1:1080"):
            opener = build_opener(spec)
            self.assertTrue(hasattr(opener, "open"), spec)


# ---------------------------------------------------------------------------
# STT：代理、错误分类、HTTP 状态码
# ---------------------------------------------------------------------------


class TestSTTServerMapping(unittest.TestCase):
    def test_transcribe_success_and_upstream_failure(self):
        from fuyao.voice import transcribe

        server = _StubHTTP({"text": "打开设置"})
        home = tempfile.mkdtemp(prefix="fuyao-stt-")
        try:
            with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
                from fuyao.config import update_config

                update_config({"voice": {"stt_url": server.base + "/v1/audio/transcriptions"}})
                ok = transcribe(b"RIFFfake", proxy="")
                self.assertTrue(ok["ok"], ok)
                self.assertEqual(ok["text"], "打开设置")
                self.assertEqual(server.requests[0]["path"], "/v1/audio/transcriptions")

                update_config({"voice": {"stt_url": "http://127.0.0.1:1/v1/audio/transcriptions"}})
                bad = transcribe(b"RIFFfake", proxy="")
                self.assertFalse(bad["ok"])
                self.assertEqual(bad["kind"], "upstream")
                self.assertIn("语音识别", bad["error"])

                # 代理地址非法 → kind=config（接口层映射 400），不是 502
                update_config({"voice": {"stt_url": server.base + "/v1/audio/transcriptions"}})
                wrong = transcribe(b"RIFFfake", proxy="https://127.0.0.1:3128")
                self.assertFalse(wrong["ok"])
                self.assertEqual(wrong["kind"], "config")
        finally:
            server.close()

    def test_transcribe_uses_socks5_proxy(self):
        from fuyao.voice import transcribe

        proxy = _FakeSocks5()
        server = _StubHTTP({"text": "走了代理"})
        home = tempfile.mkdtemp(prefix="fuyao-stt-")
        try:
            with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
                from fuyao.config import update_config

                update_config({"voice": {"stt_url": server.base + "/v1/audio/transcriptions"}})
                result = transcribe(b"RIFFfake", proxy="socks5://127.0.0.1:%d" % proxy.port)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["text"], "走了代理")
                self.assertEqual(proxy.seen["targets"], [("127.0.0.1", server.port)])
        finally:
            proxy.close()
            server.close()

    def test_transcribe_rejects_empty_and_oversized_audio(self):
        from fuyao.voice import transcribe

        home = tempfile.mkdtemp(prefix="fuyao-stt-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            from fuyao.config import update_config

            update_config({"voice": {"stt_url": "http://127.0.0.1:9/v1/audio/transcriptions"}})
            empty = transcribe(b"", proxy="")
            self.assertFalse(empty["ok"])
            self.assertEqual(empty["kind"], "input")
            huge = transcribe(b"x" * (16 * 1024 * 1024 + 1), proxy="")
            self.assertFalse(huge["ok"])
            self.assertEqual(huge["kind"], "input")

    def test_server_stt_status_codes(self):
        from fuyao.server import make_server, pick_port

        home = tempfile.mkdtemp(prefix="fuyao-stt-srv-")
        server = _StubHTTP({"text": "服务端转写"})
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home, "FUYAO_TOKEN": ""}):
            port = pick_port("127.0.0.1", 8980)
            httpd, _app = make_server("127.0.0.1", port, demo_default=True)
            thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
            thread.start()

            def post(path, body=b"", ctype="audio/webm"):
                req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=body,
                                             headers={"Content-Type": ctype}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    try:
                        return exc.code, json.loads(exc.read().decode("utf-8"))
                    finally:
                        exc.close()

            import urllib.error

            try:
                # 1) 未配置 → 400，并明确说明
                status, data = post("/api/voice/stt", b"fake-audio")
                self.assertEqual(status, 400, data)
                self.assertFalse(data["ok"])
                self.assertEqual(data["kind"], "config")
                self.assertIn("未配置", data["error"])
                # 2) 配置好上游：空音频 → 400 input
                status, cfg_resp = post("/api/config", json.dumps({"patch": {"voice": {
                    "stt_url": server.base + "/v1/audio/transcriptions"}}}).encode("utf-8"),
                    "application/json")
                self.assertTrue(cfg_resp["ok"], cfg_resp)
                status, data = post("/api/voice/stt", b"")
                self.assertEqual(status, 400, data)
                self.assertEqual(data.get("kind"), "input")
                # 3) 正常音频 → 200 且转写文本回来
                status, data = post("/api/voice/stt", b"fake-audio")
                self.assertEqual(status, 200, data)
                self.assertEqual(data["text"], "服务端转写")
                # 4) 上游挂了 → 502
                status, _ = post("/api/config", json.dumps({"patch": {"voice": {
                    "stt_url": "http://127.0.0.1:1/v1/audio/transcriptions"}}}).encode("utf-8"),
                    "application/json")
                status, data = post("/api/voice/stt", b"fake-audio")
                self.assertEqual(status, 502, data)
                self.assertEqual(data["kind"], "upstream")
            finally:
                try:
                    httpd.shutdown()
                    httpd.server_close()
                except Exception:
                    pass
                server.close()


# ---------------------------------------------------------------------------
# 不支持的 HTTP 方法：405 JSON + Allow，而不是 BaseHTTPRequestHandler 默认的 501 HTML
# ---------------------------------------------------------------------------


class TestHttpMethodHandling(unittest.TestCase):
    def test_unknown_methods_return_405_json_with_allow(self):
        import http.client

        from fuyao.server import make_server, pick_port

        home = tempfile.mkdtemp(prefix="fuyao-method-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home, "FUYAO_TOKEN": ""}):
            port = pick_port("127.0.0.1", 8990)
            httpd, _app = make_server("127.0.0.1", port, demo_default=True)
            thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
            thread.start()
            try:
                for method in ("DELETE", "PUT", "PATCH", "OPTIONS"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                    try:
                        conn.request(method, "/api/state")
                        resp = conn.getresponse()
                        raw = resp.read()
                        self.assertEqual(resp.status, 405, "%s -> %d" % (method, resp.status))
                        self.assertEqual(resp.getheader("Allow"), "GET, HEAD, POST")
                        self.assertIn("application/json", resp.getheader("Content-Type", ""))
                        data = json.loads(raw.decode("utf-8"))
                        self.assertFalse(data["ok"])
                        self.assertIn("不支持的请求方法", data["error"])
                    finally:
                        conn.close()
                # GET/POST 仍然正常，且未知 API 是 JSON 404（不是 501 HTML）
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                try:
                    conn.request("GET", "/api/state")
                    resp = conn.getresponse()
                    resp.read()
                    self.assertEqual(resp.status, 200)
                    conn.request("GET", "/api/nope")
                    resp = conn.getresponse()
                    resp.read()
                    self.assertEqual(resp.status, 404)
                    self.assertIn("application/json", resp.getheader("Content-Type", ""))
                finally:
                    conn.close()
            finally:
                try:
                    httpd.shutdown()
                    httpd.server_close()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# 语音音色缓存
# ---------------------------------------------------------------------------


class TestVoiceCache(unittest.TestCase):
    def test_list_voices_is_cached_and_force_refreshes(self):
        from fuyao import voice

        calls = {"n": 0}

        def fake_run_cmd(args, timeout=8):
            calls["n"] += 1

            class P:
                stdout = "Tingting    zh_CN    # 婷婷\nMeijia      zh_TW    # 美佳\nAlex en_US # x\n".encode("utf-8")

            return P()

        old_cache = voice._VOICES_CACHE
        try:
            voice._VOICES_CACHE = None
            with mock.patch.object(voice, "platform_key", return_value="macos"), \
                    mock.patch.object(voice.shutil, "which", return_value="/usr/bin/say"), \
                    mock.patch.object(voice, "run_cmd", side_effect=fake_run_cmd):
                first = voice.list_voices()
                second = voice.list_voices()
                self.assertEqual(calls["n"], 1)
                self.assertEqual([v["name"] for v in first], ["Tingting", "Meijia"])
                self.assertEqual(first, second)
                first[0]["name"] = "被调用方改坏"
                self.assertEqual(voice.list_voices()[0]["name"], "Tingting")
                voice.list_voices(force=True)
                self.assertEqual(calls["n"], 2)
        finally:
            voice._VOICES_CACHE = old_cache


# ---------------------------------------------------------------------------
# 配置校验：ui / task_history / tts_voice / stt_key_env / proxy
# ---------------------------------------------------------------------------


class TestConfigValidationExtras(unittest.TestCase):
    def test_new_ui_and_voice_fields_roundtrip_and_sanitize(self):
        from fuyao.config import load_config, update_config

        home = tempfile.mkdtemp(prefix="fuyao-cfg-ui-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            cfg = update_config({
                "ui": {"theme": "dark", "font_size": "large"},
                "agent": {"task_history": False},
                "voice": {"tts_voice": " Tingting ", "stt_key_env": "DASHSCOPE_API_KEY",
                          "stt_url": "http://127.0.0.1:8000/v1/audio/transcriptions",
                          "stt_model": "SenseVoiceSmall", "stt_language": "zh"},
            }, load_config())
            self.assertEqual(cfg["ui"]["theme"], "dark")
            self.assertEqual(cfg["ui"]["font_size"], "large")
            self.assertFalse(cfg["agent"]["task_history"])
            self.assertEqual(cfg["voice"]["tts_voice"], "Tingting")
            self.assertEqual(cfg["voice"]["stt_key_env"], "DASHSCOPE_API_KEY")

            cfg = update_config({
                "ui": {"theme": "hacker", "font_size": "huge"},
                "voice": {"tts_voice": "x" * 300, "stt_key_env": "1BAD NAME", "stt_url": "javascript:alert(1)",
                          "stt_language": "xx", "stt_model": ""},
                "provider": {"proxy": "https://127.0.0.1:3128"},
            }, load_config())
            self.assertEqual(cfg["ui"]["theme"], "auto")
            self.assertEqual(cfg["ui"]["font_size"], "normal")
            self.assertLessEqual(len(cfg["voice"]["tts_voice"]), 80)
            self.assertEqual(cfg["voice"]["stt_key_env"], "")
            self.assertEqual(cfg["voice"]["stt_url"], "")
            self.assertEqual(cfg["voice"]["stt_language"], "zh")
            self.assertEqual(cfg["voice"]["stt_model"], "SenseVoiceSmall")
            self.assertEqual(cfg["provider"]["proxy"], "")

    def test_server_whitelist_keeps_socks5_but_rejects_https_proxy(self):
        from fuyao.config import update_config, load_config

        home = tempfile.mkdtemp(prefix="fuyao-cfg-proxy-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            cfg = update_config({"provider": {"proxy": "socks5h://127.0.0.1:1080"}}, load_config())
            self.assertEqual(cfg["provider"]["proxy"], "socks5h://127.0.0.1:1080")
            from fuyao.server import _whitelist_patch

            cleaned = _whitelist_patch({
                "provider": {"proxy": "socks5://127.0.0.1:1080"},
                "ui": {"theme": "light", "font_size": "xlarge", "onboarding_done": True},
                "voice": {"tts_voice": "Tingting", "stt_key_env": "STT_KEY"},
                "agent": {"task_history": False},
            })
            self.assertEqual(cleaned["provider"]["proxy"], "socks5://127.0.0.1:1080")
            self.assertEqual(cleaned["ui"], {"theme": "light", "font_size": "xlarge", "onboarding_done": True})
            self.assertEqual(cleaned["voice"], {"tts_voice": "Tingting", "stt_key_env": "STT_KEY"})
            self.assertEqual(cleaned["agent"], {"task_history": False})
            self.assertEqual(_whitelist_patch({"provider": {"proxy": "https://127.0.0.1:1"}}), {"provider": {}})


# ---------------------------------------------------------------------------
# 前端契约与品牌引流（静态检查，零依赖）
# ---------------------------------------------------------------------------


class TestFrontendContractAndBranding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(WEB_DIR, "index.html"), encoding="utf-8") as fh:
            cls.html = fh.read()
        with open(os.path.join(WEB_DIR, "app.js"), encoding="utf-8") as fh:
            cls.js = fh.read()
        with open(os.path.join(WEB_DIR, "style.css"), encoding="utf-8") as fh:
            cls.css = fh.read()

    def test_every_js_referenced_id_exists_in_html(self):
        import re

        ids = set(re.findall(r'\$\("#([A-Za-z0-9_-]+)"\)', self.js)) - {"btnHistClose"}  # 由 JS 动态创建
        missing = sorted(i for i in ids if ('id="%s"' % i) not in self.html)
        self.assertEqual(missing, [], "app.js 引用了页面里不存在的元素：%s" % missing)

    def test_every_html_id_is_unique(self):
        import re

        found = re.findall(r'\bid="([^"]+)"', self.html)
        dupes = sorted({i for i in found if found.count(i) > 1})
        self.assertEqual(dupes, [], "index.html 存在重复 id：%s" % dupes)

    def test_new_controls_exist_in_html_and_js(self):
        for elem_id in ("uiTheme", "uiFontSize", "ttsVoice", "voiceList", "voiceListNote",
                        "sttKeyEnv", "taskHistory", "appearanceNote", "providerProxy"):
            self.assertIn('id="%s"' % elem_id, self.html, elem_id)
        for elem_id in ("uiTheme", "uiFontSize", "ttsVoice", "voiceList", "sttKeyEnv",
                        "taskHistory", "providerProxy"):
            self.assertIn('"#%s"' % elem_id, self.js, elem_id)
        for token in ("applyUi", "FONT_ZOOM", "saveAppearance", "data-font"):
            self.assertIn(token, self.js, token)
        for option in ('value="light"', 'value="dark"', 'value="xlarge"', 'value="large"'):
            self.assertIn(option, self.html, option)

    def test_appearance_and_voice_fields_are_saved(self):
        self.assertIn("stt_key_env: $(\"#sttKeyEnv\").value.trim()", self.js)
        self.assertIn("tts_voice: $(\"#ttsVoice\").value.trim()", self.js)
        self.assertIn("task_history: $(\"#taskHistory\").checked", self.js)
        self.assertIn("ui: { theme: theme, font_size: font }", self.js)
        self.assertIn('data.config.ui.theme, data.config.ui.font_size', self.js)

    def test_html_has_no_external_resource_loads(self):
        import re

        # 只允许超链接跳转（<a href="https://...">）；脚本/样式/图片/字体不得引用外部域名
        self.assertIsNone(re.search(r'<script[^>]+src="https?://', self.html))
        self.assertIsNone(re.search(r'<link[^>]+href="https?://', self.html))
        self.assertIsNone(re.search(r'<img[^>]+src="https?://', self.html))
        self.assertIsNone(re.search(r'@import\s+url\(["\']?https?://', self.css))
        self.assertNotIn("url(http", self.css)

    def test_branding_links_and_wechat_are_present(self):
        self.assertIn('https://jishangtech.com', self.html)
        self.assertIn("技赏科技JsTech", self.html)
        self.assertIn('rel="noopener noreferrer"', self.html)
        self.assertGreaterEqual(self.html.count("技赏科技JsTech"), 2)  # 外观页 + 说明页
        self.assertIn("site-foot", self.html)
        self.assertIn(".site-foot", self.css)
        self.assertIn(".promo-card", self.css)
        self.assertIn("__FUYAO_VERSION__", self.html)

    def test_package_metadata_matches_branding(self):
        from fuyao import __homepage__, __wechat__

        self.assertEqual(__homepage__, "https://jishangtech.com")
        self.assertEqual(__wechat__, "技赏科技JsTech")


class TestProjectDocsBranding(unittest.TestCase):
    """README / FEATURES / 文档必须带上官网与公众号，且不能残留占位域名。"""

    def _read(self, *parts):
        path = os.path.join(ROOT_DIR, *parts)
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_readme_and_features_carry_promo(self):
        for name in ("README.md", "FEATURES.md"):
            text = self._read(name)
            self.assertIn("https://jishangtech.com", text, name)
            self.assertIn("技赏科技JsTech", text, name)
            self.assertNotIn("example.com", text, name)

    def test_metadata_and_github_files(self):
        pyproject = self._read("pyproject.toml")
        self.assertIn("https://jishangtech.com", pyproject)
        self.assertIn("[project.urls]", pyproject)
        for rel in (".github/workflows/ci.yml", "CONTRIBUTING.md", "SECURITY.md", ".gitattributes",
                    "docs/assets/console-light.png", "docs/assets/console-dark.png"):
            self.assertTrue(os.path.exists(os.path.join(ROOT_DIR, rel)), rel)

    def test_no_stale_socks_claims_in_docs(self):
        manual = self._read("docs", "manual.md")
        self.assertNotIn("`http://` 或 `socks5://`；适合", manual)
        self.assertIn("socks5", manual)
        self.assertIn("任务进行中", manual)


class TestPackagingInputs(unittest.TestCase):
    """打包清单必须覆盖 GitHub 仓库文件，同时排除运行数据与字节码。"""

    def _files(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "fuyao_build_zip", os.path.join(ROOT_DIR, "packaging", "build_zip.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, sorted(rel for _path, rel in module.iter_files())

    def test_iter_files_includes_github_and_required(self):
        module, rels = self._files()
        for rel in module.REQUIRED_FILES:
            self.assertIn(rel, rels, rel)
        self.assertIn(".github/workflows/ci.yml", rels)
        self.assertIn(".github/ISSUE_TEMPLATE/bug_report.yml", rels)
        self.assertIn(".gitattributes", rels)
        self.assertIn("scripts/publish_github.sh", rels)

    def test_iter_files_excludes_runtime_and_caches(self):
        _module, rels = self._files()
        for rel in rels:
            self.assertFalse(rel.endswith((".pyc", ".pyo", ".zip")), rel)
            self.assertNotIn("__pycache__", rel)
            self.assertNotIn("/config.json", "/" + rel)
            self.assertNotIn("secrets.json", rel)
            self.assertNotIn("tasks.jsonl", rel)
            self.assertFalse(rel.startswith(".git/"), rel)

    def test_publish_script_is_executable_and_guards_data(self):
        path = os.path.join(ROOT_DIR, "scripts", "publish_github.sh")
        self.assertTrue(os.access(path, os.X_OK), "publish_github.sh 需要可执行权限")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for token in ("secrets.json", "tasks.jsonl", "gh repo create", "git push -u origin main"):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
