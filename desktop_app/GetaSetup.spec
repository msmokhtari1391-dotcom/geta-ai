# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['installer_app.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/geta.ico', 'assets'), ('assets/geta_logo.png', 'assets'), ('assets/MicrosoftEdgeWebview2Setup.exe', 'assets'), ('dist/Geta.exe', 'payload')],
    hiddenimports=['PyQt6.sip'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='GetaSetup',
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
    icon=['assets/geta.ico'],
)
