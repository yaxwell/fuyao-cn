# -*- coding: utf-8 -*-
"""核心增强功能的回归测试：供应商端点、变化检测截图、任务历史、
本地 OCR、新配置字段、新增服务端接口、主循环变化门控与用量统计。"""

from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zlib
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("FUYAO_NO_KEYCHAIN", "1")
os.environ.setdefault("FUYAO_HOME", tempfile.mkdtemp(prefix="fuyao-test-"))


# ---------------------------------------------------------------------------
# 供应商端点
# ---------------------------------------------------------------------------


class TestProviderEndpoints(unittest.TestCase):
    def test_endpoint_does_not_duplicate_version(self):
        from fuyao.providers import _endpoint

        self.assertEqual(_endpoint("https://api.deepseek.com/v1", "chat/completions"),
                         "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(_endpoint("https://ark.cn-beijing.volces.com/api/v3", "chat/completions"),
                         "https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        self.assertEqual(_endpoint("https://dashscope.aliyuncs.com/compatible-mode/v1", "models"),
                         "https://dashscope.aliyuncs.com/compatible-mode/v1/models")
        self.assertEqual(_endpoint("https://gateway.example.com", "models"),
                         "https://gateway.example.com/v1/models")
        self.assertEqual(_endpoint("https://api.deepseek.com/v1/", "chat/completions"),
                         "https://api.deepseek.com/v1/chat/completions")
        # 已经是完整地址就不重复拼接
        self.assertEqual(_endpoint("https://x.example.com/v1/chat/completions", "chat/completions"),
                         "https://x.example.com/v1/chat/completions")
        self.assertEqual(_endpoint("", "models"), "")

    def test_domestic_presets_use_openai_compatible_base(self):
        from fuyao.providers import build_provider

        expectations = {
            "deepseek": "https://api.deepseek.com/v1",
            "doubao": "https://ark.cn-beijing.volces.com/api/v3",
            "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "zhipu": "https://open.bigmodel.cn/api/paas/v4",
            "ernie": "https://qianfan.baidubce.com/v2",
            "hunyuan": "https://api.hunyuan.cloud.tencent.com/v1",
            "xinghuo": "https://spark-api-open.xf-yun.com/v1",
        }
        for pid, base in expectations.items():
            provider = build_provider({"provider": {"id": pid}, "privacy": {}})
            self.assertEqual(provider.info.base_url, base, pid)
            self.assertTrue(provider.info.model, pid)

    def test_list_models_parses_and_sorts(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from fuyao.providers import BaseProvider, ProviderInfo

        seen = {}

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen["path"] = self.path
                body = json.dumps({"data": [{"id": "zeta"}, {"id": "alpha"}, "beta"]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            port = httpd.server_address[1]
            provider = BaseProvider(
                ProviderInfo("t", "t", "http://127.0.0.1:%d/v1" % port, "m"), {})
            models = provider.list_models()
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertEqual(models, ["alpha", "beta", "zeta"])
        self.assertEqual(seen.get("path"), "/v1/models")

    def test_post_json_retries_on_server_error(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from fuyao.providers import _post_json

        calls = {"n": 0}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                calls["n"] += 1
                if calls["n"] < 3:
                    body = b'{"error":"busy"}'
                    self.send_response(503)
                else:
                    body = b'{"ok":true}'
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            port = httpd.server_address[1]
            with mock.patch("fuyao.providers.time.sleep", lambda *_: None):
                result = _post_json("http://127.0.0.1:%d/v1/x" % port, {}, {}, 5, retries=2)
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertTrue(result.get("ok"))
        self.assertEqual(calls["n"], 3)

    def test_cancel_before_request_raises(self):
        from fuyao.providers import ProviderCancelled, _post_json

        with self.assertRaises(ProviderCancelled):
            _post_json("http://127.0.0.1:1/v1/x", {}, {}, 1, retries=0, cancel=lambda: True)


# ---------------------------------------------------------------------------
# 变化检测截图
# ---------------------------------------------------------------------------


def _png_rgb(rows, width, height):
    """最小 PNG 编码器：仅用于测试，生成 RGB 图。"""
    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter type 0
        for r, g, b in row:
            raw += bytes((r, g, b))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def _solid(color, width=48, height=48):
    return _png_rgb([[color] * width for _ in range(height)], width, height)


def _striped(width=48, height=48):
    rows = []
    for y in range(height):
        rows.append([(255, 255, 255) if (x + y) % 8 < 4 else (0, 0, 0)
                     for x in range(width)])
    return _png_rgb(rows, width, height)


def _png_size(data):
    """从 PNG 的 IHDR 读取宽高。"""
    return struct.unpack(">II", data[16:24])


def _stub_capturer(frames, **cfg_kwargs):
    """绕过真实截图后端，直接喂 PNG 字节给变化检测。"""
    from fuyao.capture import CaptureConfig, Capturer, DisplayInfo, RawCapture

    cap = object.__new__(Capturer)
    cap.config = CaptureConfig(**cfg_kwargs)
    cap._seq = 0
    cap._prev_data = None
    cap._prev_mime = "image/jpeg"
    cap._prev_thumb = None
    cap._backend = "stub"
    w, h = _png_size(frames[0])
    cap._displays = [DisplayInfo(index=0, name="测试显示器", width_pt=float(w),
                                height_pt=float(h), width_px=w, height_px=h,
                                scale=1.0, is_main=True)]
    queue = list(frames)

    def grab():
        data = queue.pop(0) if queue else frames[-1]
        width, height = _png_size(data)
        return RawCapture(data=data, mime="image/png", width=width, height=height,
                          width_pt=width, height_pt=height)

    cap._grab = grab
    return cap


class TestCaptureChangeGating(unittest.TestCase):
    def test_parse_region_clamps_and_rejects_small(self):
        from fuyao.capture import _parse_region

        self.assertEqual(_parse_region("", 100, 100), None)
        self.assertEqual(_parse_region("0,0,50,50", 100, 100), (0, 0, 50, 50))
        # 越界部分被裁到图像内
        self.assertEqual(_parse_region("80,80,50,50", 100, 100), (80, 80, 20, 20))
        # 裁剪后小于 16px（或非法输入）视为无效
        self.assertIsNone(_parse_region("90,90,50,50", 100, 100))
        self.assertIsNone(_parse_region("0,0,5,5", 100, 100))
        # 负数起点被夹到 0，其余正常
        self.assertEqual(_parse_region("-5,0,50,50", 100, 100), (0, 0, 50, 50))
        self.assertIsNone(_parse_region("abc", 100, 100))

    def test_thumb_decodes_png_without_pillow(self):
        from fuyao.capture import _decode_png_gray, _thumb

        data = _striped()
        decoded = _decode_png_gray(data, 32)
        if decoded is None:
            self.skipTest("当前环境安装了 Pillow，纯 Python 解码分支不启用")
        self.assertEqual(len(decoded), 32 * 32)
        thumb = _thumb(data, "image/png")
        self.assertEqual(len(thumb), 32 * 32)

    def test_unchanged_frame_is_reused(self):
        frame = _striped()
        cap = _stub_capturer([frame, frame, frame])
        first = cap.capture(force=False)
        self.assertTrue(first.changed)
        second = cap.capture(force=False)
        self.assertFalse(second.changed)
        self.assertEqual(second.diff, 0.0)
        self.assertTrue(second.meta.get("unchanged"))
        self.assertEqual(second.data, first.data)
        third = cap.capture(force=False)
        self.assertFalse(third.changed)

    def test_changed_frame_detected(self):
        cap = _stub_capturer([_solid((10, 10, 10)), _striped(), _striped()])
        first = cap.capture(force=False)
        self.assertTrue(first.changed)
        second = cap.capture(force=False)
        self.assertTrue(second.changed)
        self.assertGreater(second.diff, 0)

    def test_blank_frames_are_conservative(self):
        """纯色画面不可靠比较，必须按“有变化”处理，不能误判为无变化。"""
        cap = _stub_capturer([_solid((0, 0, 0)), _solid((255, 255, 255))])
        cap.capture(force=False)
        second = cap.capture(force=False)
        self.assertTrue(second.changed)

    def test_force_disables_gating(self):
        frame = _striped()
        cap = _stub_capturer([frame, frame])
        cap.capture(force=False)
        forced = cap.capture(force=True)
        self.assertTrue(forced.changed)

    def test_region_crop_remaps_display(self):
        try:
            from PIL import Image  # noqa: F401
        except Exception:
            self.skipTest("未安装 Pillow，区域裁剪不可用（会安全忽略）")
        cap = _stub_capturer([_striped(64, 64)], region="10,20,20,20")
        frame = cap.capture(force=True)
        self.assertEqual((frame.width, frame.height), (20, 20))
        self.assertEqual(frame.meta.get("region"), (10, 20, 20, 20))
        # 显示器逻辑几何被收窄到裁剪区，坐标换算仍落在裁剪区
        self.assertEqual(frame.to_screen(0, 0), (10.0, 20.0))
        self.assertEqual(frame.to_screen(20, 20), (30.0, 40.0))

    def test_screenshot_retention_rotates(self):
        home = tempfile.mkdtemp(prefix="fuyao-shots-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            # keep_shots 最小为 5（与配置校验一致）
            cap = _stub_capturer(
                [_solid((i, i, i)) for i in (5, 60, 120)],
                store_screenshots=True, keep_shots=5,
            )
            for _ in range(8):
                cap.capture(force=True)
            folder = os.path.join(home, "cache", "shots")
            files = [n for n in os.listdir(folder) if not n.startswith(".")]
        self.assertEqual(len(files), 5)


# ---------------------------------------------------------------------------
# 任务历史
# ---------------------------------------------------------------------------


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="fuyao-hist-")
        self.env = mock.patch.dict(os.environ, {"FUYAO_HOME": self.home})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_record_list_stats_and_detail(self):
        from fuyao import history

        history.clear_runs()
        entry = history.record_run(
            "打开微信", "已打开", "auto", ok=True, steps=3, elapsed=1.26,
            commands=[{"command": "click 1 2", "describe": "点击", "ok": True,
                       "status": "ok", "risk": "low"}],
            run_id="run-1",
        )
        self.assertEqual(entry["run_id"], "run-1")
        self.assertEqual(entry["action_count"], 1)
        rows = history.list_runs(10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(history.get_run("run-1")["task"], "打开微信")
        st = history.stats()
        self.assertEqual((st["total"], st["ok"], st["failed"]), (1, 1, 0))
        self.assertEqual(history.list_runs(10, keyword="微信")[0]["run_id"], "run-1")
        self.assertEqual(history.list_runs(10, keyword="不存在"), [])

    def test_secrets_are_redacted(self):
        from fuyao import history

        history.clear_runs()
        history.record_run("key=sk-abcdef1234567890", "token abcdefghijklmnop",
                           "auto", True, 1, 0.1, run_id="r2")
        row = history.get_run("r2")
        blob = json.dumps(row, ensure_ascii=False)
        self.assertNotIn("sk-abcdef1234567890", blob)

    def test_export_is_utf8_bom_and_valid_json(self):
        from fuyao import history

        history.clear_runs()
        history.record_run("导出测试", "完成", "dry_run", True, 1, 0.5, run_id="r3")
        dest = os.path.join(self.home, "exports", "a.json")
        history.export_runs(dest)
        with open(dest, "rb") as fh:
            raw = fh.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        payload = json.loads(raw.decode("utf-8-sig"))
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["tasks"][0]["run_id"], "r3")

    def test_clear_removes_all(self):
        from fuyao import history

        history.clear_runs()
        history.record_run("a", "b", "auto", True, 1, 0.1, run_id="x")
        history.record_run("c", "d", "auto", False, 1, 0.1, run_id="y")
        self.assertEqual(history.clear_runs(), 2)
        self.assertEqual(history.list_runs(10), [])


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------


class TestOcr(unittest.TestCase):
    def test_unavailable_is_explicit_not_fabricated(self):
        from fuyao import ocr

        with mock.patch.object(ocr, "tesseract_path", lambda: None):
            ok, msg = ocr.ocr_available()
            text_ok, text_msg = ocr.image_to_text(b"fake", "image/png")
        self.assertFalse(ok)
        self.assertIn("Tesseract", msg)
        self.assertFalse(text_ok)
        self.assertTrue(text_msg)

    def test_language_argument_prefers_chinese(self):
        from fuyao import ocr

        with mock.patch.object(ocr, "ocr_languages", lambda: ("chi_sim", "eng")):
            self.assertEqual(ocr._lang_arg(), "chi_sim+eng")
        with mock.patch.object(ocr, "ocr_languages", lambda: ("eng",)):
            self.assertEqual(ocr._lang_arg(), "eng")


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


class TestConfigExtras(unittest.TestCase):
    def test_new_defaults_exist(self):
        from fuyao.config import DEFAULTS

        self.assertEqual(DEFAULTS["agent"]["change_wait_ms"], 2500)
        self.assertEqual(DEFAULTS["capture"]["region"], "")
        self.assertEqual(DEFAULTS["privacy"]["keep_shots"], 40)
        self.assertEqual(DEFAULTS["hotkey"]["combo"], "esc,esc")
        self.assertIn("proxy", DEFAULTS["provider"])

    def test_validate_clamps_new_fields(self):
        from fuyao.config import validate_config

        cfg = {
            "agent": {"change_wait_ms": 999999, "confirm_timeout": 1},
            "capture": {"format": "bmp", "display": -3, "region": " x " * 40},
            "privacy": {"keep_shots": 9999},
            "hotkey": {"window_ms": 1, "combo": "esc,esc"},
            "provider": {"proxy": "http://127.0.0.1:7890"},
        }
        out = validate_config(cfg)
        self.assertEqual(out["agent"]["change_wait_ms"], 15000)
        self.assertEqual(out["agent"]["confirm_timeout"], 10)
        self.assertEqual(out["capture"]["format"], "jpeg")
        self.assertEqual(out["capture"]["display"], 0)
        self.assertLessEqual(len(out["capture"]["region"]), 40)
        self.assertEqual(out["privacy"]["keep_shots"], 500)
        self.assertEqual(out["hotkey"]["window_ms"], 200)
        self.assertEqual(out["provider"]["proxy"], "http://127.0.0.1:7890")

    def test_update_config_accepts_new_fields_and_drops_unknown(self):
        from fuyao.config import PATCH_FIELDS, load_config, update_config

        home = tempfile.mkdtemp(prefix="fuyao-cfg-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            cfg = update_config({
                "agent": {"change_wait_ms": 1200, "evil": 1},
                "capture": {"region": "0,0,100,100"},
                "privacy": {"keep_shots": 25},
                "hotkey": {"enabled": False},
                "provider": {"proxy": "socks5://127.0.0.1:1080"},
                "unknown": {"x": 1},
            }, load_config())
        self.assertEqual(cfg["agent"]["change_wait_ms"], 1200)
        self.assertNotIn("evil", cfg["agent"])
        self.assertEqual(cfg["capture"]["region"], "0,0,100,100")
        self.assertEqual(cfg["privacy"]["keep_shots"], 25)
        self.assertFalse(cfg["hotkey"]["enabled"])
        self.assertEqual(cfg["provider"]["proxy"], "socks5://127.0.0.1:1080")
        self.assertNotIn("unknown", cfg)
        # 白名单与 update_config 保持同步
        for key in ("change_wait_ms", "change_wait_ms"):
            self.assertIn(key, PATCH_FIELDS["agent"])
        self.assertIn("region", PATCH_FIELDS["capture"])
        self.assertIn("keep_shots", PATCH_FIELDS["privacy"])


# ---------------------------------------------------------------------------
# 主循环：变化门控 / 用量 / 历史
# ---------------------------------------------------------------------------


class _FakeProvider:
    def __init__(self, replies, usage=None):
        self.replies = list(replies)
        self.usage = usage
        self.calls = 0
        self.last_usage = {}
        self.cancel_check = None
        self.messages = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.messages = list(messages)
        self.last_usage = dict(self.usage or {})
        return self.replies.pop(0) if self.replies else 'done "结束"\n'


class TestBrainLoopExtras(unittest.TestCase):
    def _brain(self, changed, replies, usage=None):
        from fuyao.brain import Brain
        from fuyao.config import load_config
        from fuyao.types import Frame

        cfg = load_config()
        cfg["agent"]["change_wait_ms"] = 0
        cfg["agent"]["settle_ms"] = 0
        brain = Brain(cfg, demo=True)
        brain.demo = False  # 用假供应商走普通路径
        brain.provider = _FakeProvider(replies, usage=usage)
        brain.capturer.capture = lambda force=True: Frame(
            data=b"frame", mime="image/png", width=100, height=80,
            changed=changed, diff=0.0 if not changed else 0.5,
        )
        return brain

    def test_unchanged_screen_skips_model_and_stops(self):
        brain = self._brain(False, ['done "不应该被调用"\n'])
        result = brain.run_task("做点事情", mode="dry_run")
        self.assertEqual(brain.provider.calls, 0)
        self.assertIn("屏幕没有变化", result["summary"])
        self.assertFalse(result["ok"])

    def test_usage_accumulates_across_steps(self):
        # 第一轮必须是真实操作（MUTATING），主循环才会进入第二轮
        brain = self._brain(True, ['click 10 10\n', 'done "完成"\n'],
                            usage={"prompt_tokens": 10, "completion_tokens": 5,
                                   "total_tokens": 15})
        result = brain.run_task("做点事情", mode="dry_run")
        self.assertEqual(brain.provider.calls, 2)
        self.assertEqual(result["usage"]["total_tokens"], 30)
        self.assertEqual(result["usage"]["prompt_tokens"], 20)
        self.assertIn("run_id", result)

    def test_history_written_after_real_mode_run(self):
        from fuyao import history

        home = tempfile.mkdtemp(prefix="fuyao-runhist-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            history.clear_runs()
            brain = self._brain(True, ['done "记一笔"\n'])
            result = brain.run_task("记录历史", mode="dry_run")
            rows = history.list_runs(10)
        self.assertTrue(result["ok"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["run_id"], result["run_id"])
        self.assertEqual(rows[0]["task"], "记录历史")

    def test_history_toggle_off_writes_nothing(self):
        from fuyao import history

        home = tempfile.mkdtemp(prefix="fuyao-runhist-off-")
        with mock.patch.dict(os.environ, {"FUYAO_HOME": home}):
            history.clear_runs()
            brain = self._brain(True, ['done "不记"\n'])
            brain.cfg["agent"]["task_history"] = False
            result = brain.run_task("不该写历史", mode="dry_run")
            rows = history.list_runs(10)
        self.assertTrue(result["ok"])
        self.assertEqual(rows, [])

    def test_vision_off_prompt_mentions_no_screenshot(self):
        from fuyao.brain import Brain
        from fuyao.config import load_config
        from fuyao.types import Frame

        cfg = load_config()
        cfg["provider"]["vision"] = False
        cfg["agent"]["change_wait_ms"] = 0
        cfg["agent"]["settle_ms"] = 0
        brain = Brain(cfg, demo=True)
        brain.provider = _FakeProvider(['done "ok"\n'])
        brain.capturer.capture = lambda force=True: Frame(
            data=b"frame", mime="image/png", width=100, height=80, changed=True)
        with mock.patch("fuyao.ocr.image_to_text", lambda *a, **k: (False, "no ocr")):
            brain.run_task("测试无视觉", mode="dry_run")
        sent = brain.provider.messages
        self.assertEqual(len(sent), 1)
        self.assertIn("未开启视觉输入", sent[0].content)
        self.assertEqual(sent[0].images, [])


# ---------------------------------------------------------------------------
# 服务端新增接口
# ---------------------------------------------------------------------------


class TestServerExtras(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="fuyao-srv-")
        cls.env = mock.patch.dict(os.environ, {"FUYAO_HOME": cls.home, "FUYAO_TOKEN": ""})
        cls.env.start()
        from fuyao.server import make_server, pick_port

        cls.port = pick_port("127.0.0.1", 8970)
        cls.httpd, cls.app = make_server("127.0.0.1", cls.port, demo_default=True)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      kwargs={"poll_interval": 0.2}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        except Exception:
            pass
        cls.env.stop()

    def get(self, path):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path))
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read()
            finally:
                exc.close()

    def post(self, path, payload=None):
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_state_includes_new_sections(self):
        status, body = self.get("/api/state")
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertIn("hotkey", data)
        self.assertIn("ocr", data)
        self.assertIn("confirm_timeout", data)
        self.assertGreaterEqual(data["confirm_timeout"], 10)

    def test_models_demo(self):
        status, data = self.post("/api/models")
        self.assertTrue(data["ok"])
        self.assertEqual(data["models"], ["demo"])

    def test_history_empty_then_export(self):
        from fuyao import history

        history.clear_runs()
        status, body = self.get("/api/history?limit=10")
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertIn("stats", data)
        status, data = self.post("/api/history/export")
        self.assertTrue(data["ok"])
        self.assertTrue(os.path.isfile(data["path"]))
        self.assertTrue(data["path"].startswith(self.home))

    def test_history_export_paths_are_unique(self):
        status, first = self.post("/api/history/export")
        self.assertTrue(first["ok"])
        status, second = self.post("/api/history/export")
        self.assertTrue(second["ok"])
        self.assertNotEqual(first["path"], second["path"])
        self.assertTrue(os.path.isfile(first["path"]))
        self.assertTrue(os.path.isfile(second["path"]))

    def test_concurrent_run_returns_409(self):
        started = threading.Event()
        release = threading.Event()

        class SlowBrain:
            mode = "auto"

            def run_task(self, task, mode=None, on_event=None, stop_event=None, confirm=None):
                started.set()
                release.wait(5)
                return {"ok": True, "summary": "完成", "steps": 1, "elapsed": 0.01}

        slow = SlowBrain()
        original = self.app.brain
        # 只替换演示 brain，/api/state 仍用真实 brain 读取执行器信息
        self.app.brain = lambda demo=False: slow if demo else original(demo)
        try:
            status, data = self.post("/api/run", {"task": "慢任务", "demo": True})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            self.assertTrue(started.wait(3))
            status2, data2 = self.post("/api/run", {"task": "第二个任务", "demo": True})
            self.assertEqual(status2, 409)
            self.assertFalse(data2["ok"])
            release.set()
            for _ in range(50):
                _, body = self.get("/api/state")
                if not json.loads(body.decode("utf-8"))["running"]:
                    break
                time.sleep(0.05)
            self.assertFalse(self.app.hub.running)
        finally:
            release.set()
            self.app.brain = original

    def test_oversized_json_body_returns_413(self):
        conn = socket.create_connection(("127.0.0.1", self.port), 5)
        try:
            conn.sendall(
                b"POST /api/config HTTP/1.0\r\nHost: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\nContent-Length: 999999999\r\n\r\n"
            )
            # HTTP/1.0 响应后服务端会关闭连接；必须读到 EOF，单次 recv 可能只拿到响应头（CI 上曾偶发）。
            chunks = []
            while True:
                part = conn.recv(4096)
                if not part:
                    break
                chunks.append(part)
            raw = b"".join(chunks)
        finally:
            conn.close()
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertIn(b" 413 ", head.splitlines()[0])
        self.assertIn("请求体过大", json.loads(body.decode("utf-8"))["error"])

    def test_history_detail_unknown_is_404(self):
        status, body = self.get("/api/history/does-not-exist")
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_panic_switches_to_dry_run(self):
        status, data = self.post("/api/panic")
        self.assertTrue(data["ok"])
        self.assertIn("voice", data)
        _, body = self.get("/api/state")
        state = json.loads(body.decode("utf-8"))
        self.assertEqual(state["mode"], "dry_run")
        self.assertFalse(state["running"])

    def test_voice_stop_without_speech(self):
        status, data = self.post("/api/voice/stop")
        self.assertTrue(data["ok"])
        self.assertIn("message", data)

    def test_screenshots_list_and_traversal_guard(self):
        status, body = self.get("/api/screenshots")
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertIn("shots", data)
        status, body = self.get("/api/screenshots/..%2F..%2Fetc%2Fpasswd")
        self.assertIn(status, (400, 404))

    def test_config_patch_accepts_new_fields(self):
        status, data = self.post("/api/config", {"patch": {
            "capture": {"region": "0,0,80,60", "format": "png"},
            "hotkey": {"enabled": False},
            "agent": {"change_wait_ms": 1000},
            "privacy": {"keep_shots": 12, "store_screenshots": False},
        }})
        self.assertTrue(data["ok"])
        cfg = data["config"]
        self.assertEqual(cfg["capture"]["region"], "0,0,80,60")
        self.assertEqual(cfg["capture"]["format"], "png")
        self.assertFalse(cfg["hotkey"]["enabled"])
        self.assertEqual(cfg["agent"]["change_wait_ms"], 1000)
        self.assertEqual(cfg["privacy"]["keep_shots"], 12)

    def test_hotkey_restarts_immediately_on_config_change(self):
        events = []

        class FakeHotkey:
            def __init__(self, combo, window_ms, on_panic):
                self.combo = combo
                self.window_ms = window_ms
                events.append(("init", combo, window_ms))

            def start(self):
                events.append(("start", self.window_ms))
                return True

            def stop(self):
                events.append(("stop", self.window_ms))

            def status(self):
                return {"combo": self.combo, "describe": "", "available": True,
                        "running": True, "error": "", "triggers": 0}

        with mock.patch("fuyao.hotkey.PanicHotkey", FakeHotkey):
            status, data = self.post("/api/config", {"patch": {
                "hotkey": {"enabled": True, "window_ms": 600},
            }})
            self.assertTrue(data["ok"])
            self.assertIn(("start", 600), events)
            status, data = self.post("/api/config", {"patch": {
                "hotkey": {"enabled": False},
            }})
            self.assertTrue(data["ok"])
            self.assertIn(("stop", 600), events)
            self.assertIsNone(self.app.hotkey)


class TestServerToken(unittest.TestCase):
    TOKEN = "t0k-A_b.c-9_Z"

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="fuyao-token-")
        cls.env = mock.patch.dict(os.environ, {
            "FUYAO_HOME": cls.home, "FUYAO_TOKEN": cls.TOKEN,
        })
        cls.env.start()
        from fuyao.server import make_server, pick_port

        cls.port = pick_port("127.0.0.1", 8990)
        cls.httpd, cls.app = make_server("127.0.0.1", cls.port, demo_default=True)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      kwargs={"poll_interval": 0.2}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        except Exception:
            pass
        cls.env.stop()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def test_api_requires_token(self):
        status, _, raw = self.request("GET", "/api/state")
        self.assertEqual(status, 401)
        self.assertFalse(json.loads(raw.decode("utf-8"))["ok"])

    def test_header_and_query_token_accepted(self):
        status, _, raw = self.request("GET", "/api/state", headers={"X-Fuyao-Token": self.TOKEN})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
        quoted = urllib.parse.quote(self.TOKEN, safe="")
        status, _, raw = self.request("GET", "/api/state?token=" + quoted)
        self.assertEqual(status, 200)

    def test_wrong_token_rejected(self):
        status, _, _ = self.request("GET", "/api/state", headers={"X-Fuyao-Token": "wrong"})
        self.assertEqual(status, 401)
        status, headers, _ = self.request("GET", "/?token=wrong")
        self.assertEqual(status, 401)
        self.assertNotIn("set-cookie", headers)

    def test_browser_token_exchanges_for_cookie_and_redirects(self):
        quoted = urllib.parse.quote(self.TOKEN, safe="")
        status, headers, raw = self.request("GET", "/?token=" + quoted)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("location"), "/")
        cookie = headers.get("set-cookie", "")
        self.assertIn("fuyao_token=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual(raw, b"")
        pair = cookie.split(";")[0]
        status, _, raw = self.request("GET", "/api/state", headers={"Cookie": pair})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
        status, _, raw = self.request("POST", "/api/config",
                                      body={"patch": {"ui": {"onboarding_done": True}}},
                                      headers={"Cookie": pair})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
        # 其它查询参数保留，令牌从地址栏去掉
        status, headers, _ = self.request("GET", "/?x=1&token=" + quoted + "&y=2")
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("location"), "/?x=1&y=2")

    def test_sse_works_with_cookie(self):
        quoted = urllib.parse.quote(self.TOKEN, safe="")
        _, headers, _ = self.request("GET", "/?token=" + quoted)
        pair = headers["set-cookie"].split(";")[0]
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/events", headers={"Cookie": pair})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn(b"hello", resp.readline())
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
