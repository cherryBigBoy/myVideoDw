#!/usr/bin/env python3
"""
启动引导
========
打包后的入口：直接启动 GUI。
使用系统已安装的 Chrome，无需下载任何额外依赖。
"""

import sys
from pathlib import Path


def main():
    base_dir = Path(__file__).resolve().parent
    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))

    from gui import main as gui_main
    gui_main()


if __name__ == "__main__":
    main()
