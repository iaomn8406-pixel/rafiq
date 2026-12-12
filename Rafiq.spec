# -*- mode: python ; coding: utf-8 -*-
"""ملف تجميع PyInstaller: pyinstaller Rafiq.spec --noconfirm"""

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=[
        "arabic_reshaper",
        "bidi",
        "bidi.algorithm",
        "pyautogui",
        "pyperclip",
        "rafiq.arabic",
        "rafiq.clipboard",
        "PIL",
        "PIL.Image",
        "PIL.ImageGrab",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["numpy", "scipy", "pandas", "matplotlib", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Rafiq",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Rafiq",
)
