"""فهم جملة المستخدم كوحدة واحدة: البرنامج + الفعل + العنصر + الجزء اللي مش واضح.

منطق نقي (من غير شاشة ومن غير مكتبات) عشان يتختبر لوحده، والجملة المخلوطة
عربي/إنجليزي بتتقري زي ما هي. لو فيه جزء مش مفهوم بنسأل سؤال واحد بدل ما ننفذ نص الكلام.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List

OPEN = "OPEN"
SEARCH = "SEARCH"
TYPE = "TYPE"
READ = "READ"
URL = "URL"
PLAY = "PLAY"

ACTION_AR = {
    OPEN: "أفتح",
    SEARCH: "أدور على",
    TYPE: "أكتب",
    READ: "أقرا الشاشة",
    URL: "أشغّل لينك",
    PLAY: "أشغّل",
}

# برامج شايعة على ويندوز (إنجليزي وعربي) — بتتقري من نص المستخدم قبل أي تنفيذ.
KNOWN_APPS = (
    "google chrome", "chrome", "كروم", "microsoft edge", "edge", "firefox", "فايرفوكس",
    "notepad", "المفكرة", "مفكرة", "word", "وورد", "microsoft word", "excel", "اكسل", "إكسل",
    "powerpoint", "بوربوينت", "visual studio code", "vs code", "vscode", "كود",
    "calculator", "الحاسبة", "حاسبة", "الآلة الحاسبة", "file explorer", "explorer", "الملفات",
    "settings", "الإعدادات", "اعدادات", "paint", "الرسام", "رسام", "camera", "الكاميرا", "كاميرا",
    "spotify", "سبوتيفاي", "youtube", "يوتيوب", "telegram", "تليجرام", "whatsapp", "واتساب",
    "discord", "ديسكورد", "outlook", "أوتلوك", "task manager", "مهام", "terminal", "التيرمنال",
    "cmd", "powershell", "winrar", "7zip", "vlc", "فلام", "photos", "الصور",
)

OPEN_KEYS = ("افتح", "افتحلي", "افتحي", "شغل", "ادخل", "اقفل", "open", "launch", "start")
SEARCH_KEYS = ("دور", "ابحث", "بحث", "هات", "جيب", "لاقي", "search", "find", "look")
TYPE_KEYS = ("اكتب", "اكتبي", "write", "type")
READ_KEYS = ("اقرا", "اقرأ", "read", "الشاشه", "screen")
URL_KEYS = ("لينك", "رابط", "url", "link", "site", "website", "موقع")
PLAY_KEYS = ("شغل", "شغلي", "سمع", "سمعني", "play", "song", "اغنيه", "اغنية", "فيديو", "video", "موسيقي", "موسيقى")

ITEM_LEAD = (
    "اغنيه", "اغنية", "song", "track", "فيديو", "video", "مقطع", "اسمه", "اسمها", "اسم",
    "بتاع", "بتاعة", "عن", "على", "ل", "ملف", "file", "فولدر", "folder", "برنامج", "app",
)

NEUTRAL = ("رساله", "رسالة", "message", "messages", "sms", "شات", "chat", "مكالمه", "مكالمة", "call")

VERBISH = (
    "اعمل", "اعملي", "ظبط", "ظبطلي", "خلي", "كمل", "رتب", "نضف", "جرب", "حاول", "شوف", "بص",
    "ضيف", "امسح", "احذف", "انقل", "ابعت", "بعت", "حول", "غير", "سجل",
)

FILLER = (
    "عشان", "علشان", "عايز", "عاوز", "عايزه", "من", "في", "ف", "على", "علي", "الى", "إلى",
    "ل", "يا", "رفيق", "كده", "دلوقتي", "بليز", "please", "now", "المهم", "وكمان", "و",
    "بعدين", "ثم", "بعد", "كمان", "لو", "سمحت", "ممكن", "لي", "عندي", "عندك", "ال",
    # كلام أوامر شائع على الديسكتوب (مش طلب تاني)
    "قولي", "قول", "ايه", "اللي", "اللى", "شايف", "حاليا", "نافذه", "نشطه", "نشيطه",
    "سطح", "المكتب", "مكتب", "الجهاز", "جهاز", "الكمبيوتر", "كمبيوتر", "بس", "براحتك",
    "روح", "اذهب", "انتقل", "فيه", "فيها", "عليه", "عليها",
    # كلمات وقت وأشياء مالهاش أداة على الديسكتوب
    "نص", "ساعه", "ساعات", "دقيقه", "دقايق", "ثانيه", "ثواني", "واي", "فاي", "wifi", "شبكه",
)

_TASHKEEL = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_NON_WORD = re.compile(r"[^\w\u0600-\u06ff]+", re.UNICODE)
_SPACES = re.compile(r"\s+")


def norm(text: str) -> str:
    """توحيد النص: حروف صغيرة، من غير تشكيل، أ/إ/آ = ا، ى = ي، ة = ه."""
    s = str(text or "").lower()
    s = _TASHKEEL.sub("", s)
    for src, dst in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ى", "ي"), ("ة", "ه"),
                     ("ؤ", "و"), ("ئ", "ي"), ("\u0640", "")):
        s = s.replace(src, dst)
    s = _NON_WORD.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def bare(word: str) -> str:
    """يشيل «ال»/«لل» من أول الكلمة عشان «المفكرة» تساوي «مفكرة» و«للإعدادات» تساوي «اعدادات»."""
    w = norm(word)
    if len(w) > 4 and w.startswith("لل"):
        return w[2:]
    if len(w) > 3 and w.startswith("ال"):
        return w[2:]
    return w


def variants(word: str) -> List[str]:
    """الكلمة ومعاها نسخة من غير واو العطف."""
    w = bare(word)
    out = [w]
    if len(w) > 3 and w.startswith("و"):
        out.append(w[1:])
    return out


def bare_text(text: str) -> str:
    return " ".join(bare(t) for t in norm(text).split())


def has(text: str, keys: Iterable[str]) -> bool:
    n = norm(text)
    return any(norm(k) in n for k in keys if k)


@dataclass
class Parsed:
    """نتيجة الفهم: البرنامج، الفعل، العنصر، والجزء اللي مش واضح."""

    app: str = ""
    action: str = ""
    item: str = ""
    unclear: str = ""
    understood_ar: str = ""
    raw: str = ""
    app_names: List[str] = field(default_factory=list)

    def needs_question(self) -> bool:
        return bool(self.unclear)

    def found(self) -> bool:
        return bool(self.app or self.action or self.item)

    def question(self) -> str:
        """سؤال واحد بس، باللي فهمناه والجزء اللي مش واضح."""
        if self.understood_ar:
            head = f"فهمت إنك عايز {self.understood_ar}"
        else:
            head = "مش فاهم الطلب كويس"
        return f"{head}، والجزء التاني «{self.unclear}» مش واضح. تقصد إيه بالظبط؟"


def parse(text: str, app_names: Iterable[str] | None = None) -> Parsed:
    """يفهم الجملة كلها كوحدة واحدة. app_names: أسماء البرامج الحقيقية على الجهاز."""
    p = Parsed(raw=str(text or "").strip())
    if not p.raw:
        return p
    n = norm(p.raw)
    nb = bare_text(p.raw)

    candidates: List[str] = list(KNOWN_APPS)
    for a in app_names or ():
        name = str(a or "").strip()
        if len(norm(name)) > 1:
            candidates.append(name)
            p.app_names.append(name)

    # 1) البرنامج: أطول تطابق
    best = ""
    best_pos = 10 ** 6
    best_len = 0
    for cand in candidates:
        nc = bare_text(cand)
        if len(nc) < 3:
            continue
        pos = _phrase_pos(nb, nc)
        if pos < 0:
            continue
        if pos < best_pos or (pos == best_pos and len(nc) > best_len):
            best, best_pos, best_len = cand, pos, len(nc)
    p.app = _title_case(best)

    # 2) العنصر
    p.item = find_item(p.raw, n, p.app)

    # 3) الفعل
    play = has(n, PLAY_KEYS)
    search = has(n, SEARCH_KEYS)
    type_ = has(n, TYPE_KEYS)
    read = has(n, READ_KEYS)
    url = has(n, URL_KEYS)
    open_ = has(n, OPEN_KEYS)
    if url and (_find_url(p.raw) or not play):
        p.action = URL
    elif play and (p.item or not p.app):
        p.action = PLAY
    elif type_:
        p.action = TYPE
    elif read:
        p.action = READ
    elif search:
        p.action = SEARCH
    elif open_:
        p.action = OPEN

    if p.action == TYPE and not p.item:
        p.item = _after_keyword(p.raw, TYPE_KEYS)

    # 4) الجزء اللي مش واضح (بنسأل بس لو ده أمر مفهوم فيه جزء غامض — مش على سؤال)
    p.unclear = leftover(n, p)
    if not p.action or looks_like_question(p.raw):
        p.unclear = ""

    # 5) صياغة «فهمت»
    p.understood_ar = _understood(p)
    return p


def _contains_phrase(haystack: str, needle: str) -> bool:
    return _phrase_pos(haystack, needle) >= 0


def _phrase_pos(haystack: str, needle: str) -> int:
    """مكان أول ظهور للاسم ككلمة كاملة، أو -1."""
    if not needle:
        return -1
    marker = f" {needle} "
    pos = f" {haystack} ".find(marker)
    return -1 if pos < 0 else pos


def _title_case(text: str) -> str:
    if not text:
        return ""
    if re.fullmatch(r"[a-z0-9 .&'-]+", text):
        return " ".join(w[:1].upper() + w[1:] for w in text.split() if w)
    return text


def _after_keyword(raw: str, keys: Iterable[str]) -> str:
    """النص اللي بعد كلمة زي «اكتب» — هو اللي هيتكتب فعلاً."""
    words = str(raw or "").split()
    for i, word in enumerate(words):
        if any(bare(k) and bare(k) in bare(word) for k in keys):
            tail = " ".join(words[i + 1 :]).strip(" :،.\"'«»")
            for lead in ("في النافذة النشطة", "في المكان النشط", "هنا", "دلوقتي", "فيه", "فيها"):
                if tail.startswith(lead):
                    tail = tail[len(lead) :].strip(" :،.")
            return tail
    return ""


def _find_url(text: str) -> str:
    m = re.search(r"https?://\S+", str(text or ""))
    return m.group(0).rstrip(".,،)") if m else ""


def find_item(raw: str, n: str, app: str) -> str:
    """اسم العنصر: لينك، أو اللي بعد النقطتين، أو بين علامات تنصيص، أو كلمات إنجليزي، أو بعد كلمة دلالة."""
    url = _find_url(raw)
    if url:
        return url
    if ":" in raw:
        tail = raw.split(":", 1)[1].strip().strip("«»\"'")
        if tail:
            return tail
    for left, right in (("«", "»"), ("\"", "\""), ("'", "'"), ("“", "”"), ("(", ")")):
        a = raw.find(left)
        b = raw.find(right, a + 1) if a >= 0 else -1
        if a >= 0 and b > a + 1:
            cand = raw[a + 1 : b].strip()
            if cand:
                return cand

    app_words = bare_text(app).split()

    latin = [
        w for w in n.split()
        if re.fullmatch(r"[a-z0-9'&-]+", w) and len(w) > 1 and re.search(r"[a-z]", w)
    ]
    latin = [w for w in latin if w not in app_words]
    cleaned = [w for w in latin if not is_action_word(w) and not is_filler(w)]
    if cleaned:
        cand = " ".join(cleaned).strip()
        if len(cand) > 1:
            return cand

    tokens = bare_text(raw).split()
    for i, token in enumerate(tokens[:-1]):
        if not any(token == bare(k) for k in ITEM_LEAD):
            continue
        parts = []
        for word in tokens[i + 1 : i + 6]:
            if word in app_words or is_action_word(word):
                break
            if is_filler(word) or any(word == bare(k) for k in ITEM_LEAD):
                continue
            parts.append(word)
        cand = " ".join(parts).strip()
        if len(cand) > 1:
            return cand
    return ""


def leftover(n: str, p: Parsed) -> str:
    """الكلام اللي فضل بعد شيل البرنامج والفعل والعنصر والحشو — لو معناه حاجة يبقى مش مفهوم."""
    app_words = set(bare_text(p.app).split())
    item_words = set(bare_text(p.item).split())
    rest: List[str] = []
    words = n.split()
    for index, word in enumerate(words):
        w = bare(word)
        if not w or w in app_words or w in item_words:
            continue
        if is_filler(w) or is_action_word(w):
            continue
        if any(any(v == bare(k) for v in variants(w)) for k in ITEM_LEAD):
            continue
        if any(norm(k) in w for k in NEUTRAL):
            continue
        if re.fullmatch(r"[\d:./-]+", w):
            continue
        # فعل الأمر في أول الجملة هو الطلب نفسه، مش جزء مش مفهوم
        if index == 0 and any(bare(k) in v for k in VERBISH for v in variants(w)):
            continue
        rest.append(w)
    if not rest:
        return ""
    verbish = any(any(bare(k) in v for k in VERBISH) for w in rest for v in variants(w))
    if len(rest) < 2 and not verbish:
        return ""
    out = " ".join(rest).strip()
    return out[:60] + "…" if len(out) > 60 else out


def is_action_word(word: str) -> bool:
    w = bare(word)
    if not w:
        return False
    return any(
        bare(k) and bare(k) in w
        for group in (PLAY_KEYS, SEARCH_KEYS, OPEN_KEYS, TYPE_KEYS, READ_KEYS, URL_KEYS)
        for k in group
    )


def is_filler(word: str) -> bool:
    w = bare(word)
    if not w:
        return True
    return any(v == bare(f) for f in FILLER for v in variants(w))


QUESTION_STARTS = (
    "ايه", "إيه", "ايه؟", "ليه", "لماذا", "امتي", "إمتى", "فين", "كام", "هل", "مين", "ازاي",
    "إزاي", "عايز ايه", "what", "why", "when", "where", "how", "who", "which", "is", "are",
    "do", "does", "can", "could", "should", "would",
)


def looks_like_question(text: str) -> bool:
    """سؤال مش أمر: مش بنسأل عليه سؤال تاني، بنجاوب."""
    raw = str(text or "").strip()
    if not raw:
        return False
    if raw.endswith("?") or raw.endswith("؟"):
        return True
    first = bare(raw.split()[0]) if raw.split() else ""
    return any(first == bare(q) for q in QUESTION_STARTS)


def _understood(p: Parsed) -> str:
    parts: List[str] = []
    if p.app:
        parts.append(f"تفتح {p.app}" if p.action in ("", OPEN, PLAY, TYPE) else p.app)
    if p.action == PLAY and p.item:
        parts.append(f"تشغل «{p.item}»")
    elif p.item:
        parts.append(f"تدور على «{p.item}»")
    elif p.action and not p.app:
        parts.append(ACTION_AR.get(p.action, p.action))
    if not parts:
        return ""
    return " و".join(parts)
