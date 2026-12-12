"""تشكيل الحروف العربية وترتيبها البصري من غير أي مكتبة خارجية.

tkinter بيرسم النص من الشمال لليمين، فالعربي لازم يتشكّل (تتصل حروفه) ويتقلب ترتيبه
بصريًا قبل العرض. كل الحساب هنا مبني على جداول Unicode نفسه، فمفيش أي مكتبة تتنسى في التغليف.
"""
from __future__ import annotations

import unicodedata

FORMS: dict = {}
LIGATURES: dict = {}
TRANSPARENT = set("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0670")

RTL_RANGES = ((0x0590, 0x05FF), (0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF), (0xFB1D, 0xFB4F), (0xFE70, 0xFEFF))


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


def is_rtl(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in RTL_RANGES)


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


def base_is_rtl(line: str) -> bool:
    """اتجاه السطر من أول حرف له اتجاه حقيقي (بندور على العربي/اللاتيني ونتجاهل الرموز والأرقام).

    قبل كده كان أول رمز زي «●» أو رقم هو اللي بيحدد الاتجاه، فسطر زي
    «● مش متجربة — دوس» كان بيتقلب غلط وكل كلمة تطلع معكوسة.
    """
    for ch in str(line or ""):
        kind = unicodedata.bidirectional(ch)
        if kind in ("R", "AL"):
            return True
        if kind == "L":
            return False
    return True


def _runs(line: str) -> list:
    runs = []
    for ch in line:
        rtl = is_rtl(ch)
        if runs and runs[-1][0] == rtl:
            runs[-1][1].append(ch)
        else:
            runs.append((rtl, [ch]))
    return runs


def visual_line(line: str) -> str:
    if not line or not any(is_rtl(ch) for ch in line):
        return line
    runs = _runs(line)
    ordered = list(reversed(runs)) if base_is_rtl(line) else runs
    parts = []
    for rtl, chars in ordered:
        parts.append("".join(reversed(chars)) if rtl else "".join(chars))
    return "".join(parts)


def visual(text: str) -> str:
    return "\n".join(visual_line(line) for line in str(text).split("\n"))


# هل الـwidget بيرتب العربي بنفسه (bidi)؟ لو أيوه، إحنا نعمل التشكيل بس ونسيبه هو يرتب.
# الافتراضي False لأن Tk 8.6 على ويندوز غالبًا بيرسم من الشمال لليمين زي ما هو.
_WIDGET_REORDERS = False


def set_widget_reorders(value: bool) -> None:
    """بتتظبط مرة واحدة عند بداية التشغيل من نتيجة probe_widget_reorders."""
    global _WIDGET_REORDERS
    _WIDGET_REORDERS = bool(value)


def widget_reorders() -> bool:
    return _WIDGET_REORDERS


MIRROR = {
    "(": ")", ")": "(",
    "[": "]", "]": "[",
    "{": "}", "}": "{",
    "<": ">", ">": "<",
    "\u00ab": "\u00bb", "\u00bb": "\u00ab",   # « »
}


def mirror(text: str) -> str:
    """يعكس الأقواس والعلامات في السطر العربي — زي ما محرك bidi بيعمل."""
    return "".join(MIRROR.get(ch, ch) for ch in text)


_SHAPED = __import__("re").compile(r"[\ufe70-\ufeff]")


def display(text: str) -> str:
    """النص اللي بيتحط في الـwidget: تشكيل + ترتيب بصري + عكس الأقواس.

    Tk على ويندوز بيرسم الحروف بالترتيب اللي بيدخله من الشمال لليمين من غير
    أي ترتيب عربي، فإحنا اللي بنعمل التشكيل والترتيب، وبعدهم بنعكس الأقواس
    والعلامات عشان تطلع في الناحية الصح زي أي محرك bidi.
    """
    raw = str(text)
    if _SHAPED.search(raw):
        return raw  # متشكّل ومرتب قبل كده — متنلمسوش تاني (idempotent)
    shaped = reshape(raw)
    ordered = visual(shaped)
    return mirror(ordered) if base_is_rtl(raw) else ordered


def shape(text: str) -> str:
    """اختصار قديم لـdisplay (كل الواجهة بتنادي عليه)."""
    return display(str(text))


def probe_widget_reorders(widget) -> bool:
    """بيقيس بنفسه: الـwidget بيرتب العربي ولا بيرسمه من الشمال لليمين؟

    بنحط حرفين عربيين وبنسأل Tk عن مكان كل واحد على الشاشة. لو الحرف الأول
    (اللي المفروض يبقى على اليمين في العربي) طلع على شمال التاني، يبقى الـwidget
    مش بيرتب، وإحنا اللي لازم نرتب.
    """
    verdict = False
    try:
        widget.delete("probe.start", "probe.end")
        widget.insert("end", "اب\nAB", "probe")
        widget.update_idletasks()
        first = widget.bbox("end-2l")
        second = widget.bbox("end-2l+1c")
        ctrl_first = widget.bbox("end-1l")
        ctrl_second = widget.bbox("end-1l+1c")
        widget.delete("end-2l", "end")
        widget.update_idletasks()
        control_ok = bool(ctrl_first and ctrl_second and ctrl_first[0] < ctrl_second[0])
        if first and second and control_ok:
            verdict = first[0] > second[0]
    except Exception:
        verdict = False
    set_widget_reorders(verdict)
    return verdict
