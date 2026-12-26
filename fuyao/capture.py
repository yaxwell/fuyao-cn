# -*- coding: utf-8 -*-
"""屏幕捕捉：截图 → 缩放 → JPEG/PNG → Frame。

核心只依赖 Python 标准库与操作系统自带能力：
- macOS：系统自带 `screencapture` + `sips`，CoreGraphics 读取显示器几何；
- Windows：系统自带 PowerShell + System.Drawing（无需安装 Python 包）；
- Linux / 统信 UOS / 麒麟：`scrot`、ImageMagick `import` 或 `grim`（Wayland），
  可用 FUYAO_CAPTURE_CMD 指定国产桌面环境自带的截图命令。

若系统缺少截图能力，会返回一张带说明的占位帧，界面明确提示，而不是静默失败。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import io
import json
import os
import struct
import tempfile
import time
import zlib
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .types import DisplayInfo, Frame
from .util import decode_process_output, ensure_dir, is_wayland, platform_key, run_cmd

try:  # 可选：更精确的缩放/格式转换
    from PIL import Image  # type: ignore

    _HAVE_PILLOW = True
except Exception:  # pragma: no cover
    _HAVE_PILLOW = False


@dataclass
class CaptureConfig:
    display: int = 0
    max_edge: int = 1280
    quality: int = 82
    format: str = "jpeg"
    region: str = ""          # "x,y,w,h"（截图像素）；空表示整屏
    store_screenshots: bool = False
    keep_shots: int = 40


@dataclass
class RawCapture:
    data: bytes
    mime: str
    width: int
    height: int
    origin_x: float = 0.0
    origin_y: float = 0.0
    width_pt: float = 0.0
    height_pt: float = 0.0
    scale: float = 1.0


# 变化检测：32×32 灰度缩略图，单像素差 > 14 视为变化，变化占比 < 0.2% 判为未变化。
_THUMB_SIDE = 32
_PIXEL_DELTA = 14
_CHANGE_THRESHOLD = 0.002


class Capturer:
    def __init__(self, config: CaptureConfig) -> None:
        self.config = config
        self._seq = 0
        self._prev_data: Optional[bytes] = None
        self._prev_mime = "image/jpeg"
        self._prev_thumb: Optional[bytes] = None
        self._backend = self._pick_backend()
        self._displays = self._discover_displays()

    # ------------------------------------------------------------------ public

    @property
    def displays(self) -> List[DisplayInfo]:
        return list(self._displays)

    @property
    def backend_name(self) -> str:
        return self._backend

    def capture(self, force: bool = True) -> Frame:
        """截取一帧。

        force=False 时开启变化检测（对应 freefall 的 change-gated capture）：
        把画面降采样成 32×32 灰度指纹，与上一帧比较；变化像素占比低于
        阈值就复用上一帧并标记 changed=False，主循环据此跳过模型调用。
        无法解码图像时退回整帧字节比较，绝不误报“有变化”。
        """
        raw = self._grab()
        if raw is None:
            return self._placeholder("无法截图：请检查屏幕录制权限或安装截图工具")
        data, mime, width, height, display = self._normalize(raw)
        pre_w, pre_h = width, height
        region = _parse_region(self.config.region, pre_w, pre_h) if _HAVE_PILLOW else None
        data, mime, width, height = self._apply_format(data, mime, width, height)
        if region and display is not None and (width != pre_w or height != pre_h):
            # 区域截图：把显示器的逻辑几何收窄到裁剪区，坐标换算才正确
            rx, ry, rw, rh = region
            sx = display.width_pt / float(pre_w)
            sy = display.height_pt / float(pre_h)
            display = DisplayInfo(
                index=display.index, name=display.name,
                origin_x=display.origin_x + rx * sx, origin_y=display.origin_y + ry * sy,
                width_pt=rw * sx, height_pt=rh * sy,
                width_px=width, height_px=height, scale=display.scale,
                is_main=display.is_main,
            )
        frame = Frame(
            data=data,
            mime=mime,
            width=width,
            height=height,
            ts=time.time(),
            seq=self._next_seq(),
            display=display,
            label=self._display_label() + (" · 区域 %d,%d %dx%d" % region if region else ""),
        )
        frame.meta["region"] = region
        frame.changed = True
        frame.diff = 1.0
        prev_data = self._prev_data
        prev_thumb = self._prev_thumb
        thumb = _thumb(frame.data, frame.mime)
        if not force and prev_data is not None:
            if frame.data == prev_data:
                diff = 0.0
            elif (prev_thumb is not None and thumb is not None
                  and len(prev_thumb) == len(thumb)
                  and not _blank(prev_thumb) and not _blank(thumb)
                  and _have_decoder(self._prev_mime) and _have_decoder(frame.mime)):
                moved = sum(1 for a, b in zip(prev_thumb, thumb) if abs(a - b) > _PIXEL_DELTA)
                diff = moved / float(len(thumb))
            else:
                # 无法可靠视觉比较（无解码器 / 纯色画面 / 尺寸变化）时按“有变化”处理，
                # 宁可不省一次调用，也绝不漏掉锁屏、弹窗这类像素少但意义大的变化。
                diff = 1.0
            frame.diff = round(diff, 4)
            if diff < _CHANGE_THRESHOLD:
                frame.changed = False
                frame.data = prev_data
                frame.mime = self._prev_mime
                frame.meta["unchanged"] = True
        self._prev_data = frame.data
        self._prev_mime = frame.mime
        self._prev_thumb = thumb if frame.changed else prev_thumb
        if self.config.store_screenshots and frame.changed:
            self._store(frame)
        return frame

    def _store(self, frame: Frame) -> None:
        """privacy.store_screenshots 开启时才落盘；按数量轮转，权限 0600。"""
        try:
            from .util import fuyao_home

            folder = ensure_dir(os.path.join(fuyao_home(), "cache", "shots"))
            ext = "svg" if "svg" in frame.mime else ("png" if "png" in frame.mime else "jpg")
            name = time.strftime("%Y%m%d-%H%M%S") + "-%04d.%s" % (frame.seq, ext)
            path = os.path.join(folder, name)
            with open(path, "wb") as fh:
                fh.write(frame.data)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            keep = max(5, min(500, int(self.config.keep_shots or 40)))
            shots = sorted(
                (os.path.join(folder, n) for n in os.listdir(folder) if not n.startswith(".")),
                key=os.path.getmtime,
            )
            for old in shots[:-keep]:
                try:
                    os.unlink(old)
                except OSError:
                    pass
            frame.meta["saved_to"] = path
        except Exception:
            pass

    # ---------------------------------------------------------------- backend

    def _pick_backend(self) -> str:
        key = platform_key()
        if key == "macos":
            return "screencapture"
        if key == "windows":
            return "powershell"
        if os.environ.get("FUYAO_CAPTURE_CMD"):
            return "custom"
        if is_wayland() and _which("grim"):
            return "grim"
        if _which("scrot"):
            return "scrot"
        if _which("import"):
            return "imagemagick"
        if _which("gnome-screenshot"):
            return "gnome-screenshot"
        return "dummy"

    def _grab(self) -> Optional[RawCapture]:
        try:
            if self._backend == "screencapture":
                return self._grab_macos()
            if self._backend == "powershell":
                return self._grab_windows()
            if self._backend == "custom":
                return self._grab_custom()
            if self._backend == "grim":
                return self._grab_grim()
            if self._backend == "scrot":
                return self._grab_scrot()
            if self._backend == "imagemagick":
                return self._grab_import()
            if self._backend == "gnome-screenshot":
                return self._grab_gnome()
        except Exception:
            return None
        return None

    # ---------------------------------------------------------------- macOS

    def _grab_macos(self) -> Optional[RawCapture]:
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".jpg")
        os.close(fd)
        try:
            args = ["screencapture", "-x", "-t", "jpg"]
            target = self._selected_display()
            if target is not None and target.index > 0:
                args.append("-D%d" % (target.index + 1))
            elif len(self._displays) <= 1:
                args.append("-m")  # 只抓主显示器
            args.append(path)
            proc = run_cmd(args, timeout=15)
            if proc.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) < 100:
                return None
            with open(path, "rb") as fh:
                data = fh.read()
            data, width, height = self._resize_bytes(data, "image/jpeg", self.config.max_edge)
            display = target or self._main_display()
            return RawCapture(
                data=data,
                mime="image/jpeg",
                width=width,
                height=height,
                origin_x=display.origin_x,
                origin_y=display.origin_y,
                width_pt=display.width_pt,
                height_pt=display.height_pt,
                scale=display.scale,
            )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _selected_display(self) -> Optional[DisplayInfo]:
        want = max(0, int(self.config.display or 0))
        for d in self._displays:
            if d.index == want:
                return d
        return None

    def _discover_displays(self) -> List[DisplayInfo]:
        if platform_key() == "macos":
            return self._displays_macos()
        if platform_key() == "windows":
            return self._displays_windows()
        return self._displays_linux()

    def _displays_macos(self) -> List[DisplayInfo]:
        displays: List[DisplayInfo] = []
        try:
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

            class CGPoint(ctypes.Structure):
                _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

            class CGSize(ctypes.Structure):
                _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]

            class CGRect(ctypes.Structure):
                _fields_ = [("origin", CGPoint), ("size", CGSize)]

            cg.CGMainDisplayID.restype = ctypes.c_uint32
            cg.CGGetActiveDisplayList.argtypes = [
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32),
            ]
            cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
            cg.CGDisplayBounds.restype = CGRect
            cg.CGDisplayPixelsWide.argtypes = [ctypes.c_uint32]
            cg.CGDisplayPixelsWide.restype = ctypes.c_size_t
            cg.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
            cg.CGDisplayPixelsHigh.restype = ctypes.c_size_t

            max_displays = 16
            ids = (ctypes.c_uint32 * max_displays)()
            count = ctypes.c_uint32(0)
            main_id = cg.CGMainDisplayID()
            if cg.CGGetActiveDisplayList(max_displays, ids, ctypes.byref(count)) == 0:
                for i in range(count.value):
                    did = ids[i]
                    rect = cg.CGDisplayBounds(did)
                    pw = int(cg.CGDisplayPixelsWide(did))
                    ph = int(cg.CGDisplayPixelsHigh(did))
                    wpt = rect.size.width or float(pw)
                    hpt = rect.size.height or float(ph)
                    scale = (pw / wpt) if wpt else 1.0
                    displays.append(
                        DisplayInfo(
                            index=i,
                            name="显示器 %d" % (i + 1),
                            origin_x=rect.origin.x,
                            origin_y=rect.origin.y,
                            width_pt=wpt,
                            height_pt=hpt,
                            width_px=pw,
                            height_px=ph,
                            scale=scale,
                            is_main=(did == main_id),
                        )
                    )
        except Exception:
            pass
        if not displays:
            displays.append(
                DisplayInfo(
                    index=0,
                    name="主显示器",
                    origin_x=0,
                    origin_y=0,
                    width_pt=1920,
                    height_pt=1080,
                    width_px=1920,
                    height_px=1080,
                    scale=1.0,
                    is_main=True,
                )
            )
        return displays

    # ---------------------------------------------------------------- Windows

    def _grab_windows(self) -> Optional[RawCapture]:
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "win_capture.ps1")
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".jpg")
        os.close(fd)
        try:
            args = [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
                "-OutPath",
                path,
                "-MaxEdge",
                str(self.config.max_edge),
                "-Quality",
                str(self.config.quality),
            ]
            proc = run_cmd(args, timeout=25)
            if proc.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) < 100:
                return None
            try:
                meta = json.loads(decode_process_output(proc.stdout).strip() or "{}")
            except ValueError:
                meta = {}
            with open(path, "rb") as fh:
                data = fh.read()
            width = int(meta.get("width") or 0)
            height = int(meta.get("height") or 0)
            if not width or not height:
                width, height = self._image_size(data, "image/jpeg")
            display = self._main_display()
            return RawCapture(
                data=data,
                mime="image/jpeg",
                width=width,
                height=height,
                origin_x=float(meta.get("x") or display.origin_x),
                origin_y=float(meta.get("y") or display.origin_y),
                width_pt=float(meta.get("w") or display.width_pt),
                height_pt=float(meta.get("h") or display.height_pt),
                scale=1.0,
            )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _displays_windows(self) -> List[DisplayInfo]:
        # 用 PowerShell 枚举所有显示器（含副屏/扩展屏），避免只认主屏
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$i=0;"
            "foreach($s in [System.Windows.Forms.Screen]::AllScreens){"
            "$b=$s.Bounds;"
            "Write-Output (\"{0}|{1}|{2},{3},{4},{5}\" -f $i,$s.DeviceName,$b.X,$b.Y,$b.Width,$b.Height);"
            "$i++}"
        )
        try:
            proc = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=15)
            rows: List[DisplayInfo] = []
            for line in decode_process_output(proc.stdout).splitlines():
                line = line.strip()
                if not line or "|" not in line:
                    continue
                idx_text, name, geom = line.split("|", 2)
                parts = geom.split(",")
                if len(parts) != 4:
                    continue
                x, y, w, h = [int(float(p)) for p in parts]
                rows.append(DisplayInfo(
                    index=int(idx_text or len(rows)), name=name or ("显示器 %d" % (len(rows) + 1)),
                    origin_x=float(x), origin_y=float(y),
                    width_pt=float(w), height_pt=float(h), width_px=w, height_px=h,
                    scale=1.0, is_main=(len(rows) == 0),
                ))
            if rows:
                return rows
        except Exception:
            pass
        return [DisplayInfo(index=0, name="主显示器", width_pt=1920, height_pt=1080,
                            width_px=1920, height_px=1080, scale=1.0, is_main=True)]

    # ---------------------------------------------------------------- Linux

    def _grab_custom(self) -> Optional[RawCapture]:
        cmd = os.environ.get("FUYAO_CAPTURE_CMD", "").strip()
        if not cmd:
            return None
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".png")
        os.close(fd)
        try:
            # 支持 {out} 占位符
            args = cmd.replace("{out}", path).split()
            if "{out}" not in cmd:
                args.append(path)
            proc = run_cmd(args, timeout=20)
            if proc.returncode != 0 or not os.path.exists(path):
                return None
            return self._file_capture(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _grab_grim(self) -> Optional[RawCapture]:
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".png")
        os.close(fd)
        try:
            proc = run_cmd(["grim", "-t", "png", path], timeout=20)
            if proc.returncode != 0 or not os.path.exists(path):
                return None
            return self._file_capture(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _grab_scrot(self) -> Optional[RawCapture]:
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".png")
        os.close(fd)
        try:
            proc = run_cmd(["scrot", "-o", "-q", str(self.config.quality), path], timeout=20)
            if proc.returncode != 0 or not os.path.exists(path):
                return None
            return self._file_capture(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _grab_import(self) -> Optional[RawCapture]:
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".png")
        os.close(fd)
        try:
            proc = run_cmd(["import", "-window", "root", path], timeout=20)
            if proc.returncode != 0 or not os.path.exists(path):
                return None
            return self._file_capture(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _grab_gnome(self) -> Optional[RawCapture]:
        fd, path = tempfile.mkstemp(prefix="fuyao-cap-", suffix=".png")
        os.close(fd)
        try:
            proc = run_cmd(["gnome-screenshot", "-f", path], timeout=20)
            if proc.returncode != 0 or not os.path.exists(path):
                return None
            return self._file_capture(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _file_capture(self, path: str) -> Optional[RawCapture]:
        with open(path, "rb") as fh:
            data = fh.read()
        mime = "image/png"
        width, height = self._image_size(data, mime)
        data, width, height = self._resize_bytes(data, mime, self.config.max_edge)
        display = self._main_display()
        return RawCapture(
            data=data, mime=mime, width=width, height=height,
            origin_x=display.origin_x, origin_y=display.origin_y,
            width_pt=display.width_pt, height_pt=display.height_pt, scale=display.scale,
        )

    def _displays_linux(self) -> List[DisplayInfo]:
        w, h = 1920, 1080
        try:
            proc = run_cmd(["xdpyinfo"], timeout=8)
            for line in decode_process_output(proc.stdout).splitlines():
                line = line.strip()
                if line.startswith("dimensions:"):
                    parts = line.split()[1].split("x")
                    w, h = int(parts[0]), int(parts[1])
                    break
        except Exception:
            pass
        return [DisplayInfo(index=0, name="主显示器", width_pt=float(w), height_pt=float(h),
                            width_px=w, height_px=h, scale=1.0, is_main=True)]

    # ---------------------------------------------------------------- 图像处理

    def _normalize(self, raw: RawCapture) -> Tuple[bytes, str, int, int, Optional[DisplayInfo]]:
        display = DisplayInfo(
            index=self.config.display,
            name="显示器 %d" % (self.config.display + 1),
            origin_x=raw.origin_x,
            origin_y=raw.origin_y,
            width_pt=raw.width_pt,
            height_pt=raw.height_pt,
            width_px=max(raw.width, int(raw.width_pt * raw.scale)),
            height_px=max(raw.height, int(raw.height_pt * raw.scale)),
            scale=raw.scale,
            is_main=(self.config.display == 0),
        )
        return raw.data, raw.mime, raw.width, raw.height, display

    def _apply_format(self, data: bytes, mime: str, width: int, height: int
                      ) -> Tuple[bytes, str, int, int]:
        """按 capture.format / capture.region 产出模型看到的帧。

        - region="x,y,w,h"：裁剪截图内的一块（坐标是截图缩放后的像素）。
          没有可用的图像库时只做安全检查并保持整屏，不编造数据。
        - format="png"：保留无损 PNG（字更清楚，适合小字与中文界面）。
        - format="jpeg"（默认）：保持现有 JPEG 输出，体积小。
        - format="webp"：需要 Pillow；没有时回退 JPEG 并说明。
        """
        if _HAVE_PILLOW:
            from PIL import Image

            try:
                im = Image.open(io.BytesIO(data))
                im.load()
            except Exception:
                return data, mime, width, height
            changed = False
            region = _parse_region(self.config.region, im.width, im.height)
            if region:
                x, y, w, h = region
                im = im.crop((x, y, x + w, y + h))
                changed = True
            fmt = (self.config.format or "jpeg").lower()
            if fmt in ("jpeg", "jpg"):
                out = io.BytesIO()
                im.convert("RGB").save(out, format="JPEG", quality=self.config.quality,
                                       optimize=True)
                return out.getvalue(), "image/jpeg", im.width, im.height
            if fmt == "png":
                out = io.BytesIO()
                im.save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png", im.width, im.height
            if fmt == "webp":
                out = io.BytesIO()
                im.convert("RGB").save(out, format="WEBP", quality=self.config.quality)
                return out.getvalue(), "image/webp", im.width, im.height
            if changed:
                out = io.BytesIO()
                im.save(out, format="PNG")
                return out.getvalue(), "image/png", im.width, im.height
            return data, mime, width, height
        # 无 Pillow：PNG 直出；JPEG 保持原样。region 仅在整图时安全忽略。
        fmt = (self.config.format or "jpeg").lower()
        if fmt == "png" and mime != "image/png":
            # macOS / Windows 截出来的是 JPEG，没有 Pillow 时用系统工具转 PNG
            converted = self._convert_png(data)
            if converted:
                w, h = self._image_size(converted, "image/png")
                return converted, "image/png", w or width, h or height
        return data, mime, width, height

    def _convert_png(self, data: bytes) -> Optional[bytes]:
        key = platform_key()
        if key == "macos" and _which("sips"):
            fd, src = tempfile.mkstemp(prefix="fuyao-fmt-", suffix=".img")
            os.close(fd)
            fd, dst = tempfile.mkstemp(prefix="fuyao-fmt-", suffix=".png")
            os.close(fd)
            try:
                with open(src, "wb") as fh:
                    fh.write(data)
                proc = run_cmd(["sips", "-s", "format", "png", src, "--out", dst], timeout=20)
                if proc.returncode == 0 and os.path.exists(dst):
                    with open(dst, "rb") as fh:
                        return fh.read()
            finally:
                for p in (src, dst):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
        if _which("convert"):
            fd, src = tempfile.mkstemp(prefix="fuyao-fmt-", suffix=".img")
            os.close(fd)
            fd, dst = tempfile.mkstemp(prefix="fuyao-fmt-", suffix=".png")
            os.close(fd)
            try:
                with open(src, "wb") as fh:
                    fh.write(data)
                proc = run_cmd(["convert", src, "PNG:" + dst], timeout=20)
                if proc.returncode == 0 and os.path.exists(dst):
                    with open(dst, "rb") as fh:
                        return fh.read()
            finally:
                for p in (src, dst):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
        return None

    def _resize_bytes(self, data: bytes, mime: str, max_edge: int) -> Tuple[bytes, int, int]:
        width, height = self._image_size(data, mime)
        if not width or not height or max(width, height) <= max_edge:
            return data, width or 1, height or 1
        fmt = (self.config.format or "jpeg").lower()
        if _HAVE_PILLOW:
            from PIL import Image

            im = Image.open(io.BytesIO(data)).convert("RGB")
            im.thumbnail((max_edge, max_edge), Image.LANCZOS)
            buf = io.BytesIO()
            if fmt == "png":
                im.save(buf, format="PNG", optimize=True)
            elif fmt == "webp":
                im.save(buf, format="WEBP", quality=self.config.quality)
            else:
                im.save(buf, format="JPEG", quality=self.config.quality, optimize=True)
            return buf.getvalue(), im.width, im.height
        if platform_key() == "macos" and _which("sips"):
            fd, src = tempfile.mkstemp(prefix="fuyao-rs-", suffix=".img")
            os.close(fd)
            fd, dst = tempfile.mkstemp(prefix="fuyao-rs-", suffix=".jpg")
            os.close(fd)
            try:
                with open(src, "wb") as fh:
                    fh.write(data)
                proc = run_cmd(
                    ["sips", "-Z", str(max_edge), "-s", "format", "jpeg",
                     "-s", "formatOptions", str(self.config.quality), src, "--out", dst],
                    timeout=20,
                )
                if proc.returncode == 0 and os.path.exists(dst):
                    with open(dst, "rb") as fh:
                        out = fh.read()
                    w, h = self._image_size(out, "image/jpeg")
                    return out, w, h
            finally:
                for p in (src, dst):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
        if _which("convert"):
            fd, src = tempfile.mkstemp(prefix="fuyao-rs-", suffix=".img")
            os.close(fd)
            fd, dst = tempfile.mkstemp(prefix="fuyao-rs-", suffix=".jpg")
            os.close(fd)
            try:
                with open(src, "wb") as fh:
                    fh.write(data)
                proc = run_cmd(
                    ["convert", src, "-resize", "%dx%d>" % (max_edge, max_edge),
                     "-quality", str(self.config.quality), dst],
                    timeout=20,
                )
                if proc.returncode == 0 and os.path.exists(dst):
                    with open(dst, "rb") as fh:
                        out = fh.read()
                    w, h = self._image_size(out, "image/jpeg")
                    return out, w, h
            finally:
                for p in (src, dst):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
        return data, width, height

    @staticmethod
    def _image_size(data: bytes, mime: str) -> Tuple[int, int]:
        if _HAVE_PILLOW:
            try:
                from PIL import Image

                with Image.open(io.BytesIO(data)) as im:
                    return im.width, im.height
            except Exception:
                pass
        # 解析 PNG / JPEG 头，避免依赖 Pillow
        try:
            if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
                return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
            if data[:2] == b"\xff\xd8":
                i = 2
                while i + 9 < len(data):
                    if data[i] != 0xFF:
                        i += 1
                        continue
                    marker = data[i + 1]
                    if marker in (0xC0, 0xC1, 0xC2):
                        h = int.from_bytes(data[i + 5:i + 7], "big")
                        w = int.from_bytes(data[i + 7:i + 9], "big")
                        return w, h
                    if marker in (0xD8, 0xD9):
                        i += 2
                        continue
                    seg_len = int.from_bytes(data[i + 2:i + 4], "big")
                    i += 2 + seg_len
        except Exception:
            pass
        return 0, 0

    # ---------------------------------------------------------------- 占位帧

    def _placeholder(self, reason: str) -> Frame:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'
            '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0" stop-color="#f5f3ec"/><stop offset="1" stop-color="#e8f0ec"/>'
            "</linearGradient></defs>"
            '<rect width="1280" height="720" fill="url(#g)"/>'
            '<circle cx="640" cy="300" r="64" fill="none" stroke="#0f766e" stroke-width="6" opacity="0.35"/>'
            '<path d="M610 330 L640 270 L670 330 Z" fill="#0f766e" opacity="0.5"/>'
            '<text x="640" y="430" text-anchor="middle" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="34" fill="#334155">暂时看不到屏幕</text>'
            '<text x="640" y="480" text-anchor="middle" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="22" fill="#64748b">%s</text>'
            '<text x="640" y="540" text-anchor="middle" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="18" fill="#94a3b8">可在“设置 → 权限自检”查看解决办法</text>'
            "</svg>"
        ) % _xml_escape(reason)
        self._seq += 1
        return Frame(
            data=svg.encode("utf-8"),
            mime="image/svg+xml",
            width=1280,
            height=720,
            ts=time.time(),
            seq=self._seq,
            display=self._main_display(),
            label=reason,
            meta={"dummy": True, "reason": reason},
        )

    def _main_display(self) -> DisplayInfo:
        for d in self._displays:
            if d.is_main:
                return d
        return self._displays[0]

    def _display_label(self) -> str:
        main = self._main_display()
        return "主屏幕" if len(self._displays) <= 1 else "屏幕 %d（%s）" % (main.index + 1, main.name)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq


def _which(name: str) -> Optional[str]:
    from .util import which

    return which(name)


def _parse_region(region: str, width: int, height: int) -> Optional[Tuple[int, int, int, int]]:
    """解析 "x,y,w,h"，越界自动裁剪；非法或过小返回 None。"""
    text = (region or "").strip()
    if not text:
        return None
    parts = [p for p in text.replace("，", ",").replace(" ", ",").split(",") if p]
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = [int(float(p)) for p in parts]
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    x = max(0, min(width - 1, x))
    y = max(0, min(height - 1, y))
    w = max(0, min(width - x, w))
    h = max(0, min(height - y, h))
    if w < 16 or h < 16:
        return None
    return x, y, w, h


def _thumb(data: bytes, mime: str) -> Optional[bytes]:
    """把一帧压成 32×32 灰度缩略图，用于变化检测。

    有 Pillow 时直接缩放；没有时解码 PNG（纯 zlib）再最近邻采样。
    JPEG 在无 Pillow 环境下无法解码，返回 None（调用方按“有变化”处理）。
    """
    if _HAVE_PILLOW:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                im = im.convert("L").resize((_THUMB_SIDE, _THUMB_SIDE), Image.BILINEAR)
                return im.tobytes()
        except Exception:
            return None
    if "png" not in mime and not data.startswith(b"\x89PNG"):
        return None
    pixels = _decode_png_gray(data, _THUMB_SIDE)
    return pixels


def _decode_png_gray(data: bytes, side: int) -> Optional[bytes]:
    """最小 PNG 解码器：支持 8 位 RGB/RGBA/灰度，非隔行；输出 side×side 灰度。"""
    try:
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos = 8
        width = height = bit_depth = color_type = interlace = 0
        idat = bytearray()
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            kind = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + length]
            pos += 12 + length
            if kind == b"IHDR":
                width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
                    ">IIBBBBB", body[:13])
            elif kind == b"IDAT":
                idat += body
            elif kind == b"IEND":
                break
        if not width or not height or bit_depth != 8 or interlace != 0:
            return None
        channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
        if channels is None:
            return None
        raw = zlib.decompress(bytes(idat))
        stride = width * channels
        prev = bytearray(stride)
        # 只保留采样到的行，逐行做 PNG 反滤波
        out = bytearray(side * side)
        sample_x = [min(width - 1, int((i + 0.5) * width / side)) for i in range(side)]
        sample_y = [min(height - 1, int((j + 0.5) * height / side)) for j in range(side)]
        need_rows = set(sample_y)
        offset = 0
        row_values: dict = {}
        for y in range(height):
            if offset + 1 + stride > len(raw):
                break
            ftype = raw[offset]
            line = bytearray(raw[offset + 1:offset + 1 + stride])
            offset += 1 + stride
            _unfilter(line, prev, ftype, channels)
            prev = line
            if y in need_rows:
                vals = []
                for x in sample_x:
                    base = x * channels
                    if channels >= 3:
                        r, g, b = line[base], line[base + 1], line[base + 2]
                        vals.append((r * 299 + g * 587 + b * 114) // 1000)
                    else:
                        vals.append(line[base])
                row_values[y] = vals
        if len(row_values) != side:
            return None
        for j, y in enumerate(sample_y):
            out[j * side:(j + 1) * side] = bytes(row_values[y])
        return bytes(out)
    except Exception:
        return None


def _unfilter(line: bytearray, prev: bytearray, ftype: int, bpp: int) -> None:
    n = len(line)
    if ftype == 0:
        return
    if ftype == 1:
        for i in range(bpp, n):
            line[i] = (line[i] + line[i - bpp]) & 0xFF
    elif ftype == 2:
        for i in range(n):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif ftype == 3:
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif ftype == 4:
        for i in range(n):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            line[i] = (line[i] + pr) & 0xFF


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _blank(thumb: bytes) -> bool:
    """缩略图是否几乎纯色（方差极小）。纯色画面相邻帧靠缩略图分不出差异。"""
    if not thumb:
        return True
    lo, hi = min(thumb), max(thumb)
    return (hi - lo) < 6


def _have_decoder(mime: str) -> bool:
    """当前环境能否把这种图像解成像素（决定变化检测是否可信）。"""
    if _HAVE_PILLOW:
        return True
    return "png" in (mime or "")


def _xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
