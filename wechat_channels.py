#!/usr/bin/env python3
"""
微信视频号下载器
================
通过在线解析 API 获取视频地址，无需浏览器、无需代理、无需安装证书。

支持的链接格式：
  - https://weixin.qq.com/sph/xxxxx（短链接，从微信复制）
  - https://channels.weixin.qq.com/share/finder?xxxx
  - https://channels.weixin.qq.com/web/pages/feed/xxxx
"""

import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import unquote

import requests

from core import PlatformDownloader, VideoInfo, ProgressPrinter


class WechatChannelsDownloader(PlatformDownloader):
    platform_name = "wechat_channels"
    base_url = "https://channels.weixin.qq.com"

    # 在线解析 API（主+备，自动切换）
    PARSE_APIS = [
        "https://sph.litao.workers.dev/api/fetch_video_profile",
        "https://sph.hoxhox.cn/api/fetch_video_profile",
    ]

    # ---- URL 解析 ----

    @staticmethod
    def parse_url(url: str) -> Dict:
        """解析微信视频号 URL"""
        url = url.strip()

        # 从微信复制的文本中提取链接
        m = re.search(r'https?://[^\s]+(?:channels\.weixin\.qq\.com|weixin\.qq\.com/sph)[^\s]*', url)
        if m:
            url = m.group(0)

        # weixin.qq.com/sph/ 短链接
        if "weixin.qq.com/sph" in url:
            return {"type": "short", "url": url}

        # https://channels.weixin.qq.com/share/finder?xxxx
        if "channels.weixin.qq.com/share/finder" in url:
            return {"type": "share", "url": url}

        # https://channels.weixin.qq.com/web/pages/feed/xxxxx
        m = re.search(r'/web/pages/feed/([a-zA-Z0-9]+)', url)
        if m:
            return {"type": "feed", "url": url, "feed_id": m.group(1)}

        # 其他 channels.weixin.qq.com 链接
        if "channels.weixin.qq.com" in url:
            return {"type": "share", "url": url}

        return {"type": "unknown"}

    # ---- 登录 ----

    def login(self, log_callback=None) -> bool:
        """微信视频号不需要登录"""
        def _log(msg):
            if log_callback:
                log_callback(msg)
            else:
                print(f"  {msg}")

        _log("微信视频号无需登录，直接粘贴链接即可下载")
        return True

    def check_login(self) -> bool:
        return True

    # ---- 视频解析 ----

    def resolve_video(self, url: str, log_callback=None) -> Optional[VideoInfo]:
        """通过在线 API 解析视频号链接，获取无水印下载地址"""
        def _log(msg, level="info"):
            if log_callback:
                log_callback(msg)
            else:
                print(f"  {msg}")

        parsed = self.parse_url(url)
        if parsed["type"] == "unknown":
            _log(f"无法识别视频号链接: {url[:80]}", "error")
            return None

        target_url = parsed.get("url", url)
        _log("正在解析视频号链接...")

        data = None
        for i, api_url in enumerate(self.PARSE_APIS):
            try:
                _log(f"尝试解析接口 {i+1}..." if len(self.PARSE_APIS) > 1 else "")
                resp = requests.post(
                    api_url,
                    json={"url": target_url},
                    headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
                    timeout=60,
                )
                resp.raise_for_status()
                data = resp.json()
                if data and "data" in data:
                    break
            except requests.exceptions.Timeout:
                _log(f"接口 {i+1} 超时，切换下一个...", "warn") if len(self.PARSE_APIS) > 1 else _log("解析超时，请重试", "error")
            except Exception as e:
                _log(f"接口 {i+1} 失败: {e}", "warn") if len(self.PARSE_APIS) > 1 else _log(f"解析失败: {e}", "error")

        if not data or "data" not in data:
            _log("所有解析接口均不可用，请稍后重试", "error")
            return None

        if not data or "data" not in data:
            _log(f"API 返回异常: {str(data)[:200]}", "error")
            return None

        feed_data = data.get("data", {})
        feed_info = feed_data.get("feedInfo", {})
        author_info = feed_data.get("authorInfo", {})

        # 获取视频地址：优先 H.264（兼容性更好），其次 H.265，最后默认
        video_url = ""
        h264 = feed_info.get("h264VideoInfo", {})
        h265 = feed_info.get("h265VideoInfo", {})

        if h264 and h264.get("videoUrl"):
            video_url = h264["videoUrl"]
            _log("获取到 H.264 视频地址")
        elif h265 and h265.get("videoUrl"):
            video_url = h265["videoUrl"]
            _log("获取到 H.265 视频地址")
        elif feed_info.get("videoUrl"):
            video_url = feed_info["videoUrl"]
            _log("获取到视频地址")
        else:
            _log("未获取到视频地址，可能视频已被删除", "error")
            return None

        title = feed_info.get("description", "") or "微信视频号视频"
        author = author_info.get("nickname", "")
        create_time = feed_info.get("createtime", 0)
        if isinstance(create_time, str):
            try:
                create_time = int(create_time)
            except ValueError:
                create_time = 0

        video_id = parsed.get("feed_id", "") or str(create_time or int(time.time()))

        _log(f"标题: {title[:60]}")
        _log(f"作者: {author}")
        if create_time:
            from core import ts_to_date
            _log(f"发布: {ts_to_date(create_time)}")

        # 互动数据
        stats = []
        for key, label in [("likeCountFmt", "赞"), ("favCountFmt", "收藏"), ("forwardCountFmt", "转发"), ("commentCountFmt", "评论")]:
            val = feed_info.get(key)
            if val:
                stats.append(f"{label} {val}")
        if stats:
            _log(f"互动: {' · '.join(stats)}")

        return VideoInfo(
            video_id=video_id,
            title=title,
            author=author,
            create_time=create_time,
            duration=0,
            video_url=video_url,
            platform=self.platform_name,
            raw=feed_info,
        )

    def fetch_user_videos(self, url: str, max_count: int = 0) -> List[VideoInfo]:
        """视频号暂不支持批量获取"""
        print("  微信视频号暂不支持批量获取用户视频")
        return []
