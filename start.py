#!/usr/bin/env python3
"""
视频下载器启动脚本
直接运行即可打开图形界面。
"""

import sys
import os
from pathlib import Path

# 切换到脚本所在目录
os.chdir(Path(__file__).resolve().parent)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gui import main

if __name__ == "__main__":
    main()
