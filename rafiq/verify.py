"""تأكيد إن الحركة عملت حاجة فعلاً على ويندوز: النوافذ، الشاشة، وخانة الكتابة.

كل دالة بترجع None لو مش قادرة تتأكد — وساعتها الأداة بتقول «مش متأكد» مش «تم».
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from typing import List, Optional, Sequence, Tuple

from .request import bare, norm


def _is_windows() -> bool:
    return os.name == "nt"


# ------------------------------ منطق نقي ------------------------------

def signature(titles: Sequence[str], active: str = "") -> str:
    """بصمة بسيطة للي مفتوح: النافذة النشطة + كل العناوين (مرتبة)."""
    rows = [norm(t) for t in titles if str(t or "").strip()]
    rows.sort()
    return norm(active) + "||" + "|".join(rows)


def changed(before: Optional[str], after: Optional[str]) -> bool:
    """الشاشة/النوافذ اتغيرت فعلاً؟ لو مفيش بصمة قبل أو بعد يبقى مش متأكدين."""
    if before is None or after is None:
        return False
    return before != after


def matches(query: str, title: str) -> bool:
    """عنوان النافذة ده بيخص البرنامج المطلوب؟"""
    q = bare(query)
    t = bare(title)
    if not q or not t:
        return False
    if q == t:
        return True
    if q in t:
        return True
    q_words = [w for w in q.split() if len(w) > 2]
    if q_words and all(w in t for w in q_words):
        return True
    return False


def best_window(query: str, windows: Sequence[Tuple[int, str]]) -> Optional[Tuple[int, str]]:
    """أقرب نافذة للاسم المطلوب من قايمة (hwnd, title)."""
    best = None
    best_len = 0
    for hwnd, title in windows:
        if matches(query, title):
            size = len(norm(title))
            if best is None or size > best_len:
                best, best_len = (hwnd, title), size
    return best


# ------------------------------ ويندوز ------------------------------

def window_titles() -> List[Tuple[int, str]]:
    """كل النوافذ الظاهرة: (hwnd, title)."""
    if not _is_windows():
        return []
    try:  # pragma: no cover - Windows only
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        out: List[Tuple[int, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if title:
                        out.append((int(hwnd), title))
            return True

        user32.EnumWindows(_cb, 0)
        return out
    except Exception:
        return []


def active_window() -> Optional[Tuple[int, str]]:
    if not _is_windows():
        return None
    try:  # pragma: no cover - Windows only
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return hwnd, buf.value.strip()
    except Exception:
        return None


def find_window(query: str, timeout: float = 0.0) -> Optional[Tuple[int, str]]:
    """يدور على نافذة بالاسم، ويستنى لحد timeout لو لزم."""
    deadline = time.time() + max(0.0, float(timeout))
    while True:
        found = best_window(query, window_titles())
        if found or time.time() >= deadline:
            return found
        time.sleep(0.1)


def focused_text() -> Optional[str]:
    """نص خانة الكتابة اللي عليها المؤشر دلوقتي (None لو مش قادرين نقراه)."""
    if not _is_windows():
        return None
    try:  # pragma: no cover - Windows only
        import ctypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        tid = int(user32.GetWindowThreadProcessId(hwnd, None))
        cur = int(kernel32.GetCurrentThreadId())
        attached = False
        if tid and tid != cur:
            attached = bool(user32.AttachThreadInput(cur, tid, True))
        try:
            focus = int(user32.GetFocus() or 0)
        finally:
            if attached:
                user32.AttachThreadInput(cur, tid, False)
        for target in (focus, hwnd):
            if not target:
                continue
            buf = ctypes.create_unicode_buffer(2048)
            got = user32.SendMessageW(target, 0x000D, 2048, buf)  # WM_GETTEXT
            if got and buf.value.strip():
                return buf.value
            length = user32.GetWindowTextLengthW(target)
            if length > 0:
                buf2 = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(target, buf2, length + 1)
                if buf2.value.strip():
                    return buf2.value
        return None
    except Exception:
        return None


def close_window(hwnd: int) -> bool:
    if not _is_windows():
        return False
    try:  # pragma: no cover - Windows only
        import ctypes

        return bool(ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0))  # WM_CLOSE
    except Exception:
        return False


def screen_signature() -> Optional[str]:
    """بصمة خشنة لصورة الشاشة (32×32 رمادي) — للمقارنة قبل/بعد."""
    if not _is_windows():
        return None
    try:  # pragma: no cover - Windows only
        from PIL import ImageGrab

        img = ImageGrab.grab().convert("L").resize((32, 32))
        return hashlib.md5(img.tobytes()).hexdigest()
    except Exception:
        return None


def text_contains(haystack: Optional[str], needle: str) -> bool:
    """النص المطلوب وصل فعلاً؟"""
    if not haystack or not str(needle or "").strip():
        return False
    probe = norm(needle)
    if len(probe) > 24:
        probe = probe[:24]
    return probe in norm(haystack)


def looks_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06ff]", str(text or "")))
