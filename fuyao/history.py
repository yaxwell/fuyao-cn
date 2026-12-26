# -*- coding: utf-8 -*-
"""任务历史：把每次运行的任务、模式、结果与动作序列存成本地 JSONL。

与 freefall / Skydive 的“可回看”体验对齐：
- 每次任务一行 JSON，含任务文本、模式、成功与否、步数、耗时、动作列表；
- 支持按关键字过滤、查看单条详情、导出为 JSON 文件；
- 默认写入 ~/.fuyao/tasks.jsonl，自动轮转，权限 0600，不记录密钥；
- 演示模式不落盘，避免污染真实历史。
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from .util import append_jsonl, fuyao_home, now_iso, read_jsonl, redact

MAX_ACTIONS_SAVED = 60


def tasks_path() -> str:
    return os.path.join(fuyao_home(), "tasks.jsonl")


def record_run(task: str, summary: str, mode: str, ok: bool, steps: int,
               elapsed: float, commands: Optional[List[Dict[str, Any]]] = None,
               run_id: str = "", error: str = "") -> Dict[str, Any]:
    """写一条任务历史，返回落盘的那条记录（也用于测试断言）。"""
    actions = []
    for item in (commands or [])[:MAX_ACTIONS_SAVED]:
        if not isinstance(item, dict):
            continue
        actions.append({
            "command": redact(str(item.get("command", "")), 200),
            "describe": redact(str(item.get("describe", "")), 160),
            "ok": bool(item.get("ok")),
            "status": str(item.get("status", "")),
            "risk": str(item.get("risk", "")),
        })
    entry = {
        "ts": now_iso(),
        "run_id": run_id,
        "task": redact(task, 300),
        "summary": redact(summary, 300),
        "mode": mode,
        "ok": bool(ok),
        "steps": int(steps or 0),
        "elapsed": round(float(elapsed or 0), 2),
        "actions": actions,
        "action_count": len(commands or []),
    }
    if error:
        entry["error"] = redact(error, 300)
    append_jsonl(tasks_path(), entry)
    return entry


def list_runs(limit: int = 60, keyword: str = "") -> List[Dict[str, Any]]:
    """最新的在前；keyword 同时匹配任务文本与总结。"""
    rows = read_jsonl(tasks_path(), max(limit * 4, limit))
    if keyword:
        needle = keyword.strip().lower()
        rows = [r for r in rows if needle in str(r.get("task", "")).lower()
                or needle in str(r.get("summary", "")).lower()]
    rows.reverse()
    return rows[:limit]


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    if not run_id:
        return None
    for row in reversed(read_jsonl(tasks_path(), 500)):
        if str(row.get("run_id", "")) == run_id:
            return row
    return None


def stats() -> Dict[str, Any]:
    rows = read_jsonl(tasks_path(), 500)
    total = len(rows)
    ok = sum(1 for r in rows if r.get("ok"))
    today = time.strftime("%Y-%m-%d")
    today_rows = [r for r in rows if str(r.get("ts", "")).startswith(today)]
    return {
        "total": total,
        "ok": ok,
        "failed": total - ok,
        "today": len(today_rows),
        "today_ok": sum(1 for r in today_rows if r.get("ok")),
        "avg_elapsed": round(
            sum(float(r.get("elapsed", 0) or 0) for r in rows) / total, 2) if total else 0,
    }


def export_runs(dest: str, limit: int = 500) -> str:
    """导出为带 BOM 的 UTF-8 JSON，Windows 记事本/Excel 打开不乱码。"""
    import json

    rows = read_jsonl(tasks_path(), limit)
    payload = {
        "product": "扶摇 FuYao",
        "exported_at": now_iso(),
        "count": len(rows),
        "tasks": rows,
    }
    folder = os.path.dirname(os.path.abspath(dest))
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(dest, "w", encoding="utf-8-sig") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return dest


def clear_runs() -> int:
    """清空历史，返回删除的条数。"""
    rows = read_jsonl(tasks_path(), 0)
    try:
        os.unlink(tasks_path())
    except OSError:
        pass
    return len(rows)
