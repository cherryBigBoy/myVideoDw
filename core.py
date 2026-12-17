#!/usr/bin/env python3
"""
视频下载器核心模块
==================
提供平台抽象基类、Cookie 管理、通用工具函数。
"""

import json
import os
import re
import time
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page

# ============================================================
# 常量
# ============================================================

APP_DIR = Path(__file__).resolve().parent
COOKIE_DIR = APP_DIR / "cookies"
DOWNLOAD_DIR = Path.home() / "Downloads" / "videos"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/134.0.0.0 Safari/537.36"
)

# ============================================================
# 工具函数
# ============================================================

def sanitize_filename(name: str, max_len: int = 80) -> str:
    """清理文件名中的非法字符"""
    name = re.sub(r'[\\/:*?"<>|\n\r\t#]', '_', name).strip()
    name = re.sub(r'_+', '_', name).strip('_')
    if len(name) > max_len:
        name = name[:max_len].rstrip('_')
    return name or "untitled"


def format_size(size_bytes: int) -> str:
    """字节数转可读字符串"""
    if size_bytes < 1024:
        return f"{size_bytes}B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f}MB"


def format_duration(seconds: int) -> str:
    """秒数转 mm:ss 或 hh:mm:ss"""
    if seconds < 3600:
        return f"{seconds // 60}:{seconds % 60:02d}"
    return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def ts_to_date(ts: int) -> str:
    """时间戳转日期字符串"""
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "unknown"


class ProgressPrinter:
    """终端进度打印器"""

    def __init__(self):
        self._last_line = ""

    def update(self, text: str):
        """更新当前行（覆盖式）"""
        # 清除上一行
        pad = max(0, len(self._last_line) - len(text))
        print(f"\r{text}{' ' * pad}", end="", flush=True)
        self._last_line = text

    def done(self, text: str = ""):
        """完成当前行，换行"""
        pad = max(0, len(self._last_line) - len(text))
        print(f"\r{text}{' ' * pad}")
        self._last_line = ""

    def log(self, msg: str):
        """打印一行日志（先结束当前进度行）"""
        if self._last_line:
            print()  # 换行结束进度行
            self._last_line = ""
        print(msg)


# ============================================================
# Cookie 管理器
# ============================================================

class CookieManager:
    """平台 Cookie 的保存与加载"""

    def __init__(self, platform: str):
        self.platform = platform
        cookie_dir = COOKIE_DIR
        try:
            cookie_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            cookie_dir = Path.home() / ".video_downloader" / "cookies"
            cookie_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_file = cookie_dir / f"{platform}_cookies.json"

    def save(self, cookies: List[Dict]):
        """保存 Playwright 格式的 cookies"""
        self.cookie_file.write_text(
            json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def load(self) -> List[Dict]:
        """加载已保存的 cookies"""
        if not self.cookie_file.exists():
            return []
        try:
            return json.loads(self.cookie_file.read_text(encoding="utf-8"))
        except Exception:
            return []

    def cookie_string(self) -> str:
        """返回 Cookie 字符串格式（用于 requests）"""
        cookies = self.load()
        return "; ".join(f'{c["name"]}={c["value"]}' for c in cookies)

    def is_expired(self) -> bool:
        """检查 cookie 是否过期"""
        cookies = self.load()
        if not cookies:
            return True
        now = time.time()
        for c in cookies:
            exp = c.get("expires", -1)
            if exp > 0 and exp < now:
                return True
        return False


# ============================================================
# 平台抽象基类
# ============================================================

class VideoInfo:
    """视频元数据"""

    def __init__(
        self,
        video_id: str,
        title: str = "",
        author: str = "",
        create_time: int = 0,
        duration: int = 0,
        video_url: str = "",
        cover_url: str = "",
        platform: str = "",
        raw: Optional[Dict] = None,
    ):
        self.video_id = video_id
        self.title = title
        self.author = author
        self.create_time = create_time
        self.duration = duration
        self.video_url = video_url
        self.cover_url = cover_url
        self.platform = platform
        self.raw = raw or {}

    @property
    def filename(self) -> str:
        """生成安全的文件名"""
        title = sanitize_filename(self.title, 60)
        return f"{title}_{self.video_id}.mp4"

    @property
    def date_str(self) -> str:
        return ts_to_date(self.create_time)

    def to_dict(self) -> Dict:
        return {
            "video_id": self.video_id,
            "title": self.title,
            "author": self.author,
            "create_time": self.create_time,
            "date": self.date_str,
            "duration": self.duration,
            "platform": self.platform,
            "video_url": self.video_url,
        }

    def __repr__(self):
        return f"<VideoInfo {self.platform}:{self.video_id} '{self.title[:30]}'>"


class PlatformDownloader(ABC):
    """平台下载器抽象基类"""

    platform_name: str = "unknown"
    base_url: str = ""

    def __init__(self, headless: bool = True, download_dir: Optional[str] = None):
        self.headless = headless
        self.download_dir = Path(download_dir) if download_dir else DOWNLOAD_DIR
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_mgr = CookieManager(self.platform_name)
        self._playwright = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None
        self._cancel = False

    # ---- 浏览器管理 ----

    def _start_browser(self, headless: bool = None):
        """启动 Playwright 浏览器"""
        if self._browser:
            return
        if headless is None:
            headless = self.headless
        self._playwright = sync_playwright().start()
        # 优先使用系统已安装的 Chrome，避免下载 Playwright Chromium
        try:
            self._browser = self._playwright.chromium.launch(
                headless=headless,
                channel="chrome",
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception:
            # 回退到 Playwright 自带 Chromium
            self._browser = self._playwright.chromium.launch(
                headless=headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
        self._context = self._browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 800},
            locale="zh-CN",
        )
        # 注入反检测脚本
        self._context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        # 加载已保存的 cookies
        cookies = self.cookie_mgr.load()
        if cookies:
            self._context.add_cookies(cookies)
        self._page = self._context.new_page()

    def _close_browser(self):
        """关闭浏览器"""
        if self._context:
            try:
                cookies = self._context.cookies()
                if cookies:
                    self.cookie_mgr.save(cookies)
            except Exception:
                pass
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

    def _ensure_browser(self, headless: bool = None):
        if not self._browser:
            self._start_browser(headless)

    @property
    def page(self) -> Page:
        self._ensure_browser()
        return self._page

    # ---- 登录 ----

    @abstractmethod
    def login(self) -> bool:
        """交互式登录，返回是否成功"""
        ...

    @abstractmethod
    def check_login(self) -> bool:
        """检查登录状态"""
        ...

    # ---- 视频获取 ----

    @abstractmethod
    def resolve_video(self, url: str) -> Optional[VideoInfo]:
        """从链接解析单个视频信息（含无水印下载地址）"""
        ...

    @abstractmethod
    def fetch_user_videos(self, url: str, max_count: int = 0) -> List[VideoInfo]:
        """获取用户主页所有视频列表"""
        ...

    # ---- 下载 ----

    def get_download_headers(self, video: VideoInfo) -> Dict[str, str]:
        """构造视频下载请求头（子类可按需覆盖）"""
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": self.base_url,
        }
        cookie_str = self.cookie_mgr.cookie_string()
        if cookie_str:
            headers["Cookie"] = cookie_str
        return headers

    def download(self, video: VideoInfo, output_dir: Optional[str] = None) -> Tuple[bool, str]:
        """下载单个视频，返回 (是否成功, 文件路径或错误信息)"""
        out_dir = Path(output_dir) if output_dir else self.download_dir
        out_dir.mkdir(parents=True, exist_ok=True)

        filepath = out_dir / video.filename
        if filepath.exists() and filepath.stat().st_size > 10240:
            return True, str(filepath)

        if not video.video_url:
            return False, "no video URL"

        try:
            headers = self.get_download_headers(video)

            r = requests.get(
                video.video_url, headers=headers, stream=True, timeout=120, allow_redirects=True
            )
            r.raise_for_status()

            total = int(r.headers.get("content-length", 0))
            downloaded = 0
            pp = ProgressPrinter()

            with open(filepath, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if self._cancel:
                        filepath.unlink(missing_ok=True)
                        return False, "cancelled"
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = downloaded / total * 100
                            pp.update(
                                f"  下载中 {pct:.0f}% ({format_size(downloaded)}/{format_size(total)})"
                            )
            pp.done(f"  ✓ {video.filename[:50]} ({format_size(filepath.stat().st_size)})")
            return True, str(filepath)

        except Exception as e:
            if filepath.exists():
                filepath.unlink(missing_ok=True)
            return False, str(e)

    def download_batch(
        self,
        videos: List[VideoInfo],
        output_dir: Optional[str] = None,
    ) -> Dict[str, int]:
        """批量下载"""
        out_dir = Path(output_dir) if output_dir else self.download_dir
        out_dir.mkdir(parents=True, exist_ok=True)

        stats = {"total": len(videos), "success": 0, "failed": 0, "skipped": 0}
        print(f"\n{'='*60}")
        print(f"  批量下载: {stats['total']} 个视频")
        print(f"  保存到: {out_dir}")
        print(f"{'='*60}\n")

        for i, video in enumerate(videos, 1):
            if self._cancel:
                print("\n  已取消")
                break
            print(f"  [{i}/{stats['total']}] {video.title[:40]}")
            ok, info = self.download(video, str(out_dir))
            if ok:
                if "已存在" in info or (Path(info).exists() and Path(info).stat().st_size > 10240 and i == 0):
                    stats["skipped"] += 1
                else:
                    stats["success"] += 1
            else:
                stats["failed"] += 1
                print(f"    ✗ {info}")
            time.sleep(0.3)

        print(f"\n{'='*60}")
        print(f"  完成: ✓{stats['success']} ✗{stats['failed']} →{stats['skipped']}")
        print(f"{'='*60}")
        return stats

    # ---- 生命周期 ----

    def cancel(self):
        self._cancel = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._close_browser()
