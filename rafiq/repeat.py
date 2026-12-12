"""حارس التكرار: نفس الخطوة مش بتتكرر أكتر من مرتين — منطق نقي."""
from __future__ import annotations

from typing import Dict

from .request import norm


class RepeatGuard:
    """يعدّ فشل كل خطوة (بالأداة + المعطيات)، وبعد الحد يمنع تكرارها."""

    def __init__(self, limit: int = 2) -> None:
        self.limit = max(1, int(limit))
        self._fails: Dict[str, int] = {}

    @staticmethod
    def sig(tool: str, args) -> str:
        try:
            import json

            blob = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
        except Exception:
            blob = str(args)
        blob = norm(blob)[:90]
        return f"{norm(tool)}|{blob}"

    def fails_of(self, sig: str) -> int:
        return int(self._fails.get(sig, 0))

    def blocked(self, sig: str) -> bool:
        return self.fails_of(sig) >= self.limit

    def fail(self, sig: str) -> bool:
        """يسجل فشل ويرجع True لو خلاص ممنوع نكرر نفس الخطوة."""
        count = self.fails_of(sig) + 1
        self._fails[sig] = count
        return count >= self.limit

    def ok(self, sig: str) -> None:
        self._fails.pop(sig, None)

    def reset(self) -> None:
        self._fails.clear()
