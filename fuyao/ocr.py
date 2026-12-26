# -*- coding: utf-8 -*-
"""轻量本地 OCR：视觉模型不可用时，把屏幕文字读出来给文本模型。

不引入任何 Python 依赖：检测系统里已有的 Tesseract 命令行（macOS 可用
`brew install tesseract tesseract-lang`，Ubuntu / 统信 / 麒麟可用
`sudo apt install tesseract-ocr tesseract-ocr-chi-sim`，Windows 用 UB-Mannheim
安装包）。没有安装时返回明确原因，不伪造结果。

同时提供 `ocr_available()` 供权限自检与界面提示使用。
"""

from __future__ import annotations

import os
import tempfile
from typing import Optional, Tuple

from .util import decode_process_output, run_cmd, which

_OCR_LANG_CACHE: Optional[str] = None


def tesseract_path() -> Optional[str]:
    return os.environ.get("FUYAO_TESSERACT") or which("tesseract")


def ocr_languages() -> Tuple[str, ...]:
    """返回 tesseract 已安装的语言包集合（用于挑选中文包）。"""
    global _OCR_LANG_CACHE
    if _OCR_LANG_CACHE is not None:
        return tuple(_OCR_LANG_CACHE.split(","))
    exe = tesseract_path()
    if not exe:
        _OCR_LANG_CACHE = ""
        return tuple()
    try:
        proc = run_cmd([exe, "--list-langs"], timeout=10)
        text = decode_process_output(proc.stdout + proc.stderr)
        langs = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("List of") or " " in line:
                continue
            langs.append(line)
        _OCR_LANG_CACHE = ",".join(langs)
    except Exception:
        _OCR_LANG_CACHE = ""
    return tuple(x for x in _OCR_LANG_CACHE.split(",") if x)


def ocr_available() -> Tuple[bool, str]:
    exe = tesseract_path()
    if not exe:
        return False, "未安装 Tesseract（可选：安装后可在关闭视觉时读取屏幕文字）"
    langs = ocr_languages()
    if not langs:
        return False, "Tesseract 已安装但没有任何语言包"
    zh = [lang for lang in ("chi_sim", "chi_tra", "chi_sim_vert") if lang in langs]
    if not zh:
        return False, "Tesseract 缺少中文语言包（chi_sim）"
    return True, "Tesseract 可用（%s）" % ", ".join(zh + ["eng"] if "eng" in langs else zh)


def _lang_arg() -> str:
    langs = ocr_languages()
    chosen = []
    for lang in ("chi_sim", "chi_tra", "eng"):
        if lang in langs:
            chosen.append(lang)
    return "+".join(chosen) or "eng"


def image_to_text(data: bytes, mime: str = "image/png", timeout: float = 25.0,
                  max_chars: int = 4000) -> Tuple[bool, str]:
    """对截图字节做 OCR。返回 (是否成功, 文本或错误说明)。"""
    exe = tesseract_path()
    if not exe:
        return False, "未安装 Tesseract，无法离线识别屏幕文字"
    if not data:
        return False, "没有可识别的截图"
    if "svg" in (mime or ""):
        return False, "当前是占位帧，无法识别文字"
    suffix = ".png" if "png" in mime else ".jpg"
    fd, path = tempfile.mkstemp(prefix="fuyao-ocr-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        proc = run_cmd([exe, path, "stdout", "-l", _lang_arg(), "--psm", "6"],
                       timeout=timeout)
        if proc.returncode != 0:
            err = decode_process_output(proc.stderr).strip()[:200]
            return False, "Tesseract 识别失败：%s" % (err or "未知错误")
        text = decode_process_output(proc.stdout).strip()
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if len(text) > max_chars:
            text = text[:max_chars] + "\n…（已截断）"
        if not text:
            return True, ""
        return True, text
    except Exception as exc:
        return False, "OCR 异常：%s" % str(exc)[:200]
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
