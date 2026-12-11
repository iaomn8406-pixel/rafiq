"""سجل تشخيص: آخر 20 طلب للموديل بحالة الرد ونوع الخطأ وأول 200 حرف."""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import List

from . import config

MAX_ENTRIES = 20
SNIPPET = 200


class DiagLog:
    def __init__(self, path: Path | None = None, max_entries: int = MAX_ENTRIES) -> None:
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._path = Path(path) if path else (config.APP_DIR / "diagnostics.jsonl")
        self._items: List[dict] = self._load()

    def _load(self) -> List[dict]:
        try:
            if self._path.exists():
                rows = []
                for line in self._path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
                return rows[-self.max_entries :]
        except Exception:
            pass
        return []

    def add(self, status=None, kind="ok", snippet="", model="", step=0, note="") -> dict:
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "model": model,
            "step": step,
            "status": status,
            "kind": kind,
            "snippet": (snippet or "")[:SNIPPET].replace("\n", " "),
            "note": (note or "")[:SNIPPET],
        }
        with self._lock:
            self._items.append(entry)
            self._items = self._items[-self.max_entries :]
            try:
                config.ensure_dirs()
                self._path.write_text(
                    "\n".join(json.dumps(e, ensure_ascii=False) for e in self._items) + "\n",
                    encoding="utf-8",
                )
            except Exception:
                pass
        return entry

    def tail(self) -> List[dict]:
        with self._lock:
            return list(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items = []
            try:
                self._path.write_text("", encoding="utf-8")
            except Exception:
                pass
