# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

root = Path(SPECPATH)
binaries = []
for _tool in ("ffmpeg.exe", "ffprobe.exe"):
    _source = root / "bin" / _tool
    if not _source.is_file():
        raise SystemExit(f"Missing bundled tool: {_source}")
    binaries.append((str(_source), "bin"))

# The conda environment keeps these runtime DLLs in Library\bin rather than next
# to the Python extension modules. PyInstaller's dependency scanner does not add
# Library\bin to its search path when the build shell is not conda-activated, so
# collect the DLLs required by sqlite3 / ctypes / hashlib / lzma / bz2 / ssl.
_conda_bin = Path(sys.prefix) / "Library" / "bin"
for _dll in ("sqlite3.dll", "liblzma.dll", "libbz2.dll", "libcrypto-3-x64.dll",
             "libssl-3-x64.dll", "ffi-8.dll"):
    _source = _conda_bin / _dll
    if _source.is_file():
        binaries.append((str(_source), "."))

a = Analysis(
    ["main.py"],
    pathex=[str(root)],
    binaries=binaries,
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PIL", "numpy", "pytest", "matplotlib"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GlassPlayer",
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
    icon=str(root / "assets" / "glassplayer.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GlassPlayer",
)
