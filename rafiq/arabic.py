"""عرض النص العربي: بنسلّم النص زي ما هو، وtkinter/ويندوز هو اللي بيشكّله ويرتبه.

التجربة الحقيقية على ويندوز (`--text-probe`: نفس الجملة في Label وButton، مرة خام
ومرة بعد المعالجة) أثبتت إن ويندوز بيرسم العربي صح من النص الخام: بيوصل الحروف
ويرتب السطر ويعكس الأقواس. أي معالجة زيادة (reshape أو bidi) بتلخبطه.

عشان كده `display()` بترجّع النص زي ما هو، وكل widget بياخد النص من مسار واحد
(`textui`). الملف ده لسه فيه `reshape` كأداة مساعدة للاختبارات والتشخيص بس.
"""
from __future__ import annotations

import re
import unicodedata

FORMS: dict = {}
LIGATURES: dict = {}
TRANSPARENT = set("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0670")

def _build_tables() -> None:
    for cp in range(0xFE70, 0xFF00):
        decomposition = unicodedata.decomposition(chr(cp))
        if not decomposition:
            continue
        parts = decomposition.split()
        if not parts or not parts[0].startswith("<"):
            continue
        form = parts[0].strip("<>")
        bases = [int(p, 16) for p in parts[1:]]
        if len(bases) == 1:
            FORMS.setdefault(chr(bases[0]), {})[form] = chr(cp)
        elif len(bases) == 2:
            LIGATURES.setdefault((chr(bases[0]), chr(bases[1])), {})[form] = chr(cp)


_build_tables()


def _joins_prev(ch: str) -> bool:
    forms = FORMS.get(ch, {})
    return "final" in forms or "medial" in forms


def _joins_next(ch: str) -> bool:
    forms = FORMS.get(ch, {})
    return "initial" in forms or "medial" in forms


def _neighbour(text: str, index: int, step: int):
    i = index + step
    while 0 <= i < len(text):
        if text[i] not in TRANSPARENT:
            return text[i]
        i += step
    return ""


def reshape(text: str) -> str:
    if not text:
        return text
    out = []
    i = 0
    total = len(text)
    while i < total:
        ch = text[i]
        if ch not in FORMS:
            out.append(ch)
            i += 1
            continue

        prev = _neighbour(text, i, -1)
        nxt = _neighbour(text, i, 1)
        prev_joins = bool(prev) and _joins_next(prev)
        next_joins = bool(nxt) and _joins_prev(nxt)

        if nxt and (ch, nxt) in LIGATURES:
            ligature = LIGATURES[(ch, nxt)]
            out.append(ligature.get("final" if prev_joins else "isolated", ch))
            i += 2
            continue

        forms = FORMS[ch]
        if prev_joins and next_joins and "medial" in forms:
            out.append(forms["medial"])
        elif prev_joins and "final" in forms:
            out.append(forms["final"])
        elif next_joins and "initial" in forms:
            out.append(forms["initial"])
        else:
            out.append(forms.get("isolated", ch))
        i += 1
    return "".join(out)


_SHAPED = re.compile(r"[\ufe70-\ufeff]")


def _standard_display(text: str) -> str:
    """الترتيب الصح بالطريقة المعيارية: arabic_reshaper + python-bidi."""
    import arabic_reshaper
    from bidi.algorithm import get_display

    return get_display(arabic_reshaper.reshape(text))


RLM = "\u200f"


def display(text: str) -> str:
    """النص اللي بيتحط في أي widget: زي ما هو، plus RLM لو السطر بيبدأ بحرف محايد.

    Tk على ويندوز بيشكّل العربي ويرتبه بنفسه (اتأكدنا بالتجربة --text-probe)، فأي
    معالجة من عندنا بتعمل ترتيب مزدوج وتقلب النص. اللي محتاجينه بس: لو السطر فيه
    عربي وبيبدأ برمز محايد (●، رقم، قوس) اتجاه الفقرة بيبقى LTR والنقطة تروح الشمال،
    فبنحط RLM (علامة من اليمين لليسار) في الأول عشان الفقرة تبقى RTL من غير أي تشكيل.
    """
    raw = str(text)
    if not raw:
        return raw
    first = next((ch for ch in raw if not ch.isspace()), "")
    if first and unicodedata.bidirectional(first) not in ("R", "AL"):
        if any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in raw):
            return RLM + raw
    return raw


def shape(text: str) -> str:
    """اختصار قديم لـdisplay (كل الواجهة بتنادي عليه)."""
    return display(str(text))


def libraries_ok() -> bool:
    try:
        import arabic_reshaper  # noqa: F401
        from bidi.algorithm import get_display  # noqa: F401

        return True
    except Exception:
        return False
