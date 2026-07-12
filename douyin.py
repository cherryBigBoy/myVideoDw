#!/usr/bin/env python3
"""
抖音视频下载器
==============
支持：
  1. 单视频下载（分享链接 / 网页链接）
  2. 用户主页批量下载
  3. 无水印解析
  4. 扫码登录 + Cookie 持久化

技术方案：
  - Playwright 浏览器内执行 fetch 调用抖音 API（自动携带签名）
  - requests 下载视频文件（带 Cookie + Referer）
"""

import json
import re
import time
from typing import Dict, List, Optional

from core import (
    PlatformDownloader,
    VideoInfo,
    ProgressPrinter,
    ts_to_date,
    format_duration,
)

DOUYIN_BASE = "https://www.douyin.com"


class DouyinDownloader(PlatformDownloader):
    platform_name = "douyin"
    base_url = DOUYIN_BASE

    # ---- URL 解析 ----

    @staticmethod
    def parse_url(url: str) -> Dict:
        """解析抖音 URL，返回类型和 ID
        支持从分享文本中自动提取链接（如 "6.61 BgO:/ ... https://v.douyin.com/xxx/"）
        """
        url = url.strip()

        # 用户主页: https://www.douyin.com/user/MS4wLjAB...
        m = re.search(r'/user/([A-Za-z0-9_-]+)', url)
        if m:
            return {"type": "user", "sec_uid": m.group(1)}

        # 单视频: https://www.douyin.com/video/1234567890
        m = re.search(r'/video/(\d+)', url)
        if m:
            return {"type": "video", "aweme_id": m.group(1)}

        # 分享链接: https://v.douyin.com/xxxxxxx/
        # 自动从分享文本中提取，如 "6.61 BgO:/ ... https://v.douyin.com/iO3ds6DnuTc/"
        m = re.search(r'(https?://)?v\.douyin\.com/([A-Za-z0-9]+)', url)
        if m:
            share_code = m.group(2)
            clean_url = f"https://v.douyin.com/{share_code}/"
            return {"type": "share", "share_code": share_code, "url": clean_url}

        # 直接输入 aweme_id
        if re.match(r'^\d{15,}$', url):
            return {"type": "video", "aweme_id": url}

        # 直接输入 sec_uid
        if url.startswith("MS4wLjAB"):
            return {"type": "user", "sec_uid": url}

        return {"type": "unknown"}

    def _resolve_share_link(self, url: str) -> Optional[str]:
        """解析短链接，返回最终 URL"""
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=15000)
            time.sleep(1)
            return self.page.url
        except Exception:
            return None

    # ---- 登录 ----

    def login(self, log_callback=None) -> bool:
        """弹出浏览器扫码登录，log_callback 用于向 GUI 推送日志"""
        def _log(msg):
            if log_callback:
                log_callback(msg)
            else:
                print(f"  {msg}")

        self._ensure_browser(headless=False)
        _log("正在打开抖音...")
        self.page.goto(f"{DOUYIN_BASE}/", wait_until="domcontentloaded")
        time.sleep(2)

        # 点击登录按钮（如果需要）
        try:
            login_btn = self.page.query_selector('text="登录"')
            if login_btn:
                login_btn.click()
                time.sleep(1)
        except Exception:
            pass

        _log("请在弹出的浏览器中扫码登录抖音")
        _log("登录成功后会自动检测，无需手动操作...")

        # 等待登录成功（最多 3 分钟）
        _log("等待扫码中...")
        for i in range(180):
            time.sleep(1)
            if self.check_login():
                cookies = self._context.cookies()
                self.cookie_mgr.save(cookies)
                _log("登录成功！Cookie 已保存")
                return True
            if i % 15 == 0 and i > 0:
                _log(f"等待登录... ({i}s)")

        print("  ✗ 登录超时")
        return False

    def check_login(self) -> bool:
        """检查是否已登录（通过 Playwright cookies API，可读取 HttpOnly cookie）"""
        if not self._browser:
            cookies = self.cookie_mgr.load()
            if not cookies:
                return False
            return any(c["name"] == "sessionid" and c.get("value") for c in cookies)
        try:
            cookies = self._context.cookies()
            for c in cookies:
                if c.get("name") == "sessionid" and c.get("value"):
                    return True
            return False
        except Exception:
            return False

    # ---- API 调用（在浏览器上下文中执行）----

    def _api_fetch(self, api_path: str, params: Dict) -> Optional[Dict]:
        """在浏览器上下文中调用抖音 API（自动携带签名和 Cookie）"""
        query = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{DOUYIN_BASE}{api_path}?{query}"

        js = f"""
        (async () => {{
            try {{
                const resp = await fetch("{url}", {{
                    credentials: 'include',
                    headers: {{
                        'Accept': 'application/json',
                        'Referer': '{DOUYIN_BASE}/',
                    }}
                }});
                const data = await resp.json();
                return JSON.stringify(data);
            }} catch(e) {{
                return JSON.stringify({{error: e.message}});
            }}
        }})();
        """
        try:
            result = self.page.evaluate(js)
            data = json.loads(result)
            if "error" in data:
                print(f"  API 错误: {data['error']}")
                return None
            return data
        except Exception as e:
            print(f"  API 调用失败: {e}")
            return None

    # ---- 单视频解析 ----

    def resolve_video(self, url: str, log_callback=None) -> Optional[VideoInfo]:
        """从链接解析单个视频"""
        def _log(msg):
            if log_callback:
                log_callback(msg)
            else:
                print(f"  {msg}")

        parsed = self.parse_url(url)

        # 处理分享短链接
        if parsed["type"] == "share":
            real_url = self._resolve_share_link(url)
            if real_url:
                parsed = self.parse_url(real_url)
            else:
                _log("无法解析分享链接")
                return None

        if parsed["type"] != "video":
            _log(f"不是视频链接: {url}")
            return None

        aweme_id = parsed["aweme_id"]
        _log(f"解析视频: {aweme_id}")

        # 确保在抖音域名下（API 需要正确的 Referer）
        if not self._browser:
            self._ensure_browser(headless=True)
        if "douyin.com" not in self.page.url:
            self.page.goto(f"{DOUYIN_BASE}/", wait_until="domcontentloaded")
            time.sleep(1)

        data = self._api_fetch("/aweme/v1/web/aweme/detail/", {
            "aweme_id": aweme_id,
            "aid": "1128",
            "version_name": "23.5.0",
            "device_platform": "web",
        })

        if not data:
            _log("API 调用失败")
            return None

        detail = data.get("aweme_detail")
        if not detail:
            _log(f"未获取到视频详情 (status_code={data.get('status_code')})")
            return None

        return self._parse_aweme(detail)

    def _parse_aweme(self, item: Dict) -> VideoInfo:
        """从 API 返回的 aweme 对象解析 VideoInfo"""
        video = item.get("video", {})
        play_addr = video.get("play_addr", {})
        download_addr = video.get("download_addr", {})

        # 优先使用无水印地址
        video_url = ""
        download_urls = download_addr.get("url_list", [])
        play_urls = play_addr.get("url_list", [])

        if download_urls:
            video_url = download_urls[0]
        elif play_urls:
            video_url = play_urls[0]

        # 去水印：将 playwm 替换为 play
        if video_url:
            video_url = video_url.replace("/playwm/", "/play/")
            video_url = re.sub(r'watermark=[01]', 'watermark=0', video_url)

        author_info = item.get("author", {})
        stats = item.get("statistics", {})

        return VideoInfo(
            video_id=item.get("aweme_id", ""),
            title=item.get("desc", "") or "无标题",
            author=author_info.get("nickname", ""),
            create_time=item.get("create_time", 0),
            duration=video.get("duration", 0) // 1000 if video.get("duration") else 0,
            video_url=video_url,
            cover_url=(video.get("cover", {}) or {}).get("url_list", [""])[0],
            platform=self.platform_name,
            raw={
                "digg_count": stats.get("digg_count", 0),
                "comment_count": stats.get("comment_count", 0),
                "share_count": stats.get("share_count", 0),
            },
        )

    # ---- 用户视频批量获取 ----

    def fetch_user_videos(self, url: str, max_count: int = 0) -> List[VideoInfo]:
        """获取用户主页所有视频"""
        parsed = self.parse_url(url)

        if parsed["type"] == "share":
            real_url = self._resolve_share_link(url)
            if real_url:
                parsed = self.parse_url(real_url)

        if parsed["type"] != "user":
            print(f"  ✗ 不是用户主页链接: {url}")
            return []

        sec_uid = parsed["sec_uid"]
        print(f"  用户 sec_uid: {sec_uid[:30]}...")

        # 确保浏览器已启动并在抖音域名下
        if not self._browser:
            self._ensure_browser(headless=True)
        user_url = f"{DOUYIN_BASE}/user/{sec_uid}"
        self.page.goto(user_url, wait_until="domcontentloaded")
        time.sleep(3)

        all_videos = []
        cursor = 0
        has_more = True
        page = 0

        print(f"  开始获取视频列表...")

        while has_more:
            if self._cancel:
                print("  已取消")
                break

            page += 1
            data = self._api_fetch("/aweme/v1/web/aweme/post/", {
                "sec_user_id": sec_uid,
                "count": "35",
                "max_cursor": cursor,
                "aid": "1128",
                "version_name": "23.5.0",
                "device_platform": "web",
            })

            if not data:
                print(f"  [第{page}页] API 无响应，重试...")
                time.sleep(2)
                # 重试一次
                data = self._api_fetch("/aweme/v1/web/aweme/post/", {
                    "sec_user_id": sec_uid,
                    "count": "35",
                    "max_cursor": cursor,
                    "aid": "1128",
                    "version_name": "23.5.0",
                    "device_platform": "web",
                })
                if not data:
                    break

            status_code = data.get("status_code")
            if status_code != 0:
                print(f"  [第{page}页] status_code={status_code}")
                if status_code == 8:
                    print("  可能需要登录，请先执行 login()")
                # 非致命错误，尝试继续
                if not data.get("aweme_list"):
                    break

            aweme_list = data.get("aweme_list", [])
            if not aweme_list:
                if page == 1:
                    print("  无视频数据，可能需要登录")
                break

            for item in aweme_list:
                vi = self._parse_aweme(item)
                all_videos.append(vi)

            has_more = data.get("has_more", 0) == 1
            # 关键：用最后一条视频的 create_time 作为下一次请求的 cursor
            # 而非 API 返回的 max_cursor（经常不准确导致提前终止）
            last_create_time = aweme_list[-1].get("create_time", 0)
            api_max_cursor = data.get("max_cursor", 0)
            # 优先用最后视频的 create_time，回退到 API 的 max_cursor
            cursor = last_create_time if last_create_time else api_max_cursor

            print(f"  [第{page}页] +{len(aweme_list)} 个，累计 {len(all_videos)} 个")

            if max_count > 0 and len(all_videos) >= max_count:
                all_videos = all_videos[:max_count]
                print(f"  已达到上限 {max_count}")
                break

            if has_more:
                time.sleep(1.5)

        print(f"\n  ✓ 共获取 {len(all_videos)} 个视频")
        return all_videos

    # ---- 导出元数据 ----

    def export_metadata(self, videos: List[VideoInfo], output_path: str):
        """导出视频元数据到 JSON"""
        import json
        data = [v.to_dict() for v in videos]
        Path(output_path).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  元数据已保存: {output_path}")

    def export_text_list(self, videos: List[VideoInfo], output_path: str):
        """导出纯文本清单"""
        lines = []
        for v in sorted(videos, key=lambda x: x.create_time, reverse=True):
            lines.append(f"[{v.date_str}] {v.title}")
        Path(output_path).write_text("\n".join(lines), encoding="utf-8")
        print(f"  文本清单已保存: {output_path}")
