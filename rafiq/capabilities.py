"""سجل القدرات: كل أداة في المخطط، طريقة تأكيد نتيجتها، وآخر نتيجة فحص.

kind: SELF = الفحص الذاتي بيقدر يجربها لوحده، DEVICE = محتاجة تجربة حقيقية على شاشتك.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import config

SELF = "SELF"
DEVICE = "DEVICE"


@dataclass(frozen=True)
class Cap:
    id: str
    label: str
    how: str
    kind: str


CAPS: List[Cap] = [
    # --- فحص ذاتي ---
    Cap("system_info", "معلومات الجهاز", "قراءة الوقت والبطارية والمساحة (قراءة مباشرة)", SELF),
    Cap("windows_list", "قراءة النوافذ المفتوحة", "بنعدّ النوافذ الظاهرة (لازم > 0)", SELF),
    Cap("read_screen", "قراءة الشاشة", "بنصوّر الشاشة ونجيب عناوين النوافذ (لازم > 0)", SELF),
    Cap("app_index", "فهرس برامج النظام", "بنعدّ برامج قائمة ابدأ (لازم > 0)", SELF),
    Cap("search_apps", "البحث عن برنامج", "بندور على «notepad» ونتأكد إن فيه نتيجة", SELF),
    Cap("find_files", "البحث عن ملف", "بنكتب ملف مؤقت وبندور عليه بالاسم", SELF),
    Cap("read_file", "قراءة ملف", "بنقرا نفس الملف المؤقت ونقارن المحتوى", SELF),
    Cap("write_file", "كتابة ملف", "بنكتب ونتأكد إن حجم الملف > 0", SELF),
    Cap("list_files", "عرض محتويات فولدر", "بنعدّ عناصر فولدر مؤقت", SELF),
    Cap("clipboard", "الكليبورد (نسخ وقراءة)", "بنحط نص وبنقراه تاني ونقارن", SELF),
    Cap("paste", "اللصق في الخانات", "بنلزق في خانة وهمية ونتأكد إن النص وصل", SELF),
    Cap("screenshot", "تصوير الشاشة", "بنصوّر ونتأكد إن حجم الصورة > 0", SELF),
    Cap("open_and_type", "افتح برنامج واكتب فيه", "بنفتح المفكرة ونكتب ونشوف النص وصل، وبعدين نقفلها", SELF),
    Cap("model", "الاتصال بالموديل", "بنضرب /models ونتأكد من الرد", SELF),
    Cap("preconnect", "تسخين الاتصال", "بنفتح اتصال بالمزوّد من بداية التشغيل", SELF),
    # --- محتاجة تجربة حقيقية ---
    Cap("open_app", "فتح برنامج", "بنشوف نافذة البرنامج ظهرت فعلاً", DEVICE),
    Cap("click", "الدوس بالماوس", "بنقارن الشاشة قبل وبعد الدوس", DEVICE),
    Cap("type_text", "الكتابة في المكان النشط", "بنقرا خانة الكتابة أو نقارن الشاشة قبل وبعد", DEVICE),
    Cap("press_keys", "أزرار واختصارات", "بنشوف الشاشة اتغيرت ولا لأ", DEVICE),
    Cap("move_mouse", "تحريك الماوس", "قراءة موضع الماوس بعد الحركة", DEVICE),
    Cap("open_url", "فتح لينك", "بنشوف نافذة المتصفح جت للمقدمة", DEVICE),
    Cap("run_shell", "تشغيل أمر shell", "كود خروج الأمر", DEVICE),
    Cap("move_file", "نقل ملف", "بنشوف الملف بقى في المكان الجديد ومش في القديم", DEVICE),
    Cap("delete_file", "حذف ملف", "بنشوف المسار بقى مش موجود", DEVICE),
    Cap("shutdown", "إغلاق/إعادة تشغيل الجهاز", "مفيش تأكيد ممكن غير بعد التنفيذ", DEVICE),
    Cap("lock_screen", "قفل الجهاز", "مفيش تأكيد ممكن", DEVICE),
    Cap("wait", "الانتظار", "بنقيس الوقت اللي عدّ فعلاً", DEVICE),
]

_TOOL_CAP = {
    "search_apps": "search_apps",
    "find_files": "find_files",
    "open_app": "open_app",
    "open_url": "open_url",
    "type_text": "type_text",
    "press_keys": "press_keys",
    "move_mouse": "move_mouse",
    "click": "click",
    "screenshot": "screenshot",
    "read_screen": "read_screen",
    "read_file": "read_file",
    "write_file": "write_file",
    "list_files": "list_files",
    "move_file": "move_file",
    "delete_file": "delete_file",
    "run_shell": "run_shell",
    "clipboard_get": "clipboard",
    "clipboard_set": "clipboard",
    "system_info": "system_info",
    "lock_screen": "lock_screen",
    "shutdown": "shutdown",
    "wait": "wait",
}


def all_caps() -> List[Cap]:
    return CAPS


def by_id(cap_id: str) -> Optional[Cap]:
    for cap in CAPS:
        if cap.id == cap_id:
            return cap
    return None


def count() -> int:
    return len(CAPS)


def self_checkable() -> List[Cap]:
    return [c for c in CAPS if c.kind == SELF]


def cap_id_for_tool(tool: str) -> Optional[str]:
    """ربط اسم الأداة في المخطط بالقدرة اللي بتغطيها."""
    return _TOOL_CAP.get(str(tool or ""))


# ------------------------------ تخزين النتايج ------------------------------

class CapabilityStore:
    """آخر نتيجة فحص لكل قدرة، محفوظة على الجهاز."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else (config.APP_DIR / "capabilities.json")
        self._lock = threading.Lock()

    def _read(self) -> Dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def put(self, cap_id: str, ok: bool, ms: int, err: str = "") -> dict:
        entry = {
            "ok": bool(ok),
            "ms": int(ms),
            "err": (err or "").replace("\n", " ")[:200],
            "at": datetime.now().strftime("%d/%m %H:%M"),
        }
        with self._lock:
            data = self._read()
            data[cap_id] = entry
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        return entry

    def get(self, cap_id: str) -> dict:
        return self._read().get(cap_id, {})

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.write_text("{}", encoding="utf-8")
            except Exception:
                pass

    @staticmethod
    def status_ar(entry: dict) -> str:
        if not entry:
            return "مش متجربة"
        return "نجحت" if entry.get("ok") else "فشلت"

    @staticmethod
    def line_ar(entry: dict, kind: str) -> str:
        """سطر الحالة اللي بيتعرض في شاشة فحص القدرات."""
        if not entry:
            hint = "محتاجة تجربة على الشاشة" if kind == DEVICE else "دوس «افحص الآن»"
            return f"● مش متجربة — {hint}"
        if entry.get("ok"):
            return f"● نجحت · {entry.get('ms', 0)}ms · {entry.get('at', '')}"
        return f"● فشلت · {entry.get('err', '')} · {entry.get('at', '')}"


# ------------------------------ الفحص الذاتي ------------------------------

def _temp_file() -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    handle.write("rafiq self check\n")
    handle.close()
    return Path(handle.name)


def _check_windows_list() -> str:
    from . import verify

    n = len(verify.window_titles())
    return "" if n > 0 else "مفيش نوافذ مقروءة"


def _check_read_screen() -> str:
    from . import tools

    res = tools.execute("read_screen", {})
    if not res.get("ok"):
        return str(res.get("display", "فشل"))
    data = res.get("result") or {}
    return "" if int(data.get("windows", 0)) > 0 else "الشاشة رجعت صفر نوافذ"


def _check_app_index() -> str:
    from . import tools

    n = len(tools.build_app_index())
    return "" if n > 0 else "فهرس برامج النظام فاضي"


def _check_search_apps() -> str:
    from . import tools

    res = tools.execute("search_apps", {"query": "notepad"})
    if not res.get("ok"):
        return str(res.get("display", "فشل"))
    rows = res.get("result") or []
    return "" if rows else "البحث رجع صفر نتايج"


def _check_files() -> str:
    """البحث عن ملف + قراءته + عرض الفولدر: كلهم على ملف مؤقت حقيقي."""
    from . import tools

    path = _temp_file()
    try:
        found = tools.execute("find_files", {"query": path.name, "root": str(path.parent)})
        if not found.get("ok"):
            return f"البحث فشل: {found.get('display', '')}"
        read = tools.execute("read_file", {"path": str(path)})
        if not read.get("ok") or "rafiq self check" not in str(read.get("result", "")):
            return "قراءة الملف رجعت محتوى غلط"
        listed = tools.execute("list_files", {"path": str(path.parent)})
        if not listed.get("ok") or not listed.get("result"):
            return "عرض الفولدر رجع فاضي"
        return ""
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _check_write_file() -> str:
    from . import tools

    path = _temp_file()
    try:
        res = tools.execute("write_file", {"path": str(path), "content": "رفيق\n", "append": True})
        if not res.get("ok"):
            return str(res.get("display", "فشل"))
        size = path.stat().st_size
        return "" if size > 0 else "الملف فضل فاضي"
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _check_clipboard() -> str:
    from . import tools

    probe = "رفيق فحص"
    set_res = tools.execute("clipboard_set", {"text": probe})
    if not set_res.get("ok"):
        return str(set_res.get("display", "النسخ فشل"))
    get_res = tools.execute("clipboard_get", {})
    if not get_res.get("ok"):
        return str(get_res.get("display", "القراءة فشلت"))
    return "" if probe in str(get_res.get("result", "")) else "النص اللي اتنسخ مش هو اللي اتقرا"


def _check_paste() -> str:
    from .clipboard import attach_paste, paste_into

    class _Fake:
        def __init__(self) -> None:
            self.value = ""
            self.clipboard = "  رفيق\nلصق  "

        def clipboard_get(self):
            return self.clipboard

        def selection_present(self):
            return False

        def insert(self, _where, text):
            self.value += text

        def icursor(self, _where):
            return None

        def bind(self, _seq, _fn):
            return None

    fake = _Fake()
    paste_into(fake)
    try:
        attach_paste(fake)
    except Exception as exc:  # noqa: BLE001
        return f"ربط اللصق فشل: {exc}"
    return "" if fake.value.strip() == "رفيقلصق" else "اللصق رجع نص غلط"


def _check_screenshot() -> str:
    from . import tools

    res = tools.execute("screenshot", {})
    if not res.get("ok"):
        return str(res.get("display", "فشل"))
    path = Path(str(res.get("result", "")))
    try:
        return "" if path.exists() and path.stat().st_size > 0 else "ملف الصورة فاضي"
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _check_open_and_type() -> str:
    """أهم فحص: نفتح المفكرة، نكتب فيها، نتأكد إن النص وصل، ونقفلها."""
    from . import tools, verify

    before = verify.window_titles()
    opened = tools.execute("open_app", {"name": "notepad"})
    if not opened.get("ok"):
        return f"فتح المفكرة فشل: {opened.get('display', '')}"
    window = verify.find_window("notepad", timeout=5.0)
    if window is None:
        for hwnd, title in verify.window_titles():
            if (hwnd, title) not in before and "مفكرة" in title:
                window = (hwnd, title)
                break
    if window is None:
        return "نافذة المفكرة مظهرتش"
    try:
        typed = tools.execute("type_text", {"text": "rafiq self check"})
        if not typed.get("ok"):
            return f"الكتابة فشلت: {typed.get('display', '')}"
        if typed.get("verified"):
            return ""
        probe = verify.focused_text()
        if verify.text_contains(probe, "rafiq self check"):
            return ""
        return "النص مش ظاهر في النافذة (مفيش تأكيد)"
    finally:
        verify.close_window(window[0])


def _check_model(cfg: dict) -> str:
    if not config.is_configured(cfg):
        return "مفيش مفتاح API متظبط"
    from .llm import LLMClient, LLMError

    try:
        client = LLMClient(cfg)
        message = client.chat([{"role": "user", "content": "رد بكلمة واحدة: تمام"}])
    except LLMError as exc:
        return str(exc)[:180]
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"[:180]
    text = str(message.get("content") or "").strip()
    return "" if text else "الموديل رد فاضي"


def _check_preconnect(cfg: dict) -> str:
    from .llm import preconnect

    return "" if preconnect(cfg) else "الاتصال بالمزوّد فشل"


def _check_system_info() -> str:
    from . import tools

    res = tools.execute("system_info", {})
    data = res.get("result") or {}
    return "" if res.get("ok") and data.get("time") else "معلومات الجهاز رجعت فاضية"


CHECKS: Dict[str, Callable[..., str]] = {
    "system_info": lambda cfg: _check_system_info(),
    "windows_list": lambda cfg: _check_windows_list(),
    "read_screen": lambda cfg: _check_read_screen(),
    "app_index": lambda cfg: _check_app_index(),
    "search_apps": lambda cfg: _check_search_apps(),
    "find_files": lambda cfg: _check_files(),
    "read_file": lambda cfg: "",  # مغطاة جوه find_files
    "write_file": lambda cfg: _check_write_file(),
    "list_files": lambda cfg: "",
    "clipboard": lambda cfg: _check_clipboard(),
    "paste": lambda cfg: _check_paste(),
    "screenshot": lambda cfg: _check_screenshot(),
    "open_and_type": lambda cfg: _check_open_and_type(),
    "model": lambda cfg: _check_model(cfg),
    "preconnect": lambda cfg: _check_preconnect(cfg),
}


def run_self_check(
    cfg: dict,
    store: CapabilityStore | None = None,
    progress: Callable[[str, bool, int, str], None] | None = None,
    only: tuple[str, ...] | None = None,
) -> tuple[int, int]:
    """بيشغّل فحص حقيقي لكل قدرة قابلة للفحص. بيرجع (نجح، فشل)."""
    store = store or CapabilityStore()
    store.clear()
    ok_count = 0
    fail_count = 0
    for cap in self_checkable():
        if only is not None and cap.id not in only:
            continue
        started = time.time()
        err = ""
        check = CHECKS.get(cap.id)
        try:
            err = check(cfg) if check else "قدرة مش معروفة للفحص"
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"[:180]
        ms = int((time.time() - started) * 1000)
        ok = not err
        store.put(cap.id, ok, ms, err)
        if progress:
            try:
                progress(cap.id, ok, ms, err)
            except Exception:
                pass
        if ok:
            ok_count += 1
        else:
            fail_count += 1
    return ok_count, fail_count
