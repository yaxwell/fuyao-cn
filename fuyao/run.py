# -*- coding: utf-8 -*-
"""兼容旧入口：fuyao/run.py。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
