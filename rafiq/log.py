"""سجل الحركات: كل أداة اتنفذت تتكتب في ملف JSONL وفي الذاكرة."""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import List

from . import config


class ActionLog:
    def __init__(self) -> None:
        self._items: List[dict] = []
        self._lock = threading.Lock()
        config.ensure_dirs()

    def add(self, tool: str, args: dict, status: str, detail: str = "") -> dict:
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tool": tool,
            "args": args,
            "status": status,  # ok | error | denied | stopped
            "detail": detail,
        }
        with self._lock:
            self._items.append(entry)
            try:
                path = config.LOG_DIR / f"actions-{datetime.now():%Y-%m-%d}.jsonl"
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception:
                pass
        return entry

    def items(self) -> List[dict]:
        with self._lock:
            return list(self._items)

    def recent(self, n: int = 80) -> List[dict]:
        """آخر n حركة من ملفات السجل على القرص (مش بس الجلسة الحالية)."""
        rows: List[dict] = []
        try:
            files = sorted(config.LOG_DIR.glob("actions-*.jsonl"))
        except Exception:
            files = []
        for path in files[-7:]:
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            except Exception:
                continue
        if not rows:
            return self.items()[-n:]
        return rows[-n:]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
