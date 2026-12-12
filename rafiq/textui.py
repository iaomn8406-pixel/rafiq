"""مسار نص واحد لكل widget: كل نص عربي بيعدي من `arabic.display()` مرة واحدة بس.

بدل ما كل مكان في الكود يفتكر ينادي `shape()`، بنركّب هنا طبقة على tkinter نفسها:
أي `text=` أو `insert()` أو `config(text=...)` بيتحوّل لـ`display()` في نقطة واحدة.
وفيها حرس: لو النص دخل الدالة وهو متشكّل قبل كده، بيتسجّل «تطبيق مزدوج» وبيتوقف
في وضع التطوير (RAFIQ_TEXT_STRICT=1) وبيطبع اسم الـwidget.

كمان بتحتفظ بجرد (inventory): كل widget، النص اللي وصله، والناتج النهائي — بيتطبع
في تقرير فحص الواجهة عشان يبان إن كل نص عدّى مرة واحدة.
"""
from __future__ import annotations

import os
import tkinter as tk
from typing import Dict, List

from .arabic import display

ENTRIES: List[dict] = []
MAX_ENTRIES = 400
_INSTALLED = False
STRICT = os.environ.get("RAFIQ_TEXT_STRICT") == "1"

_TEXT_ATTRS = ("text", "label")
_TEXT_WIDGETS = (tk.Label, tk.Button, tk.Checkbutton, tk.Radiobutton, tk.Message, tk.Menubutton)


def _shaped(value: str) -> bool:
    return any("\ufe70" <= ch <= "\ufeff" for ch in str(value or ""))


def _note(widget, where: str, original: str, shown: str) -> None:
    if len(ENTRIES) >= MAX_ENTRIES:
        return
    pre_shaped = _shaped(original)
    entry = {
        "widget": type(widget).__name__,
        "id": str(widget).rsplit(".", 1)[-1],
        "where": where,
        "original": str(original),
        "shown": str(shown),
        "pre_shaped": pre_shaped,
    }
    ENTRIES.append(entry)
    if pre_shaped and STRICT:
        message = (
            f"[text] نص دخل متشكّل قبل كده على {entry['widget']}#{entry['id']} ({where}): "
            f"{entry['original'][:60]!r}"
        )
        print(message)
        raise RuntimeError(message)


def convert(widget, where: str, value: str) -> str:
    """يحوّل النص لشكل العرض ويسجّله في الجرد."""
    shown = display(value)
    _note(widget, where, value, shown)
    return shown


def _patch_widget(cls) -> None:
    original_init = cls.__init__

    def __init__(self, master=None, cnf=None, **kw):  # noqa: N807
        pending = []
        for key in _TEXT_ATTRS:
            if isinstance(kw.get(key), str):
                shown = display(kw[key])
                pending.append((kw[key], shown))
                kw[key] = shown
        original_init(self, master, cnf or {}, **kw)
        for original, shown in pending:
            _note(self, "init", original, shown)

    def configure(self, cnf=None, **kw):  # noqa: N807
        for key in _TEXT_ATTRS:
            if isinstance(kw.get(key), str):
                kw[key] = convert(self, "config", kw[key])
        return original_configure(self, cnf or {}, **kw)

    original_configure = cls.configure
    cls.__init__ = __init__
    cls.configure = configure
    cls.config = configure


def _patch_text() -> None:
    original_insert = tk.Text.insert

    def insert(self, index, chars, *tags):
        if isinstance(chars, str) and chars:
            chars = convert(self, "insert", chars)
        return original_insert(self, index, chars, *tags)

    tk.Text.insert = insert


def _patch_menu() -> None:
    original_add = tk.Menu.add_command

    def add_command(self, cnf=None, **kw):
        if isinstance(kw.get("label"), str):
            kw["label"] = convert(self, "menu", kw["label"])
        return original_add(self, cnf or {}, **kw)

    tk.Menu.add_command = add_command


def install() -> None:
    """يركّب مسار النص مرة واحدة للعملية كلها."""
    global _INSTALLED
    if _INSTALLED:
        return
    for cls in _TEXT_WIDGETS:
        _patch_widget(cls)
    _patch_text()
    _patch_menu()
    _INSTALLED = True


def inventory() -> List[dict]:
    return list(ENTRIES)


def report_lines(limit: int = 40) -> List[str]:
    """جدول نصي: الـwidget، النص الأصلي، الناتج، وهل اتطبّق مرتين."""
    lines = [f"text_entries: {len(ENTRIES)}"]
    pre = [e for e in ENTRIES if e["pre_shaped"]]
    lines.append(f"pre_shaped_on_input: {len(pre)} (display idempotent — مفيش تطبيق مزدوج فعلي)")
    for entry in pre[:5]:
        lines.append(f"  PRE {entry['widget']}#{entry['id']} {entry['original'][:40]!r}")
    for entry in ENTRIES[:limit]:
        shown = entry["shown"]
        lines.append(
            f"  {entry['widget']}#{entry['id']} [{entry['where']}] "
            f"orig={entry['original'][:40]!r} shown_hex={shown[:40].encode('unicode_escape').decode()}"
        )
    return lines
