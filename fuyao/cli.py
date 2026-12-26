# -*- coding: utf-8 -*-
"""扶摇命令行入口：serve / demo / doctor / doctor --ping / run / stop-check / version。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from . import __version__
from .capture import CaptureConfig, Capturer
from .config import MODES, load_config, resolve_api_key
from .providers import build_provider
from .util import (
    linux_distro,
    platform_key,
    platform_name,
    redact,
    which,
)


def cmd_version(_args: argparse.Namespace) -> int:
    from . import __codename__, __license__, __product__

    print("%s v%s（%s）" % (__product__, __version__, __license__))
    print("Python %s · %s · 仅依赖标准库" % (sys.version.split()[0], platform_name()))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    return serve(
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
        demo_default=args.demo,
    )


def cmd_demo(args: argparse.Namespace) -> int:
    """终端一键演示：离线模拟桌面上跑完整任务，不需要任何密钥。"""
    from .brain import Brain, BrainEvent

    brain = Brain(load_config(), demo=True)
    print("🎬 扶摇离线演示（不触碰真实屏幕）")
    tasks = args.task or [
        "搜索「扶摇」",
        "打开设置并切换语音播报",
        '发消息「你好，我是扶摇」',
    ]
    seen_frames = {"n": 0}

    def on_event(ev: BrainEvent) -> None:
        if ev.type == "log":
            d = ev.data
            status = d.get("status", "info")
            icon = {"ok": "✅", "error": "❌", "warn": "⚠️", "risk": "🛑", "info": "•"}.get(status, "•")
            print("  %s %s  %s" % (icon, d.get("title", ""), ("— " + d.get("detail", "")) if d.get("detail") else ""))
        elif ev.type == "command":
            print("     ▶ 命令：%s" % ev.data.get("line", ""))
        elif ev.type == "reply":
            print("  💬 扶摇：%s" % ev.data.get("text", ""))
        elif ev.type == "frame":
            seen_frames["n"] += 1
        elif ev.type == "done":
            d = ev.data
            print("  🏁 完成：%s（%s 步）" % (d.get("summary", ""), d.get("steps", "?")))

    for i, task in enumerate(tasks, 1):
        print("\n── 演示任务 %d/%d：%s" % (i, len(tasks), task))
        # 每个演示任务要重置模拟桌面状态
        from .demo import DemoState

        if hasattr(brain, "demo_state"):
            brain.demo_state.reset()
        result = brain.run_task(task, mode="auto", on_event=on_event)
        print("  结果：%s" % (result.get("summary", "")))
    print("\n共渲染 %d 帧模拟屏幕。以上全链路真实走过了安全网关、模拟执行与日志，未触碰你的电脑。" % seen_frames["n"])
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    points = 0
    total = 0
    failed: List[str] = []

    def line(ok: bool, title: str, detail: str = "", howto: str = "") -> None:
        nonlocal points, total
        total += 1
        if ok:
            points += 1
        else:
            failed.append(title)
        mark = "✅" if ok else "❌"
        print("  %s %s%s" % (mark, title, ("：" + detail) if detail else ""))
        if not ok and howto:
            print("     → 修复：%s" % howto)

    print("=" * 62)
    print("  扶摇体检  v%s" % __version__)
    print("=" * 62)
    print("\n【系统环境】")
    key = platform_key()
    print("  • 操作系统：%s %s" % (platform_name(), (" · " + linux_distro()) if linux_distro() else ""))
    print("  • Python：%s（仅标准库，无需 pip install 任何依赖）" % sys.version.split()[0])
    print("  • 数据目录：%s" % (os.environ.get("FUYAO_HOME") or os.path.expanduser("~/.fuyao")))
    if key == "linux" and os.environ.get("WAYLAND_DISPLAY"):
        print("  • 桌面会话：Wayland（若输入不可用，建议登录 X11 会话）")

    cfg = load_config()
    print("\n【截图能力】")
    cap = Capturer(CaptureConfig(
        display=int(cfg.get("capture", {}).get("display", 0)),
        max_edge=int(cfg.get("capture", {}).get("max_edge", 1280)),
        quality=int(cfg.get("capture", {}).get("quality", 82)),
    ))
    frame = cap.capture()
    dummy = bool(frame.meta.get("dummy"))
    line(not dummy, "屏幕捕捉",
         ("后端 %s，%dx%d，%s" % (cap.backend_name, frame.width, frame.height, frame.label)) if not dummy
         else frame.label,
         _capture_fix(key))
    if args.save_frame:
        ext = "svg" if "svg" in frame.mime else ("jpg" if "jpeg" in frame.mime else "png")
        out = os.path.abspath(args.save_frame if args.save_frame is not True else "fuyao-frame." + ext)
        with open(out, "wb") as fh:
            fh.write(frame.data)
        print("    已保存截图：%s" % out)

    print("\n【输入控制能力】")
    from .act import Executor

    exe = Executor(cfg).info
    line(exe.available, "点击与输入", exe.name if exe.available else exe.note, _input_fix(key))
    if exe.available and exe.note and key != "windows":
        print("    说明：%s" % exe.note)
    if key == "macos":
        try:
            import ctypes

            appserv = ctypes.CDLL(
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
            appserv.AXIsProcessTrusted.restype = ctypes.c_bool
            trusted = bool(appserv.AXIsProcessTrusted())
            line(trusted, "macOS 辅助功能权限", "已授权" if trusted else "未授权",
                 "系统设置 → 隐私与安全性 → 辅助功能，勾选“终端”（或你启动扶摇的程序）")
        except Exception:
            pass

    print("\n【模型与密钥】")
    prov = cfg.get("provider", {})
    pid = prov.get("id", "demo")
    has_key = bool(resolve_api_key(cfg))
    print("  • 当前供应商：%s / 模型：%s" % (pid, prov.get("model", "")))
    if pid != "demo":
        line(has_key, "API 密钥",
             "已配置（掩码 %s）" % _mask(resolve_api_key(cfg)) if has_key else "未配置",
             "运行 fuyao serve 后，在「设置 → 模型」粘贴密钥；或设置环境变量 FUYAO_API_KEY")
        if args.ping:
            print("  • 正在测试模型连通性（会发送一次很短的中文请求）…")
            try:
                from .providers import ChatMessage

                provider = build_provider(cfg)
                start = time.time()
                reply = provider.chat([ChatMessage("user", "请只回复两个字：在的")],
                                      temperature=0, max_tokens=20, stream=False)
                ms = int((time.time() - start) * 1000)
                line(True, "模型连通", "%d 毫秒：%s" % (ms, redact(str(reply).strip().replace("\n", " "), 60)))
            except Exception as exc:
                line(False, "模型连通", redact(str(exc), 200), "检查网络、base_url、模型名与密钥")
    else:
        print("  • 当前为内置演示供应商（无需密钥，不联网）。可在设置里切换 DeepSeek / 通义千问 / 豆包等。")

    print("\n【语音】")
    from .voice import stt_ready, tts_backends

    engine, tts_ok, tts_note = tts_backends()
    if tts_ok:
        print("  • 语音播报：✅ %s（%s）" % (engine, tts_note))
    else:
        print("  • 语音播报：未启用（可选）— %s" % tts_note)
    stt_ok, stt_msg = stt_ready()
    print("  • 语音识别：%s" % ("✅ " + stt_msg if stt_ok else "未配置（可选）— " + stt_msg))

    print("\n【安全配置】")
    mode = cfg.get("agent", {}).get("mode", "dry_run")
    print("  • 当前模式：%s（%s）" % (mode, MODES.get(mode, "")))
    print("  • 高风险确认：始终开启（发送 / 删除 / 支付 / 登录凭证 / 敏感快捷键）")
    hotkey_cfg = cfg.get("hotkey", {})
    print("  • 全局急停：%s（可在设置 → 安全里关闭）" % (
        "Esc 连按两次" if str(hotkey_cfg.get("combo", "esc,esc")) == "esc,esc"
        else str(hotkey_cfg.get("combo", ""))))
    print("  • 界面「紧急停止」与 fuyao panic 始终可用，不依赖全局热键权限")

    print("\n【可选增强】")
    from . import ocr

    ocr_ok, ocr_msg = ocr.ocr_available()
    print("  • 本地 OCR：%s" % ("✅ " + ocr_msg if ocr_ok else "未启用（可选）— " + ocr_msg))
    if ocr_ok:
        print("    关闭视觉后可把屏幕文字读给纯文本模型，省流量也保护隐私。")
    print("  • 截图留存：%s" % ("已开启（设置 → 隐私）" if cfg.get("privacy", {}).get("store_screenshots")
                              else "关闭（默认不落盘）"))

    print("\n" + "=" * 62)
    print("  总分：%d/%d 项通过%s" % (points, total, ("；未通过：" + "、".join(failed)) if failed else ""))
    print("=" * 62)
    return 0 if not failed else 1


def _mask(key: str) -> str:
    if len(key) <= 8:
        return "****"
    return key[:4] + "…" + key[-4:]


def _capture_fix(key: str) -> str:
    if key == "macos":
        return "系统设置 → 隐私与安全性 → 屏幕录制，勾选“终端”，然后完全退出并重新打开终端"
    if key == "windows":
        return "检查是否运行在全屏独占游戏/受保护视频中；尝试不用管理员启动"
    return ("X11：安装 scrot / imagemagick（如 `sudo apt install scrot` 或 `sudo dnf install scrot`）；"
            "Wayland：安装 grim；或设置 FUYAO_CAPTURE_CMD 为系统截图命令，用 {out} 占位输出路径")


def _input_fix(key: str) -> str:
    if key == "macos":
        return "系统设置 → 隐私与安全性 → 辅助功能，勾选“终端”；输入其他应用还需“输入监控”"
    if key == "windows":
        return "若目标程序以管理员身份运行，请右键扶摇启动脚本 → 以管理员身份运行"
    return ("X11：安装 xclip 或 xsel；Wayland：安装 ydotool（并运行 ydotoold），或登录 X11 桌面会话。"
            "国产系统 UOS/麒麟可在登录界面选择 X11 会话")


def cmd_run(args: argparse.Namespace) -> int:
    """命令行执行一次任务（便于脚本化、测试与自动化）。"""
    from .brain import Brain, BrainEvent

    cfg = load_config()
    if args.mode:
        cfg.setdefault("agent", {})["mode"] = args.mode
    demo = bool(args.demo) or cfg.get("provider", {}).get("id") == "demo"
    brain = Brain(cfg, demo=demo)
    mode = "auto" if (demo and not args.mode) else (args.mode or cfg.get("agent", {}).get("mode", "dry_run"))

    def on_event(ev: BrainEvent) -> None:
        if ev.type == "log":
            d = ev.data
            print("[%s] %s %s" % (d.get("status", "info"), d.get("title", ""), d.get("detail", "") or ""))
        elif ev.type == "reply":
            print("扶摇：%s" % ev.data.get("text", ""))
        elif ev.type == "confirm":
            pass
        elif ev.type == "done":
            print("完成：%s" % ev.data.get("summary", ""))

    def confirm(payload: Dict[str, Any]) -> bool:
        print("\n⚠️  需要确认：%s" % payload.get("title", ""))
        print("   原因：%s" % payload.get("detail", ""))
        print("   命令：%s" % payload.get("command", ""))
        if not args.live:
            print("   （未传 --live，按取消处理）")
            return False
        try:
            answer = input("   是否允许？请输入 y 并回车：").strip().lower()
        except EOFError:
            return False
        return answer in ("y", "yes", "是", "允许")

    if not args.live and mode not in ("dry_run", "guide"):
        print("提示：未传 --live，真实模式下所有需要确认的操作都会被取消。")
    result = brain.run_task(args.text, mode=mode, on_event=on_event, confirm=confirm)
    print(json.dumps({
        "ok": result.get("ok"), "summary": result.get("summary"),
        "steps": result.get("steps"), "elapsed": result.get("elapsed"),
    }, ensure_ascii=False))
    return 0 if result.get("ok") else 1


def cmd_check(_args: argparse.Namespace) -> int:
    from .server import serve

    return serve(open_browser=False)


def cmd_ping(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.provider:
        cfg.setdefault("provider", {})["id"] = args.provider
    if args.model:
        cfg.setdefault("provider", {})["model"] = args.model
    from .providers import ChatMessage

    provider = build_provider(cfg)
    start = time.time()
    try:
        reply = provider.chat([ChatMessage("user", "请只回复两个字：在的")],
                              temperature=0, max_tokens=20, stream=False)
        ms = int((time.time() - start) * 1000)
        print("✅ %s / %s 连通（%d 毫秒）：%s" % (
            cfg.get("provider", {}).get("id"), cfg.get("provider", {}).get("model"),
            ms, redact(str(reply).strip(), 80)))
        return 0
    except Exception as exc:
        print("❌ 连接失败：%s" % redact(str(exc), 300))
        return 1


def cmd_panic(args: argparse.Namespace) -> int:
    """向本机正在运行的扶摇发一次紧急停止（可绑定到系统快捷键 / 手机快捷指令）。"""
    from .hotkey import panic_via_http

    cfg = load_config()
    port = int(args.port or cfg.get("server", {}).get("port", 8765))
    token = os.environ.get("FUYAO_TOKEN", "").strip()
    ok, msg = panic_via_http(port, token=token, timeout=3.0)
    if ok:
        print("🛑 已发送紧急停止：%s" % (msg or "扶摇已停下并切回演练模式"))
        return 0
    print("❌ 未能停止：%s" % msg)
    print("   请确认 fuyao serve 正在运行（默认端口 %d），或直接关闭扶摇窗口。" % port)
    return 1


def cmd_models(args: argparse.Namespace) -> int:
    """列出当前供应商可用的模型，方便填写「设置 → 模型」。"""
    cfg = load_config()
    if args.provider:
        cfg.setdefault("provider", {})["id"] = args.provider
    if args.base_url:
        cfg.setdefault("provider", {})["base_url"] = args.base_url
    if args.key:
        cfg.setdefault("provider", {})["key_env"] = args.key
    pid = cfg.get("provider", {}).get("id", "demo")
    if pid == "demo":
        print("当前是内置演示供应商，模型固定为 demo。切换供应商后可列出真实模型。")
        return 0
    try:
        provider = build_provider(cfg)
        models = provider.list_models()
    except Exception as exc:
        print("❌ 获取模型列表失败：%s" % redact(str(exc), 300))
        return 1
    if not models:
        print("接口没有返回模型列表。可以直接在设置里手填模型名。")
        return 0
    print("共 %d 个模型：" % len(models))
    for name in models:
        mark = " ← 当前" if name == cfg.get("provider", {}).get("model") else ""
        print("  • %s%s" % (name, mark))
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    """查看 / 导出 / 清空本机任务历史。"""
    from . import history

    if args.clear:
        removed = history.clear_runs()
        print("已清空 %d 条任务历史。" % removed)
        return 0
    if args.export:
        dest = os.path.abspath(args.export)
        history.export_runs(dest)
        print("已导出到：%s" % dest)
        return 0
    rows = history.list_runs(limit=max(1, int(args.limit or 20)), keyword=args.q or "")
    st = history.stats()
    print("任务历史：共 %d 条，成功 %d 条，今天 %d 条，平均耗时 %.1f 秒"
          % (st["total"], st["ok"], st["today"], st["avg_elapsed"]))
    if not rows:
        print("（还没有记录。运行一次任务后会出现在这里。）")
        return 0
    for row in rows:
        mark = "✅" if row.get("ok") else "⚠️"
        print("%s %s  %s  [%s / %s 步 / %s 秒]"
              % (mark, str(row.get("ts", ""))[:19], redact(str(row.get("task", "")), 60),
                 row.get("mode", ""), row.get("steps", 0), row.get("elapsed", 0)))
        if row.get("summary"):
            print("     %s" % redact(str(row.get("summary", "")), 100))
    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    from .commands import ParseError, parse_line, parse_instant

    text = args.text
    instant = parse_instant(text)
    if instant:
        for c in instant:
            print(json.dumps({
                "verb": c.verb, "args": c.args, "describe": c.describe(), "instant": True,
            }, ensure_ascii=False))
        return 0
    try:
        cmd = parse_line(text)
    except ParseError as exc:
        print("解析失败：%s" % exc)
        return 1
    if cmd is None:
        print("不是命令")
        return 1
    print(json.dumps({"verb": cmd.verb, "args": cmd.args, "describe": cmd.describe()},
                     ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fuyao",
        description="扶摇 · 国产桌面语音智能体：说一句，它看着屏幕替你点",
    )
    parser.add_argument("--version", action="version", version="扶摇 FuYao " + __version__)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("serve", help="启动本地控制台（默认 http://127.0.0.1:8765）")
    p.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1）")
    p.add_argument("--port", type=int, default=None, help="端口（默认 8765）")
    p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p.add_argument("--demo", action="store_true", help="以离线演示模式启动（不读真实屏幕）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("demo", help="终端离线演示（不碰真实屏幕、不需要密钥）")
    p.add_argument("--task", action="append", default=None, help="自定义演示任务，可多次传入")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("doctor", help="体检：权限、截图、输入、模型、语音")
    p.add_argument("--ping", action="store_true", help="顺带测试模型连通性（会发一条很短请求）")
    p.add_argument("--save-frame", nargs="?", const=True, default=None, help="保存一张当前截图用于排查")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("run", help="命令行执行一次任务")
    p.add_argument("text", help="用户任务，例如：搜索「扶摇」")
    p.add_argument("--mode", choices=list(MODES.keys()), default=None)
    p.add_argument("--demo", action="store_true", help="使用离线演示桌面")
    p.add_argument("--live", action="store_true", help="允许真实执行并在终端请求确认")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("ping", help="测试模型连通性")
    p.add_argument("--provider", default=None)
    p.add_argument("--model", default=None)
    p.set_defaults(func=cmd_ping)

    p = sub.add_parser("models", help="列出当前供应商可用的模型")
    p.add_argument("--provider", default=None, help="临时指定供应商 id")
    p.add_argument("--base-url", default=None, help="临时指定接口地址")
    p.add_argument("--key", default=None, help="临时指定密钥所在的环境变量名")
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("panic", help="紧急停止正在运行的扶摇（本机接口）")
    p.add_argument("--port", type=int, default=None, help="服务端口（默认读取配置）")
    p.set_defaults(func=cmd_panic)

    p = sub.add_parser("history", help="查看 / 导出 / 清空任务历史")
    p.add_argument("--limit", type=int, default=20, help="显示条数（默认 20）")
    p.add_argument("-q", "--query", dest="q", default="", help="按关键字过滤任务与总结")
    p.add_argument("--export", default=None, help="导出为 JSON 文件的路径")
    p.add_argument("--clear", action="store_true", help="清空全部任务历史")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("parse", help="调试：解析一行命令或中文即时指令")
    p.add_argument("text")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("check", help="检查环境（已合并到 doctor）")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 1
    try:
        return int(func(args) or 0)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
