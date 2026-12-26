# -*- coding: utf-8 -*-
"""热键与语音进程管理的回归测试。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("FUYAO_NO_KEYCHAIN", "1")


class TestPanicHotkey(unittest.TestCase):
    def test_parse_hotkey_accepts_supported_combos(self):
        from fuyao.hotkey import _parse_hotkey

        self.assertEqual(_parse_hotkey("esc,esc"), (27, 27))
        self.assertEqual(_parse_hotkey("f12"), (123,))
        self.assertEqual(_parse_hotkey("ESC + ESC"), (27, 27))
        with self.assertRaises(ValueError):
            _parse_hotkey("ctrl+alt+delete")

    def test_double_press_fires_once(self):
        from fuyao.hotkey import PanicHotkey

        fired = []
        hk = PanicHotkey(on_panic=lambda: fired.append(time.time()))
        # 按下 → 松开 → 按下（窗口内）
        hk._evaluate((True, True))
        hk._evaluate((False, False))
        hk._evaluate((True, True))
        self.assertEqual(len(fired), 1)
        # 按住不放不会重复触发
        hk._evaluate((True, True))
        hk._evaluate((True, True))
        self.assertEqual(len(fired), 1)

    def test_slow_double_press_does_not_fire(self):
        from fuyao.hotkey import PanicHotkey

        fired = []
        hk = PanicHotkey(on_panic=lambda: fired.append(1), window_ms=200)
        hk._evaluate((True, True))
        hk._evaluate((False, False))
        hk._last_hit -= 1.0
        hk._evaluate((True, True))
        self.assertEqual(fired, [])
        # 但这一次按下会成为新的“第一次”，窗口内再按一次仍能触发
        hk._evaluate((False, False))
        hk._evaluate((True, True))
        self.assertEqual(len(fired), 1)

    def test_single_key_fires_immediately(self):
        from fuyao.hotkey import PanicHotkey

        fired = []
        hk = PanicHotkey(combo="f12", on_panic=lambda: fired.append(1))
        hk._evaluate((True,))
        hk._evaluate((False,))
        self.assertEqual(len(fired), 1)
        self.assertEqual(hk.trigger_count, 1)
        self.assertIn("F12", hk.describe())

    def test_describe_uses_chinese_and_window(self):
        from fuyao.hotkey import PanicHotkey

        hk = PanicHotkey(combo="esc,esc", window_ms=900)
        self.assertEqual(hk.describe(), "Esc 连按两次（900 毫秒内）")

    def test_start_never_blocks_even_without_permission(self):
        """macOS 无“输入监控”时 CGEventSourceKeyState 会挂死，start 必须立刻返回。"""
        from fuyao.hotkey import PanicHotkey

        hk = PanicHotkey()
        t0 = time.time()
        self.assertTrue(hk.start())
        self.assertLess(time.time() - t0, 0.5)
        try:
            # 最多等 4 秒让后台探测得出结论（可用或不可用），期间主线程不被阻塞
            for _ in range(40):
                if hk.available is not None:
                    break
                time.sleep(0.1)
        finally:
            hk.stop()
        self.assertIsNotNone(hk.available)
        if hk.available is False:
            self.assertTrue(hk.last_error)

    def test_panic_via_http_reports_connection_failure(self):
        from fuyao.hotkey import panic_via_http

        ok, msg = panic_via_http(1, timeout=0.5)
        self.assertFalse(ok)
        self.assertTrue(msg)


class TestVoiceControl(unittest.TestCase):
    def test_speak_process_register_and_stop(self):
        from fuyao import voice

        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        voice.register(proc)
        self.assertGreaterEqual(voice.active_count(), 1)
        result = voice.stop_speaking()
        self.assertGreaterEqual(result["stopped"], 1)
        self.assertEqual(result["running"], 0)
        try:
            proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()
        # 再停一次（没有进程）也应当成功且返回 0
        self.assertEqual(voice.stop_speaking()["stopped"], 0)

    def test_tts_backends_shape(self):
        from fuyao.voice import tts_backends

        engine, ok, note = tts_backends()
        self.assertIsInstance(engine, str)
        self.assertIsInstance(ok, bool)
        self.assertTrue(note)

    def test_list_voices_returns_list(self):
        from fuyao.voice import list_voices

        voices = list_voices()
        self.assertIsInstance(voices, list)
        for item in voices:
            self.assertIn("name", item)


if __name__ == "__main__":
    unittest.main(verbosity=2)
