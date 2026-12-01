# -*- mode: python ; coding: utf-8 -*-
# Onedir bundle. pack_single_exe.py wraps this folder into one exe that
# unpacks once and reuses the cache. upx is off: it slows the build, slows
# the first unpack, and makes Defender stare at the file.

import uiautomation
from pathlib import Path

_uia_bin = Path(uiautomation.__file__).resolve().parent / "bin"
_uia_dlls = [(str(p), "uiautomation/bin") for p in sorted(_uia_bin.glob("*.dll"))]


excludes = [
    "unittest",
    "pydoc",
    "doctest",
    "pdb",
    "lib2to3",
    "ensurepip",
    "venv",
    "distutils",
    "xmlrpc",
    "tkinter.test",
    "pytest",
    "setuptools",
    "pip",
    "numpy",
    "PIL.ImageQt",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=_uia_dlls,
    hiddenimports=["uiautomation", "comtypes", "comtypes.client"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VaultPass",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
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
    name="VaultPass",
)
