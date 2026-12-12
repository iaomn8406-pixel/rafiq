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


def shape(text: str) -> str:
    return visual(reshape(str(text)))
