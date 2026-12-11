"""اللصق والنسخ في أي خانة إدخال: Ctrl+V وShift+Insert وكليك يمين، مع تنضيف القيمة."""
from __future__ import annotations

FG = "#e8eefc"
PANEL = "#161d2c"
ACCENT = "#3b82f6"


def sanitize_value(text) -> str:
    """ينضف أي قيمة ملزوقة: يشيل المسافات والسطور والرموز المخفية."""
    if text is None:
        return ""
    cleaned = str(text)
    for hidden in ("\u200b", "\u200e", "\u200f", "\ufeff", "\u00a0", "\u2028", "\u2029"):
        cleaned = cleaned.replace(hidden, "")
    return "".join(cleaned.split())


def _clipboard_text(widget) -> str:
    try:
        return widget.clipboard_get()
    except Exception:
        return ""


def paste_into(widget) -> str:
    """يلزق محتوى الحافظة في الخانة (بعد تنضيفه من السطور والمسافات الزايدة)."""
    text = sanitize_value(_clipboard_text(widget))
    if not text:
        return "break"
    try:
        if widget.selection_present():
            widget.delete("sel.first", "sel.last")
        widget.insert("insert", text)
        widget.icursor("insert")
    except Exception:
        return "break"
    return "break"


def copy_from(widget) -> str:
    try:
        if widget.selection_present():
            widget.clipboard_clear()
            widget.clipboard_append(widget.selection_get())
    except Exception:
        pass
    return "break"


def select_all(widget) -> str:
    try:
        widget.selection_range(0, "end")
        widget.icursor("end")
    except Exception:
        pass
    return "break"


def attach_paste(widget, menu_labels=("لصق", "نسخ", "تحديد الكل")) -> None:
    """Ctrl+V وShift+Insert وكليك يمين بقائمة لصق/نسخ/تحديد الكل على أي خانة."""
    widget.bind("<Control-v>", lambda _e: paste_into(widget))
    widget.bind("<Control-V>", lambda _e: paste_into(widget))
    widget.bind("<Shift-Insert>", lambda _e: paste_into(widget))
    widget.bind("<Control-c>", lambda _e: copy_from(widget))
    widget.bind("<Control-C>", lambda _e: copy_from(widget))
    widget.bind("<Control-x>", lambda _e: copy_from(widget))
    widget.bind("<Control-a>", lambda _e: select_all(widget))
    widget.bind("<Control-A>", lambda _e: select_all(widget))
    widget.bind("<Button-3>", lambda e: _popup_menu(widget, e, menu_labels))


def _popup_menu(widget, event, labels) -> str:
    import tkinter as tk

    menu = tk.Menu(widget, tearoff=0, bg=PANEL, fg=FG, activebackground=ACCENT, activeforeground="white")
    paste_label, copy_label, all_label = labels
    menu.add_command(label=shape(paste_label), command=lambda: paste_into(widget))
    menu.add_command(label=shape(copy_label), command=lambda: copy_from(widget))
    menu.add_separator()
    menu.add_command(label=shape(all_label), command=lambda: select_all(widget))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()
    return "break"
