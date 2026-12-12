"""طبقة الأدوات: كل أداة دالة عادية بمخطط واضح، والبرنامج ينفذها على الجهاز."""
from __future__ import annotations

import base64
import difflib
import json
import os
import re
import platform
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from . import config, verify
from .request import bare as _bare, norm as _norm

# الأدوات اللي لازم تأكيد صريح قبل التنفيذ
DANGEROUS = {"delete_file", "run_shell", "shutdown"}

# أدوات بتبعت حاجة لحد تاني (رسايل/إيميل): دي اللي عليها سويتش «اسألني قبل ما تبعت»
SEND_TOOLS: set = set()

# أدوات قراءة بس: ينفع تتنفذ مع بعض في نفس الدورة من غير ترتيب
READONLY = {
    "system_info", "read_file", "list_files", "clipboard_get", "search_apps", "find_files",
    "read_screen",
}

MAX_FILE_CHARS = 200_000
MAX_OUTPUT_CHARS = 8_000


class ToolError(Exception):
    pass


def _is_windows() -> bool:
    return os.name == "nt"


def _pyautogui():
    try:
        import pyautogui  # استيراد متأخر عشان الاختبارات تشتغل من غير شاشة
    except Exception as exc:  # pragma: no cover - يعتمد على بيئة التشغيل
        raise ToolError(
            "مكتبة pyautogui مش متاحة، فالتحكم في الماوس والكيبورد مش هيشتغل. "
            "شغّل: pip install -r requirements.txt"
        ) from exc
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    return pyautogui


def _clipboard():
    try:
        import pyperclip
    except Exception as exc:  # pragma: no cover
        raise ToolError("مكتبة pyperclip مش متاحة. شغّل: pip install -r requirements.txt") from exc
    return pyperclip


def _ok(result: Any, display: str, image: str | None = None, verified: bool = True) -> dict:
    """verified: هل اتأكدنا من النتيجة بحاجة ملموسة (ملف موجود، نافذة اتفتحت، كود خروج)؟"""
    out = {"ok": True, "result": result, "display": display, "verified": bool(verified)}
    if image:
        out["image"] = image
    return out


# ----------------------------- الأدوات -----------------------------

def open_app(name: str) -> dict:
    name = str(name).strip()
    if not name:
        raise ToolError("اسم البرنامج فاضي.")
    before = _foreground_window()
    try:
        if _is_windows():
            subprocess.Popen(["cmd", "/c", "start", "", name], shell=False)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", "-a", name])
        else:
            subprocess.Popen([name])
    except FileNotFoundError as exc:
        raise ToolError(f"مش لاقي برنامج بالاسم ده: {name}") from exc
    window = verify.find_window(name, timeout=4.0)
    if window is None:
        window = _new_window(before, timeout=1.5)
    if window:
        title = window[1] if isinstance(window, tuple) else str(window)
        return _ok(name, f"فتحت {name} — النافذة اللي ظهرت: «{title}» ✓", verified=True)
    note = " (اتبعت الأمر بس مش متأكد إن النافذة فتحت)" if _is_windows() else " (مفيش تأكيد بصري على النظام ده)"
    return _ok(name, f"أرسلت أمر فتح {name}{note} — مش متأكد", verified=False)


def _new_window(before, timeout: float = 1.5):
    """أول نافذة ظهرت بعد الأمر (مش موجودة في القايمة اللي قبل)."""
    old = {title for _hwnd, title in (before or [])}
    deadline = time.time() + float(timeout)
    while True:
        for hwnd, title in verify.window_titles():
            if title not in old:
                return hwnd, title
        if time.time() >= deadline:
            return None
        time.sleep(0.1)


def open_url(url: str) -> dict:
    url = str(url).strip()
    if not url:
        raise ToolError("اللينك فاضي.")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    import webbrowser

    before = _foreground_window()
    webbrowser.open(url)
    opened = _wait_for_new_window(before, timeout=2.0)
    if opened:
        return _ok(url, f"فتحت اللينك: {url} (اتأكدت إن نافذة المتصفح جت للمقدمة)", verified=True)
    return _ok(url, f"أرسلت اللينك للمتصفح: {url} (مفيش تأكيد إن الصفحة فتحت)", verified=False)


def type_text(text: str) -> dict:
    text = str(text)
    if not text:
        raise ToolError("النص فاضي.")
    pyautogui = _pyautogui()
    field_before = verify.focused_text()
    shot_before = verify.screen_signature()
    if all(ord(ch) < 128 for ch in text):
        pyautogui.write(text, interval=0.01)
    else:
        # العربي والأحرف اللي مش ASCII: بنلصقها من الكليبورد
        pc = _clipboard()
        old = ""
        try:
            old = pc.paste()
        except Exception:
            old = ""
        pc.copy(text)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.35)
        if old:
            try:
                pc.copy(old)
            except Exception:
                pass
    # التأكيد: نص خانة الكتابة اتغير، أو الشاشة نفسها اتغيرت
    probe = text[:24] if len(text) > 24 else text
    deadline = time.time() + 1.2
    while True:
        field_after = verify.focused_text()
        if field_after is not None and verify.text_contains(field_after, probe) and field_after != field_before:
            return _ok(len(text), f"كتبت {len(text)} حرف، والنص ظاهر في خانة الكتابة ✓", verified=True)
        if time.time() >= deadline:
            break
        time.sleep(0.15)
    if verify.changed(shot_before, verify.screen_signature()):
        return _ok(len(text), f"كتبت {len(text)} حرف والشاشة اتغيرت ✓", verified=True)
    return _ok(len(text), f"بعتت {len(text)} حرف كضغطات كيبورد، بس مش متأكد إن النص ظهر.", verified=False)


def press_keys(keys: str) -> dict:
    keys = str(keys).strip()
    if not keys:
        raise ToolError("مفيش مفاتيح.")
    pyautogui = _pyautogui()
    parts = [p.strip().lower() for p in keys.replace(" ", "").split("+") if p.strip()]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return _ok(keys, f"ضغطت: {keys} (حركة كيبورد، مفيش تأكيد بصري).", verified=False)


def move_mouse(x: int, y: int, duration: float = 0.2) -> dict:
    pyautogui = _pyautogui()
    pyautogui.moveTo(int(x), int(y), duration=float(duration))
    return _ok([int(x), int(y)], f"حركت الماوس لـ ({int(x)}, {int(y)}).", verified=False)


def click(x: int | None = None, y: int | None = None, button: str = "left", double: bool = False) -> dict:
    """كليك بهدف واضح بس: لازم إحداثيات من صورة الشاشة. ممنوع كليك أعمى."""
    if x is None or y is None:
        raise ToolError(
            "ممنوع كليك من غير هدف واضح: محتاج إحداثيات (x, y) من صورة الشاشة، "
            "أو استخدم press_keys / type_text. مفيش دوس عشوائي."
        )
    pyautogui = _pyautogui()
    shot_before = verify.screen_signature()
    pyautogui.moveTo(int(x), int(y), duration=0.15)
    clicks = 2 if double else 1
    pyautogui.click(button=str(button or "left"), clicks=clicks, interval=0.08)
    kind = "دبل كليك" if double else "كليك"
    where = f"عند ({int(x)}, {int(y)})"
    time.sleep(0.25)
    if verify.changed(shot_before, verify.screen_signature()):
        return _ok(True, f"{kind} {where} والشاشة اتغيرت ✓", verified=True)
    return _ok(True, f"{kind} {where}، بس الشاشة متغيرتش — مش متأكد إن اللي تحته اتنفذ.", verified=False)


def screenshot() -> dict:
    pyautogui = _pyautogui()
    config.ensure_dirs()
    path = config.SHOT_DIR / f"shot-{datetime.now():%Y%m%d-%H%M%S}.png"
    img = pyautogui.screenshot()
    img.save(path)
    data_url = ""
    try:
        raw = path.read_bytes()
        if len(raw) <= 4_000_000:
            data_url = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    except Exception:
        data_url = ""
    return _ok(str(path), f"صورت الشاشة وحفظتها في: {path}", image=data_url or None)


def read_screen() -> dict:
    """يقرا الشاشة: النوافذ المفتوحة والنافذة اللي قدام المستخدم + صورة الشاشة."""
    windows = [title for _hwnd, title in verify.window_titles()]
    active = verify.active_window()
    data = {
        "windows": len(windows),
        "titles": windows[:40],
        "active": active[1] if active else "",
    }
    display = f"قرأت الشاشة: {len(windows)} نافذة مفتوحة"
    if active:
        display += f"، وقدامك «{active[1]}»"
    image = None
    try:
        shot = screenshot()
        image = shot.get("image")
        data["shot"] = shot.get("result", "")
    except Exception:
        pass
    return _ok(data, display + ".", image=image, verified=bool(windows))


def read_file(path: str) -> dict:
    p = Path(os.path.expandvars(str(path))).expanduser()
    if not p.exists():
        raise ToolError(f"الملف مش موجود: {p}")
    if p.is_dir():
        raise ToolError(f"ده فولدر مش ملف: {p}. استخدم list_files.")
    text = p.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > MAX_FILE_CHARS
    if truncated:
        text = text[:MAX_FILE_CHARS]
    note = f" (أول {MAX_FILE_CHARS} حرف فقط)" if truncated else ""
    return _ok(text, f"قريت {p.name}{note}.")


def write_file(path: str, content: str, append: bool = False) -> dict:
    p = Path(os.path.expandvars(str(path))).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with p.open(mode, encoding="utf-8") as fh:
        fh.write(str(content))
    verb = "ضفت لـ" if append else "كتبت"
    try:
        size = p.stat().st_size
        verified = size > 0 or not str(content)
    except OSError:
        size, verified = 0, False
    return _ok(str(p), f"{verb} الملف: {p} ({size} بايت)", verified=verified)


def list_files(path: str) -> dict:
    p = Path(os.path.expandvars(str(path))).expanduser()
    if not p.exists():
        raise ToolError(f"المسار مش موجود: {p}")
    if p.is_file():
        return _ok([p.name], f"{p.name} ملف واحد.")
    rows = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:200]:
        rows.append(("📁 " if child.is_dir() else "📄 ") + child.name)
    return _ok(rows, f"في {p} عدد {len(rows)} عنصر.")


def move_file(src: str, dst: str) -> dict:
    s = Path(os.path.expandvars(str(src))).expanduser()
    d = Path(os.path.expandvars(str(dst))).expanduser()
    if not s.exists():
        raise ToolError(f"المصدر مش موجود: {s}")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    verified = d.exists() and not s.exists()
    return _ok(str(d), f"نقلت {s.name} إلى {d}", verified=verified)


def delete_file(path: str) -> dict:
    p = Path(os.path.expandvars(str(path))).expanduser()
    if not p.exists():
        raise ToolError(f"مفيش حاجة بالمسار ده: {p}")
    if p.is_dir():
        shutil.rmtree(p)
        return _ok(str(p), f"مسحت الفولدر: {p}", verified=not p.exists())
    p.unlink()
    return _ok(str(p), f"مسحت الملف: {p}", verified=not p.exists())


def run_shell(command: str) -> dict:
    command = str(command).strip()
    if not command:
        raise ToolError("الأمر فاضي.")
    timeout = int(config.load().get("shell_timeout", 60))
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"الأمر خد أكتر من {timeout} ثانية واتوقف.") from exc
    out = (proc.stdout or "")[-MAX_OUTPUT_CHARS:]
    err = (proc.stderr or "")[-MAX_OUTPUT_CHARS:]
    result = {"returncode": proc.returncode, "stdout": out, "stderr": err}
    display = f"الأمر رجّع كود {proc.returncode}." + (f"\n{out[:400]}" if out else "")
    return _ok(result, display, verified=proc.returncode == 0)


def clipboard_get() -> dict:
    text = _clipboard().paste()
    return _ok(text, "قريت الكليبورد.", verified=True)


def clipboard_set(text: str) -> dict:
    _clipboard().copy(str(text))
    return _ok(True, f"حطيت {len(str(text))} حرف في الكليبورد.", verified=True)


def system_info() -> dict:
    info: Dict[str, Any] = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "weekday": datetime.now().strftime("%A"),
        "platform": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "user": os.environ.get("USERNAME") or os.environ.get("USER", ""),
    }
    try:
        usage = shutil.disk_usage(str(Path.home().anchor or "/"))
        info["disk_total_gb"] = round(usage.total / 1e9, 1)
        info["disk_free_gb"] = round(usage.free / 1e9, 1)
    except Exception:
        pass
    info["battery_percent"], info["plugged_in"] = _battery()
    return _ok(info, "جبت وقت الجهاز وحالته.")


def _battery():
    if not _is_windows():
        return None, None
    try:  # pragma: no cover - Windows only
        import ctypes

        class PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_ubyte),
                ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte),
                ("Reserved1", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        status = PowerStatus()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            pct = None if status.BatteryLifePercent == 255 else int(status.BatteryLifePercent)
            return pct, status.ACLineStatus == 1
    except Exception:
        pass
    return None, None


def lock_screen() -> dict:
    if _is_windows():
        import ctypes

        ctypes.windll.user32.LockWorkStation()
    elif platform.system() == "Darwin":
        subprocess.Popen(["pmset", "displaysleepnow"])
    else:
        subprocess.Popen(["xdg-screensaver", "lock"])
    return _ok(True, "أرسلت أمر قفل الجهاز (مش متأكد إنه اتقفل).", verified=False)


def shutdown(mode: str = "shutdown") -> dict:
    mode = str(mode or "shutdown").lower()
    if _is_windows():
        if mode == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "60"])
        elif mode == "cancel":
            subprocess.Popen(["shutdown", "/a"])
        else:
            subprocess.Popen(["shutdown", "/s", "/t", "60"])
    else:
        if mode == "restart":
            subprocess.Popen(["shutdown", "-r", "+1"])
        elif mode == "cancel":
            subprocess.Popen(["shutdown", "-c"])
        else:
            subprocess.Popen(["shutdown", "-h", "+1"])
    if mode == "cancel":
        return _ok(mode, "ألغيت أمر الإغلاق.")
    verb = "إعادة تشغيل" if mode == "restart" else "إغلاق"
    return _ok(mode, f"جهزت أمر {verb} الجهاز بعد 60 ثانية. تقدر تلغيه بـ shutdown cancel.", verified=False)


def wait(seconds: float) -> dict:
    s = max(0.0, min(float(seconds), 60.0))
    time.sleep(s)
    return _ok(s, f"استنيت {s:g} ثانية.")


APP_ALIASES = {
    # عربي ← أسماء البرامج الحقيقية (بمرادفات كتير زي ما الناس بتكتبها)
    "متصفح": ("google chrome", "microsoft edge", "firefox", "chrome"),
    "نت": ("google chrome", "microsoft edge"),
    "كروم": ("google chrome", "chrome"),
    "فايرفوكس": ("firefox",),
    "ايدج": ("microsoft edge", "edge"),
    "مفكرة": ("notepad",),
    "نوتباد": ("notepad",),
    "وورد": ("microsoft word", "winword", "word"),
    "اكسل": ("microsoft excel", "excel"),
    "بوربوينت": ("microsoft powerpoint", "powerpoint"),
    "حاسبة": ("calculator", "calc"),
    "الة حاسبة": ("calculator", "calc"),
    "الالة الحاسبة": ("calculator", "calc"),
    "رسام": ("paint", "mspaint"),
    "ملفات": ("file explorer", "explorer"),
    "مستكشف الملفات": ("file explorer", "explorer"),
    "اعدادات": ("settings", "إعدادات"),
    "الاعدادات": ("settings",),
    "كاميرا": ("camera",),
    "صور": ("photos",),
    "كود": ("visual studio code", "code"),
    "تيرمنال": ("terminal", "windows terminal"),
    "طرفية": ("terminal", "windows terminal"),
    "سطر الاوامر": ("cmd", "command prompt"),
    "مدير المهام": ("task manager", "taskmgr"),
    "يوتيوب": ("youtube",),
    "تليجرام": ("telegram",),
    "واتساب": ("whatsapp",),
    "سبوتيفاي": ("spotify",),
    "ديسكورد": ("discord",),
    "اوتلوك": ("outlook",),
    "البريد": ("outlook", "mail"),
    # إنجليزي مختصر ← الاسم الكامل
    "chrome": ("google chrome", "chrome"),
    "google": ("google chrome",),
    "calc": ("calculator",),
    "notepad": ("notepad",),
    "word": ("microsoft word", "winword"),
    "excel": ("microsoft excel",),
    "powerpoint": ("microsoft powerpoint",),
    "vscode": ("visual studio code",),
    "vs code": ("visual studio code",),
    "code": ("visual studio code",),
    "explorer": ("file explorer",),
    "files": ("file explorer",),
    "settings": ("settings",),
    "camera": ("camera",),
    "paint": ("paint", "mspaint"),
    "terminal": ("terminal", "windows terminal"),
    "cmd": ("cmd", "command prompt"),
    "edge": ("microsoft edge",),
    "firefox": ("firefox",),
    "vlc": ("vlc",),
    "7zip": ("7-zip", "7zip"),
    "winrar": ("winrar",),
}


def _start_menu_dirs() -> list:
    if not _is_windows():
        return []
    dirs = []
    for env in ("ProgramData", "APPDATA"):
        base = os.environ.get(env)
        if base:
            d = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if d.exists():
                dirs.append(d)
    return dirs


def _tokens(text: str) -> list:
    return [t for t in re.split(r"[\s_\-.,()]+", _norm(text)) if t]


def _score(query: str, name: str) -> int:
    """درجة قرب اسم البرنامج/الملف من كلام المستخدم (بمرادفات عربي + إنجليزي)."""
    q = _norm(query)
    n = _norm(name)
    if not q or not n:
        return 0
    if q == n or _bare(q) == _bare(n):
        return 100
    if n.startswith(q) or _bare(n).startswith(_bare(q)):
        return 80
    if q in n:
        return 60
    qt, nt = set(_tokens(q)), set(_tokens(n))
    hits = len(qt & nt)
    if hits:
        return 40 + min(hits, 3) * 5
    for alias_key, aliases in APP_ALIASES.items():
        key = _norm(alias_key)
        if not key or key not in q:
            continue
        if any(_norm(a) and _norm(a) in n for a in aliases):
            return 70
    return 0


def nearest(query: str, names, limit: int = 3) -> list:
    """أقرب الأسماء الموجودة لما المستخدم طلبه — عشان نقول «أقرب اللي موجود»."""
    pool = [str(x) for x in names if str(x or "").strip()]
    if not pool:
        return []
    q = _norm(query)
    scored = []
    for name in pool:
        ratio = difflib.SequenceMatcher(None, q, _norm(name)).ratio()
        if ratio > 0.35:
            scored.append((ratio, name))
    if not scored:
        scored = [(difflib.SequenceMatcher(None, q, _norm(nm)).ratio(), nm) for nm in pool]
    scored.sort(key=lambda pair: -pair[0])
    out = []
    for _ratio, name in scored:
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


_APP_INDEX: list | None = None
_APP_INDEX_LOCK = threading.Lock()


def build_app_index(force: bool = False) -> list:
    """يقرأ قائمة برامج النظام مرة واحدة ويحتفظ بيها (بدل قراءة كل بحث)."""
    global _APP_INDEX
    with _APP_INDEX_LOCK:
        if _APP_INDEX is not None and not force:
            return _APP_INDEX
        index = []
        for root in _start_menu_dirs():
            for dirpath, _dirnames, filenames in os.walk(root):
                for fn in filenames:
                    if fn.lower().endswith((".lnk", ".url", ".exe")):
                        index.append((Path(fn).stem, str(Path(dirpath) / fn)))
                if len(index) > 6000:
                    break
        _APP_INDEX = index
        return index


def app_names(limit: int = 800) -> list:
    """أسماء البرامج المتاحة على الجهاز (للفهم قبل التنفيذ)."""
    try:
        entries = build_app_index()
    except Exception:
        return []
    names = []
    for name, _path in entries:
        if name and name not in names:
            names.append(name)
        if len(names) >= limit:
            break
    return names


def warm_app_index() -> None:
    """تسخين القايمة في الخلفية عند بداية التشغيل."""
    if not _is_windows():
        return
    threading.Thread(target=build_app_index, daemon=True).start()


def _wait_until(predicate, timeout: float = 2.0, interval: float = 0.03) -> bool:
    """انتظار بمراقبة قصيرة بدل sleep ثابت."""
    deadline = time.time() + float(timeout)
    while time.time() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(interval)
    return False


def _foreground_window():
    if not _is_windows():
        return None
    try:  # pragma: no cover - Windows only
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return None


def _wait_for_new_window(previous, timeout: float = 3.0) -> bool:
    """يستنى لحد ما نافذة جديدة تبقى في المقدمة (بدل ما نستنى وقت ثابت)."""
    if not _is_windows():
        return False
    return _wait_until(lambda: _foreground_window() not in (None, previous), timeout=timeout, interval=0.05)


def search_apps(query: str, dirs: list | None = None, limit: int = 10) -> dict:
    """يدور على برنامج بالاسم في قائمة ابدأ ويرجع أقرب النتايج (بدون أي كليك)."""
    query = str(query or "").strip()
    if not query:
        raise ToolError("اكتب كلمة تدور بيها على البرنامج.")
    if dirs is None:
        entries = build_app_index()
        if not entries:
            raise ToolError("مفيش قائمة ابدأ على النظام ده. جرب اسم البرنامج بالظبط مع open_app.")
    else:
        entries = []
        for root in [Path(d) for d in dirs]:
            if root.exists():
                for p in root.rglob("*"):
                    if p.suffix.lower() in (".lnk", ".url", ".exe"):
                        entries.append((p.stem, str(p)))
    found = {}
    for name, path in entries:
        score = _score(query, name)
        if score and (name not in found or score > found[name][0]):
            found[name] = (score, path)
    if not found:
        close = nearest(query, [name for name, _path in entries])
        if close:
            raise ToolError(
                f"مش لاقي حاجة قريبة من «{query}»، أقرب اللي موجود: " + "، ".join(close)
            )
        raise ToolError(f"مش لاقي حاجة قريبة من «{query}»، وقائمة ابدأ نفسها فاضية.")
    ranked = sorted(found.items(), key=lambda kv: -kv[1][0])[: int(limit)]
    rows = [{"name": name, "score": score, "path": path} for name, (score, path) in ranked]
    best = rows[0]["name"]
    return _ok(rows, f"أقرب برنامج لـ«{query}»: {best} (وفي {len(rows)} نتيجة). افتحه بـopen_app بنفس الاسم.")


def find_files(query: str, root: str | None = None, limit: int = 20, max_seconds: float = 6.0) -> dict:
    """يدور على ملفات بالاسم في مجلدات المستخدم المعتادة ويرجع أقرب النتايج."""
    query = str(query or "").strip()
    if not query:
        raise ToolError("اكتب كلمة تدور بيها على الملف.")
    if root:
        roots = [Path(os.path.expandvars(root)).expanduser()]
    else:
        home = Path.home()
        candidates = [home / "Desktop", home / "Downloads", home / "Documents", home / "OneDrive", home]
        roots = [c for c in candidates if c.exists()]
    skip = {"appdata", "node_modules", ".git", "windows", "program files", "program files (x86)", "$recycle.bin"}
    started = time.time()
    found = {}
    for base in roots:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".")]
            depth = len(Path(dirpath).parts) - len(base.parts)
            if depth > 4:
                dirnames[:] = []
            for fn in filenames:
                score = _score(query, fn)
                if score:
                    path = str(Path(dirpath) / fn)
                    if fn not in found or score > found[fn][0]:
                        found[fn] = (score, path)
            if time.time() - started > float(max_seconds):
                break
        if time.time() - started > float(max_seconds):
            break
    if not found:
        seen = []
        for base in roots:
            try:
                for child in base.iterdir():
                    if child.name not in seen:
                        seen.append(child.name)
            except OSError:
                continue
            if len(seen) > 200:
                break
        close = nearest(query, seen)
        if close:
            raise ToolError(
                f"مش لاقي حاجة قريبة من «{query}»، أقرب اللي موجود: " + "، ".join(close)
            )
        raise ToolError(f"مش لاقي حاجة قريبة من «{query}»، والمجلدات اللي دوّرت فيها فاضية.")
    ranked = sorted(found.items(), key=lambda kv: -kv[1][0])[: int(limit)]
    rows = [{"name": name, "score": score, "path": path} for name, (score, path) in ranked]
    return _ok(rows, f"أقرب ملف لـ«{query}»: {rows[0]['name']} (وفي {len(rows)} نتيجة).")


def needs_confirm(name: str) -> bool:
    return name in DANGEROUS


def is_send_tool(name: str) -> bool:
    """أداة بتبعت حاجة لحد تاني (مش تنفيذ محلي)."""
    return name in SEND_TOOLS


def requires_confirm(name: str, args: dict, ask_before_send: bool = False) -> bool:
    """من v0.3.1: مفيش أي تأكيد ولا موافقة، لا محلي ولا إرسال."""
    return False


# ----------------------------- التسجيل -----------------------------

IMPL = {
    "search_apps": search_apps,
    "find_files": find_files,
    "open_app": open_app,
    "open_url": open_url,
    "type_text": type_text,
    "press_keys": press_keys,
    "move_mouse": move_mouse,
    "click": click,
    "screenshot": screenshot,
    "read_screen": read_screen,
    "read_file": read_file,
    "write_file": write_file,
    "list_files": list_files,
    "move_file": move_file,
    "delete_file": delete_file,
    "run_shell": run_shell,
    "clipboard_get": clipboard_get,
    "clipboard_set": clipboard_set,
    "system_info": system_info,
    "lock_screen": lock_screen,
    "shutdown": shutdown,
    "wait": wait,
}


def _spec(name: str, desc: str, props: dict, required: list) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}

SPECS: List[dict] = [
    _spec(
        "search_apps",
        "يدور على برنامج بالاسم في قائمة ابدأ ويرجع أقرب الأسماء. استخدمه قبل open_app لما متأكدش من الاسم بالظبط.",
        {"query": S, "limit": I},
        ["query"],
    ),
    _spec(
        "find_files",
        "يدور على ملف بالاسم في سطح المكتب والتنزيلات والمستندات ومجلد المستخدم. بيرجع المسارات.",
        {"query": S, "root": S, "limit": I},
        ["query"],
    ),
    _spec("open_app", "يفتح برنامج أو تطبيق على الجهاز بالاسم (مثال: notepad, chrome, calc).", {"name": S}, ["name"]),
    _spec("open_url", "يفتح لينك في المتصفح الافتراضي.", {"url": S}, ["url"]),
    _spec("type_text", "يكتب نص في المكان النشط (يدعم العربي).", {"text": S}, ["text"]),
    _spec("press_keys", "يضغط مفتاح أو اختصار، مثال: enter أو ctrl+s أو alt+tab.", {"keys": S}, ["keys"]),
    _spec("move_mouse", "يحرك الماوس لإحداثيات الشاشة.", {"x": I, "y": I, "duration": N}, ["x", "y"]),
    _spec(
        "click",
        "كليك بالماوس، ويقدر يحرك الماوس للإحداثيات الأول. double=true للنقر المزدوج.",
        {"x": I, "y": I, "button": S, "double": B},
        [],
    ),
    _spec("screenshot", "يصوّر الشاشة ويرجعها للموديل لو الموديل بيشوف صور.", {}, []),
    _spec(
        "read_screen",
        "يقرا الشاشة: النوافذ المفتوحة والنافذة اللي قدام المستخدم + صورة الشاشة. استخدمه قبل أي دوس.",
        {},
        [],
    ),
    _spec("read_file", "يقرأ محتوى ملف نصي من مسار على الجهاز.", {"path": S}, ["path"]),
    _spec(
        "write_file",
        "يكتب نص في ملف (وينشئ الفولدرات لو مش موجودة). append=true يضيف لآخر الملف.",
        {"path": S, "content": S, "append": B},
        ["path", "content"],
    ),
    _spec("list_files", "يعرض محتويات فولدر.", {"path": S}, ["path"]),
    _spec("move_file", "ينقل أو يعيد تسمية ملف/فولدر.", {"src": S, "dst": S}, ["src", "dst"]),
    _spec("delete_file", "يحذف ملف أو فولدر نهائيًا. أداة خطيرة تحتاج تأكيد المستخدم.", {"path": S}, ["path"]),
    _spec("run_shell", "يشغّل أمر في الـshell (cmd على ويندوز). أداة خطيرة تحتاج تأكيد.", {"command": S}, ["command"]),
    _spec("clipboard_get", "يقرأ اللي في الكليبورد.", {}, []),
    _spec("clipboard_set", "يحط نص في الكليبورد.", {"text": S}, ["text"]),
    _spec("system_info", "وقت الجهاز، النهاردة إيه، البطارية، المساحة الفاضية.", {}, []),
    _spec("lock_screen", "يقفل الجهاز.", {}, []),
    _spec(
        "shutdown",
        "إغلاق أو إعادة تشغيل الجهاز بعد 60 ثانية، أو إلغاء الأمر. خطيرة تحتاج تأكيد.",
        {"mode": {"type": "string", "enum": ["shutdown", "restart", "cancel"]}},
        ["mode"],
    ),
    _spec("wait", "يستنى عدد ثواني (بحد أقصى 60).", {"seconds": N}, ["seconds"]),
]




def is_readonly(name: str) -> bool:
    return name in READONLY


def execute(name: str, args: dict) -> dict:
    """ينفذ أداة ويرجع dict فيه ok و result و display (و image لو موجودة)."""
    func = IMPL.get(name)
    if func is None:
        return {"ok": False, "result": None, "display": f"أداة غير معروفة: {name}", "verified": False}
    if not isinstance(args, dict):
        args = {}
    try:
        return func(**args)
    except ToolError as exc:
        return {"ok": False, "result": None, "display": str(exc), "verified": False}
    except TypeError as exc:
        return {"ok": False, "result": None, "display": f"وسايط الأداة {name} غلط: {exc}", "verified": False}
    except Exception as exc:  # noqa: BLE001 - أي خطأ لازم يرجع للموديل مش يوقع البرنامج
        return {"ok": False, "result": None, "display": f"الأداة {name} فشلت: {exc}", "verified": False}


def describe_call(name: str, args: dict) -> str:
    """وصف عربي مقروء للحركة قبل تنفيذها، بيظهر في نافذة التأكيد."""
    try:
        pretty = json.dumps(args, ensure_ascii=False, indent=2)
    except Exception:
        pretty = str(args)
    labels = {
        "delete_file": "حذف ملف/فولدر نهائيًا",
        "run_shell": "تشغيل أمر في الـshell",
        "shutdown": "إغلاق/إعادة تشغيل الجهاز",
        "click": "كليك أعمى من غير إحداثيات (مكان الماوس الحالي)",
    }
    label = labels.get(name, name)
    return f"{label}\n\nالأداة: {name}\nالمعطيات:\n{pretty}"
