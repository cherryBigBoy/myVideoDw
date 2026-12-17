#!/usr/bin/env python3
"""
微信视频号下载器
================
通过腾讯官方接口获取视频号元数据与无水印下载地址：
  1. 公开预览接口（channels.weixin.qq.com/finder-preview/api/feed/get_feed_info）获取公开元数据
  2. 腾讯元宝登录态（yuanbao.tencent.com/api/weixin/get_parse_result）换取临时访问凭据，
     再请求官方预览接口获取无水印 MP4 下载地址。

支持的链接格式：
  - https://weixin.qq.com/sph/xxxxx（短链接，从微信复制）
  - https://channels.weixin.qq.com/finder-preview/pages/sph?id=xxxxx
  - https://channels.weixin.qq.com/finder-preview/pages/feed?...&eid=...&token=...
  - https://channels.weixin.qq.com/share/finder?xxxx
  - https://channels.weixin.qq.com/web/pages/feed/xxxx
"""

import html
import os
import random
import re
import sys
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

import requests

from core import PlatformDownloader, USER_AGENT, VideoInfo, ts_to_date

PREVIEW_HOST = "https://channels.weixin.qq.com"
PREVIEW_FEED_API = f"{PREVIEW_HOST}/finder-preview/api/feed/get_feed_info"
YUANBAO_HOST = "https://yuanbao.tencent.com"
YUANBAO_PARSE_API = f"{YUANBAO_HOST}/api/weixin/get_parse_result"

REQUIRED_COOKIE_FIELDS = ("hy_user", "hy_token")
AUTH_ERROR_CODES = {"20000", "401", "1001", "20036"}


class YuanbaoLoginRequiredError(RuntimeError):
    """腾讯元宝登录态缺失或已过期。"""


def _emit_log(log_callback, msg: str, level: str = "info"):
    """兼容 1 参数与 2 参数的日志回调。"""
    if log_callback:
        try:
            log_callback(msg, level)
        except TypeError:
            log_callback(msg)
    else:
        print(f"  {msg}")


def _parse_cookie_string(cookie_str: str) -> Dict[str, str]:
    """将 Cookie 字符串解析为键值字典。"""
    result: Dict[str, str] = {}
    for item in (cookie_str or "").split(";"):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            k = k.strip()
            if k:
                result[k] = v.strip()
    return result


class WechatChannelsDownloader(PlatformDownloader):
    platform_name = "wechat_channels"
    base_url = PREVIEW_HOST

    # ---- URL 解析 ----

    @staticmethod
    def parse_url(url: str) -> Dict:
        """解析微信视频号 URL 或包含分享链接的文本。"""
        text = (url or "").strip()
        if not text:
            return {"type": "unknown"}

        # 1. 短链接：https://weixin.qq.com/sph/xxxxx 或预览页短链 ?id=xxxxx
        m = (
            re.search(r"weixin\.qq\.com/sph/([A-Za-z0-9_-]+)", text)
            or re.search(
                r"channels\.weixin\.qq\.com/finder-preview/pages/sph\?[^#\s]*?\bid=([A-Za-z0-9_-]+)",
                text,
            )
        )
        if m:
            short_id = m.group(1)
            return {
                "type": "short",
                "short_id": short_id,
                "url": f"https://weixin.qq.com/sph/{short_id}",
            }

        # 2. 其他 channels.weixin.qq.com 链接（修复原先 [^\s]+ 无法匹配的问题）
        m_ch = re.search(r"https?://[^\s]*channels\.weixin\.qq\.com[^\s\"'<>]*", text)
        if m_ch:
            clean_url = m_ch.group(0).rstrip(".,;:!?。，；：！？）】』\"'")
            parsed_u = urlparse(clean_url)
            qs = parse_qs(parsed_u.query)

            # 2a. 已经带有 eid + token 的预览直链
            if "/finder-preview/pages/feed" in parsed_u.path:
                eid = (qs.get("eid") or [""])[0]
                token = (qs.get("token") or [""])[0]
                if eid and token:
                    return {
                        "type": "preview_feed",
                        "export_id": eid,
                        "token": token,
                        "url": clean_url,
                    }

            # 2b. share/finder
            if "channels.weixin.qq.com/share/finder" in clean_url:
                return {"type": "share", "url": clean_url}

            # 2c. /web/pages/feed/xxxx
            m_feed = re.search(r"/web/pages/feed/([a-zA-Z0-9]+)", parsed_u.path)
            if m_feed:
                return {"type": "feed", "url": clean_url, "feed_id": m_feed.group(1)}

            return {"type": "share", "url": clean_url}

        # 3. 裸短码（6~32 位字母数字下划线短横线）
        if re.fullmatch(r"[A-Za-z0-9_-]{6,32}", text):
            return {
                "type": "short",
                "short_id": text,
                "url": f"https://weixin.qq.com/sph/{text}",
            }

        return {"type": "unknown"}

    # ---- 登录（腾讯元宝网页端扫码） ----

    def _get_yuanbao_cookies(self) -> Tuple[str, Dict[str, str]]:
        """获取腾讯元宝 Cookie 字符串与字典（不含任何日志打印）。"""
        cookies = self.cookie_mgr.load()
        filtered = [
            c for c in cookies
            if not c.get("domain")
            or "yuanbao.tencent.com" in c.get("domain", "")
            or c.get("domain", "").lstrip(".") == "tencent.com"
        ]
        cookie_map = {
            c["name"]: c.get("value", "")
            for c in filtered
            if c.get("name") and c.get("value") is not None
        }
        if all(cookie_map.get(k) for k in REQUIRED_COOKIE_FIELDS):
            cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_map.items() if v)
            return cookie_str, cookie_map

        # 环境变量兜底（方便 CLI / 自动化测试）
        env_cookie = os.environ.get("SPH_YUANBAO_COOKIE", "").strip()
        if env_cookie:
            env_map = _parse_cookie_string(env_cookie)
            if all(env_map.get(k) for k in REQUIRED_COOKIE_FIELDS):
                return env_cookie, env_map

        return "", cookie_map

    def check_login(self) -> bool:
        """检查腾讯元宝登录态是否有效（需包含 hy_user 与 hy_token）。"""
        if self._browser and self._context:
            try:
                cookies = self._context.cookies()
                cmap = {c.get("name", ""): c.get("value", "") for c in cookies}
                return all(bool(cmap.get(k)) for k in REQUIRED_COOKIE_FIELDS)
            except Exception:
                return False

        _, cookie_map = self._get_yuanbao_cookies()
        return all(bool(cookie_map.get(k)) for k in REQUIRED_COOKIE_FIELDS)

    def login(self, log_callback=None) -> bool:
        """弹出浏览器窗口，微信扫码登录腾讯元宝以获取视频号解析权限。"""
        self._ensure_browser(headless=False)
        _emit_log(log_callback, "正在打开腾讯元宝（用于视频号解析鉴权）...")
        self.page.goto(f"{YUANBAO_HOST}/", wait_until="domcontentloaded")
        time.sleep(2)

        try:
            login_btn = self.page.query_selector('text="登录"')
            if login_btn:
                login_btn.click()
                time.sleep(1)
        except Exception:
            pass

        _emit_log(log_callback, "请在弹出的浏览器窗口中使用微信扫码登录腾讯元宝")
        _emit_log(log_callback, "登录成功后会自动检测并保存 Cookie，无需手动操作...")

        for i in range(180):
            if self._cancel:
                _emit_log(log_callback, "已取消登录", "warn")
                return False
            time.sleep(1)
            if self.check_login():
                cookies = self._context.cookies()
                self.cookie_mgr.save(cookies)
                _emit_log(log_callback, "腾讯元宝登录成功！Cookie 已保存", "success")
                return True
            if i % 15 == 0 and i > 0:
                _emit_log(log_callback, f"等待微信扫码登录... ({i}s)")

        _emit_log(log_callback, "登录超时，请重试", "error")
        return False

    # ---- 下载请求头 ----

    def get_download_headers(self, video: VideoInfo) -> Dict[str, str]:
        """视频号 CDN 下载无需携带元宝 Cookie，避免无关 Cookie 干扰。"""
        return {
            "User-Agent": USER_AGENT,
            "Referer": f"{self.base_url}/",
        }

    # ---- 官方接口解析 ----

    @staticmethod
    def _strip_html(text: str) -> str:
        if not text:
            return ""
        cleaned = re.sub(r"<br\s*/?>", " ", str(text), flags=re.I)
        cleaned = re.sub(r"<[^>]+>", "", cleaned)
        return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()

    def _fetch_public_feed(self, short_id: str) -> Optional[Dict]:
        """匿名请求视频号公开预览接口，获取标题/作者/发布时间/互动数。"""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "User-Agent": USER_AGENT,
            "Origin": PREVIEW_HOST,
            "Referer": f"{PREVIEW_HOST}/finder-preview/pages/sph?id={short_id}",
        }
        try:
            resp = requests.post(
                PREVIEW_FEED_API,
                json={"baseReq": {"generalToken": ""}, "shortUri": short_id},
                headers=headers,
                timeout=20,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception:
            return None

    def _fetch_yuanbao_ticket(
        self, share_url: str, cookie_str: str, cookie_map: Dict[str, str]
    ) -> Tuple[str, str]:
        """使用腾讯元宝登录态换取视频号临时 export_id 与 token。"""
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
            "Origin": YUANBAO_HOST,
            "Referer": f"{YUANBAO_HOST}/",
            "User-Agent": USER_AGENT,
            "X-Requested-With": "XMLHttpRequest",
            "X-Source": "web",
            "X-Platform": "win" if sys.platform == "win32" else "mac",
            "X-Language": "zh-CN",
            "X-Id": cookie_map["hy_user"],
            "T-Userid": cookie_map["hy_user"],
            "Cookie": cookie_str,
        }
        resp = requests.post(
            YUANBAO_PARSE_API,
            json={"type": "video_channel_url", "url": share_url, "scene": 1},
            headers=headers,
            timeout=25,
        )
        if resp.status_code in (401, 403):
            raise YuanbaoLoginRequiredError(
                f"腾讯元宝登录态已失效或过期（HTTP {resp.status_code}），请重新点击「扫码登录」"
            )
        resp.raise_for_status()
        parsed = resp.json()

        err_obj = parsed.get("error") or {}
        err_code = str(err_obj.get("code") or parsed.get("code") or "")
        if err_code in AUTH_ERROR_CODES:
            raise YuanbaoLoginRequiredError(
                f"腾讯元宝登录态已失效或过期（错误码 {err_code}），请重新点击「扫码登录」"
            )

        data = parsed.get("data") or {}
        playable = data.get("playable_url") or ""
        export_id = data.get("wx_export_id") or ""
        token = ""
        if playable:
            qs = parse_qs(urlparse(playable).query)
            token = (qs.get("token") or [""])[0]
            export_id = (qs.get("eid") or [export_id])[0] or export_id

        if not export_id or not token:
            raise RuntimeError(
                f"未获取到视频号临时访问凭据（code={parsed.get('code')}, msg={parsed.get('msg')}），链接可能已失效或不是视频"
            )

        return export_id, token

    def _fetch_feed_with_ticket(self, export_id: str, token: str) -> Dict:
        """携带临时凭据请求官方预览接口，获取完整视频地址。"""
        rid = f"{int(time.time()):x}-" + "".join(
            random.choice("0123456789abcdef") for _ in range(8)
        )
        page = f"{PREVIEW_HOST}/finder-preview/pages/feed"
        api_url = f"{PREVIEW_FEED_API}?_rid={rid}&_pageUrl={quote(page, safe=':')}"
        referer = (
            f"{page}?entry_card_type=48&comment_scene=39&appid=0"
            f"&token={quote(token, safe='')}"
            f"&entry_scene=0&eid={quote(export_id, safe='')}"
        )
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
            "Origin": PREVIEW_HOST,
            "Referer": referer,
            "User-Agent": USER_AGENT,
        }
        resp = requests.post(
            api_url,
            json={"baseReq": {"generalToken": token}, "exportId": export_id},
            headers=headers,
            timeout=25,
        )
        resp.raise_for_status()
        feed_resp = resp.json()

        if feed_resp.get("errCode") not in (None, 0):
            raise RuntimeError(
                f"预览接口返回错误: errCode={feed_resp.get('errCode')} {feed_resp.get('errMsg', '')}"
            )

        data = feed_resp.get("data") or {}
        err_msg = data.get("errMsg") or {}
        if err_msg.get("type") or self._strip_html(err_msg.get("title", "")):
            detail = " ".join(
                part
                for part in (
                    self._strip_html(err_msg.get("title", "")),
                    self._strip_html(err_msg.get("content", "")),
                )
                if part
            )
            raise RuntimeError(f"视频不可播放: {detail}")

        return feed_resp

    # ---- 视频解析 ----

    def resolve_video(self, url: str, log_callback=None) -> Optional[VideoInfo]:
        """解析视频号链接，获取元数据和无水印下载地址。"""
        parsed = self.parse_url(url)
        if parsed["type"] == "unknown":
            _emit_log(log_callback, f"无法识别视频号链接: {(url or '')[:80]}", "error")
            return None

        target_url = parsed.get("url", url)
        _emit_log(log_callback, "正在解析视频号链接...")

        public_data: Optional[Dict] = None
        if parsed.get("short_id"):
            public_resp = self._fetch_public_feed(parsed["short_id"])
            if public_resp and isinstance(public_resp.get("data"), dict):
                public_data = public_resp["data"]
                pub_feed = public_data.get("feedInfo") or {}
                pub_author = public_data.get("authorInfo") or {}
                pub_title = pub_feed.get("description") or ""
                pub_nick = pub_author.get("nickname") or ""
                if pub_title:
                    _emit_log(log_callback, f"标题: {pub_title[:60]}")
                if pub_nick:
                    _emit_log(log_callback, f"作者: {pub_nick}")

        auth_resp: Optional[Dict] = None
        if parsed["type"] == "preview_feed":
            try:
                auth_resp = self._fetch_feed_with_ticket(
                    parsed["export_id"], parsed["token"]
                )
            except requests.RequestException as e:
                _emit_log(log_callback, f"请求视频号接口失败: {e}", "error")
                return None
            except Exception as e:
                _emit_log(log_callback, str(e), "error")
                return None
        else:
            cookie_str, cookie_map = self._get_yuanbao_cookies()
            if not cookie_str or not all(cookie_map.get(k) for k in REQUIRED_COOKIE_FIELDS):
                _emit_log(
                    log_callback,
                    "获取微信视频号无水印地址需要先登录腾讯元宝，请先点击「扫码登录」按钮（微信扫码即可）",
                    "warn",
                )
                return None

            try:
                _emit_log(log_callback, "正在获取视频号播放凭据...")
                export_id, token = self._fetch_yuanbao_ticket(
                    target_url, cookie_str, cookie_map
                )
                _emit_log(log_callback, "正在获取无水印视频地址...")
                auth_resp = self._fetch_feed_with_ticket(export_id, token)
            except YuanbaoLoginRequiredError as e:
                _emit_log(log_callback, str(e), "error")
                return None
            except requests.exceptions.Timeout:
                _emit_log(log_callback, "解析视频号超时，请检查网络后重试", "error")
                return None
            except requests.RequestException as e:
                _emit_log(log_callback, f"网络请求失败: {e}", "error")
                return None
            except Exception as e:
                _emit_log(log_callback, str(e), "error")
                return None

        feed_data = (auth_resp or {}).get("data") or {}
        if not isinstance(feed_data, dict):
            _emit_log(log_callback, "视频号接口返回数据格式异常", "error")
            return None

        feed_info = feed_data.get("feedInfo") or {}
        author_info = feed_data.get("authorInfo") or {}

        pub_feed = (public_data or {}).get("feedInfo") or {}
        pub_author = (public_data or {}).get("authorInfo") or {}

        # 获取视频地址：优先 H.264（兼容性更好），其次 H.265，最后默认
        video_url = ""
        h264 = feed_info.get("h264VideoInfo") or {}
        h265 = feed_info.get("h265VideoInfo") or {}

        if h264.get("videoUrl"):
            video_url = h264["videoUrl"]
            _emit_log(log_callback, "获取到 H.264 视频地址")
        elif h265.get("videoUrl"):
            video_url = h265["videoUrl"]
            _emit_log(log_callback, "获取到 H.265 视频地址")
        elif feed_info.get("videoUrl"):
            video_url = feed_info["videoUrl"]
            _emit_log(log_callback, "获取到视频地址")
        else:
            _emit_log(
                log_callback,
                "未获取到视频地址（可能是纯图文动态或视频已被删除）",
                "error",
            )
            return None

        title = (
            feed_info.get("description")
            or pub_feed.get("description")
            or "微信视频号视频"
        )
        author = author_info.get("nickname") or pub_author.get("nickname") or ""
        create_time = feed_info.get("createtime") or pub_feed.get("createtime") or 0
        if isinstance(create_time, str):
            try:
                create_time = int(create_time)
            except ValueError:
                create_time = 0

        cover_url = feed_info.get("coverUrl") or pub_feed.get("coverUrl") or ""
        duration = feed_info.get("duration") or pub_feed.get("duration") or 0
        if isinstance(duration, str):
            try:
                duration = int(duration)
            except ValueError:
                duration = 0

        video_id = (
            parsed.get("short_id")
            or parsed.get("feed_id")
            or str(create_time or int(time.time()))
        )

        if create_time:
            _emit_log(log_callback, f"发布: {ts_to_date(create_time)}")

        # 互动数据
        stats = []
        stats_src = feed_info if feed_info.get("likeCountFmt") else pub_feed
        for key, label in [
            ("likeCountFmt", "赞"),
            ("favCountFmt", "收藏"),
            ("forwardCountFmt", "转发"),
            ("commentCountFmt", "评论"),
        ]:
            val = stats_src.get(key)
            if val:
                stats.append(f"{label} {val}")
        if stats:
            _emit_log(log_callback, f"互动: {' · '.join(stats)}")

        return VideoInfo(
            video_id=video_id,
            title=title,
            author=author,
            create_time=create_time,
            duration=duration,
            video_url=video_url,
            cover_url=cover_url,
            platform=self.platform_name,
            raw=feed_info,
        )

    def fetch_user_videos(self, url: str, max_count: int = 0) -> List[VideoInfo]:
        """视频号暂不支持批量获取"""
        print("  微信视频号暂不支持批量获取用户视频")
        return []
