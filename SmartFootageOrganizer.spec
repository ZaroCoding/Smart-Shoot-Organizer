# -*- mode: python ; coding: utf-8 -*-
VERSION = open('VERSION', encoding='utf-8').read().strip()


a = Analysis(
    ['photo_organizer.py'],
    pathex=[],
    binaries=[],
    datas=[('app_icon.ico', '.'), ('VERSION', '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'IPython', 'pytest', 'PyQt5', 'PyQt6', 'PySide6', 'numpy.testing', 'tkinter.test', 'test'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f'SmartFootageOrganizer_v{VERSION}',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app_icon.ico'],
)
