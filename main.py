"""نقطة تشغيل رفيق."""
from __future__ import annotations

import sys


def _enable_dpi() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _selftest(path: str) -> int:
    """فحص سريع للنسخة المبنية: التشكيل العربي واللصق شغالين جوه الـexe؟"""
    from rafiq import __version__
    from rafiq.arabic import reshape, shape
    from rafiq.clipboard import attach_paste, paste_into, sanitize_value

    sample = "سلام عليكم"
    shaped = shape(sample)
    forms_only = all(0xFE70 <= ord(ch) <= 0xFEFF or ch.isspace() for ch in shaped)
    joined = reshape("بب")[0] != "ب"
    reordered = shaped != sample
    cleaned = sanitize_value("  sk-abc\n123\t ")

    class _Fake:
        def __init__(self) -> None:
            self.value = ""

        def clipboard_get(self):
            return "  sk-xyz\n"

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
    paste_ok = fake.value == "sk-xyz"
    try:
        attach_paste(fake)
        hooks_ok = True
    except Exception:
        hooks_ok = False

    report = [
        f"rafiq_version: {__version__}",
        f"python: {sys.version.split()[0]}",
        f"sample: {sample}",
        f"shaped_codepoints: {' '.join(f'U+{ord(c):04X}' for c in shaped)}",
        f"shape_forms_only: {forms_only}",
        f"shape_joins: {joined}",
        f"shape_reordered: {reordered}",
        f"shape_ok: {bool(forms_only and joined and reordered)}",
        f"sanitize: {cleaned}",
        f"paste_ok: {paste_ok}",
        f"paste_hooks: {'ok' if hooks_ok and paste_ok else 'broken'}",
    ]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(report) + "\n")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        index = sys.argv.index("--selftest")
        target = sys.argv[index + 1] if index + 1 < len(sys.argv) else "rafiq-selftest.txt"
        return _selftest(target)
    _enable_dpi()
    try:
        from rafiq.ui import launch
    except Exception as exc:  # pragma: no cover
        print(f"مش قادر أشغّل الواجهة: {exc}")
        print("لو الرسالة فيها tkinter: نزّل Python من python.org واختار tcl/tk في التنصيب.")
        return 1
    return launch()


if __name__ == "__main__":
    raise SystemExit(main())
