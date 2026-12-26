#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把扶摇打包成可交付 ZIP，并在临时目录解压、跑测试与离线演示自检。

用法：
    python3 packaging/build_zip.py                # 打包 + 自检
    python3 packaging/build_zip.py --no-verify    # 只打包
    python3 packaging/build_zip.py --out-dir out  # 指定输出目录
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable, Tuple

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = "fuyao-cn"

EXCLUDE_DIRS = {
    ".git", "__pycache__", "dist", "out", ".venv", "venv",
    ".idea", ".vscode", ".v2c", ".video_agent", ".pytest_cache",
}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".zip", ".DS_Store", ".swp")
EXECUTABLES = {"start.sh", "start.command", "scripts/install.sh", "scripts/publish_github.sh"}
# 允许打包的“点目录”（CI / Issue 模板属于仓库的一部分，必须随包交付）
ALLOWED_DOT_DIRS = {".github"}
# GitHub 仓库必需文件：少一个都不算“可一键上传的完整仓库”
REQUIRED_FILES = (
    "README.md", "FEATURES.md", "LICENSE", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md",
    ".gitignore", ".gitattributes", "pyproject.toml",
    ".github/workflows/ci.yml", ".github/ISSUE_TEMPLATE/bug_report.yml",
    "docs/assets/console-light.png", "docs/assets/console-dark.png",
    "fuyao/__init__.py", "fuyao/web/index.html", "fuyao/web/app.js", "fuyao/web/style.css",
    "scripts/publish_github.sh", "packaging/build_zip.py",
)


def read_version() -> str:
    text = (ROOT / "fuyao" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("无法从 fuyao/__init__.py 读取版本号")
    return match.group(1)


def iter_files() -> Iterable[Tuple[Path, str]]:
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDE_DIRS and (not d.startswith(".") or d in ALLOWED_DOT_DIRS)
        )
        for name in sorted(filenames):
            if name == ".DS_Store" or name.endswith(EXCLUDE_SUFFIXES):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(ROOT).as_posix()
            if rel in ("config.json", "secrets.json", "tasks.jsonl"):
                continue
            yield path, rel


def build_zip(out_dir: Path, version: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / ("%s-v%s.zip" % (PACKAGE_DIR, version))
    files = list(iter_files())
    if not files:
        raise SystemExit("没有可打包的文件")
    present = {rel for _path, rel in files}
    missing = [rel for rel in REQUIRED_FILES if rel not in present]
    if missing:
        raise SystemExit("打包中止，缺少必需文件：%s" % ", ".join(missing))
    for path, rel in files:
        if rel.endswith(".zip") or rel.endswith(".pyc"):
            raise SystemExit("打包中止，发现不应入库的文件：%s" % rel)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path, rel in files:
            info = zipfile.ZipInfo.from_file(path, "%s/%s" % (PACKAGE_DIR, rel))
            mode = 0o755 if rel in EXECUTABLES else 0o644
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as fh:
                zf.writestr(info, fh.read())
    return out


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(cmd, cwd: Path, env: dict) -> None:
    printable = " ".join(str(c) for c in cmd)
    print("  $ %s" % printable)
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=300)
    output = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0:
        print(output)
        raise SystemExit("自检失败：%s（退出码 %d）" % (printable, proc.returncode))


def verify(zip_path: Path) -> None:
    print("\n[自检] 解压并运行…")
    with tempfile.TemporaryDirectory(prefix="fuyao-verify-") as tmp:
        base = Path(tmp) / PACKAGE_DIR
        with zipfile.ZipFile(zip_path) as zf:
            bad = zf.testzip()
            if bad:
                raise SystemExit("ZIP 校验失败：%s" % bad)
            names = zf.namelist()
            # zipfile.extractall 不还原 Unix 权限，这里直接查 ZIP 元数据
            if os.name != "nt":
                for exe in sorted(EXECUTABLES):
                    info = zf.getinfo("%s/%s" % (PACKAGE_DIR, exe))
                    if not ((info.external_attr >> 16) & 0o111):
                        raise SystemExit("压缩包内 %s 缺少可执行权限位" % exe)
            zf.extractall(tmp)
            if os.name != "nt":
                # 模拟 unzip 的行为还原权限位：否则解压后的 publish_github.sh
                # 在测试里不可执行，自检结果与用户真实解压结果不一致。
                for info in zf.infolist():
                    mode = (info.external_attr >> 16) & 0o777
                    target = Path(tmp) / info.filename
                    if mode and target.is_file():
                        os.chmod(target, mode)
        # 绝不把本机密钥/配置/日志打进包
        forbidden = [n for n in names if n.endswith(("/config.json", "/secrets.json", "/tasks.jsonl"))]
        if forbidden:
            raise SystemExit("压缩包包含运行数据：%s" % ", ".join(forbidden))
        if any("/__pycache__/" in n or n.endswith((".pyc", ".pyo")) for n in names):
            raise SystemExit("压缩包包含字节码缓存")
        if not (base / "fuyao" / "__init__.py").exists():
            raise SystemExit("压缩包结构不正确")
        required_in_zip = [n for n in REQUIRED_FILES
                           if ("%s/%s" % (PACKAGE_DIR, n)) not in names]
        if required_in_zip:
            raise SystemExit("压缩包缺少必需文件：%s" % ", ".join(required_in_zip))
        # 引流信息与完整介绍必须在包内
        readme = (base / "README.md").read_text(encoding="utf-8")
        features = (base / "FEATURES.md").read_text(encoding="utf-8")
        for label, text in (("README.md", readme), ("FEATURES.md", features)):
            if "jishangtech.com" not in text or "技赏科技JsTech" not in text:
                raise SystemExit("%s 缺少官网/公众号引流信息" % label)

        env = dict(os.environ)
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "FUYAO_HOME": str(Path(tmp) / "home"),
            "FUYAO_NO_KEYCHAIN": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        run([sys.executable, "-m", "fuyao", "--version"], base, env)
        run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], base, env)
        run([sys.executable, "-m", "fuyao", "demo"], base, env)
        # 前端语法（有 node 就查；没有则跳过，不阻塞交付）
        node = shutil.which("node")
        if node:
            run([node, "--check", "fuyao/web/app.js"], base, env)
        print("  自检通过：版本、测试、离线演示%s、必需文件与引流信息均正常。" % ("、前端语法" if node else ""))


def main() -> int:
    parser = argparse.ArgumentParser(description="打包扶摇并自检")
    parser.add_argument("--out-dir", default="dist", help="输出目录（默认 dist）")
    parser.add_argument("--no-verify", action="store_true", help="跳过解压自检")
    args = parser.parse_args()

    version = read_version()
    out_dir = (ROOT / args.out_dir).resolve()
    print("扶摇 FuYao v%s" % version)
    print("源目录：%s" % ROOT)
    print("输出目录：%s" % out_dir)

    zip_path = build_zip(out_dir, version)
    size = zip_path.stat().st_size
    digest = sha256(zip_path)
    print("\n已生成：%s" % zip_path)
    print("大小：%.1f KB" % (size / 1024.0))
    print("SHA-256：%s" % digest)

    sums = out_dir / "SHA256SUMS"
    with open(sums, "w", encoding="utf-8") as fh:
        fh.write("%s  %s\n" % (digest, zip_path.name))
    print("校验文件：%s" % sums)

    if not args.no_verify:
        verify(zip_path)

    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
