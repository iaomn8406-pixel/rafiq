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


def main() -> int:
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
