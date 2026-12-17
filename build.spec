# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec — 视频下载器
跨平台：macOS 出 .app，Windows 出 .exe
使用系统 Chrome，无需打包浏览器。
"""

import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = []
datas += collect_data_files('customtkinter')
datas += collect_data_files('playwright')
datas += collect_data_files('PIL')
datas += collect_data_files('certifi')

for f in ['core.py', 'douyin.py', 'wechat_channels.py', 'gui.py', 'main.py']:
    datas += [(f, '.')]

hiddenimports = []
hiddenimports += collect_submodules('customtkinter')
hiddenimports += collect_submodules('playwright')
hiddenimports += ['requests', 'urllib3', 'certifi', 'charset_normalizer', 'idna', 'PIL', 'PIL._tkinter_finder']

a = Analysis(
    ['boot.py'],
    pathex=[os.path.dirname(os.path.abspath(SPEC))],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=['tkinter.test', 'test', 'unittest', 'pydoc'],
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='视频下载器',
    debug=False,
    strip=False,
    upx=True,
    console=False,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name='VideoDownloader')

# macOS 额外打包 .app
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='视频下载器.app',
        bundle_identifier='com.lingxi.video-downloader',
        info_plist={
            'CFBundleDisplayName': '视频下载器',
            'CFBundleName': '视频下载器',
            'CFBundleShortVersionString': '1.0.0',
            'NSHighResolutionCapable': True,
            'LSMinimumSystemVersion': '10.14',
        },
    )
