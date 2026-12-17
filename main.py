#!/usr/bin/env python3
"""
视频下载器 CLI
===============
统一入口，支持抖音和微信视频号。

用法：
  # 抖音 - 单视频下载
  python main.py douyin "https://www.douyin.com/video/1234567890"

  # 抖音 - 分享链接下载
  python main.py douyin "https://v.douyin.com/xxxxxxx/"

  # 抖音 - 用户主页批量下载
  python main.py douyin "https://www.douyin.com/user/MS4wLjAB..." --batch

  # 抖音 - 批量下载（限制数量）
  python main.py douyin "https://www.douyin.com/user/MS4wLjAB..." --batch --max 30

  # 抖音 - 登录
  python main.py douyin --login

  # 微信视频号 - 单视频下载
  python main.py wechat "https://channels.weixin.qq.com/share/finder?..."

  # 指定输出目录
  python main.py douyin "https://..." -o ~/Videos/downloads

  # 显示浏览器窗口（调试用）
  python main.py douyin "https://..." --show-browser
"""

import argparse
import json
import sys
import os
from pathlib import Path

# 确保能导入同目录模块
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import DOWNLOAD_DIR, ProgressPrinter
from douyin import DouyinDownloader
from wechat_channels import WechatChannelsDownloader


def get_downloader(platform: str, headless: bool, output_dir: str = None):
    """获取平台下载器实例"""
    if platform == "douyin":
        return DouyinDownloader(headless=headless, download_dir=output_dir)
    elif platform == "wechat":
        return WechatChannelsDownloader(headless=headless, download_dir=output_dir)
    else:
        print(f"不支持的平台: {platform}")
        sys.exit(1)


def cmd_download(args):
    """下载视频"""
    headless = not args.show_browser
    downloader = get_downloader(args.platform, headless, args.output)

    try:
        url = args.url

        # 判断是批量还是单视频
        if getattr(args, "batch", False) or args.platform == "douyin":
            parsed = DouyinDownloader.parse_url(url) if args.platform == "douyin" else {}
            if parsed.get("type") == "user":
                # 批量模式
                print(f"\n{'='*60}")
                print(f"  视频下载器 - 批量模式")
                print(f"  平台: {args.platform}")
                print(f"{'='*60}")

                if not downloader.check_login():
                    cookie_exists = downloader.cookie_mgr.cookie_file.exists()
                    if cookie_exists and not downloader.cookie_mgr.is_expired():
                        print("  Cookie 可能已过期，尝试直接获取...")
                    else:
                        print("  需要登录抖音才能获取视频列表")
                        print("  请先运行: python main.py douyin --login")
                        return

                videos = downloader.fetch_user_videos(url, max_count=args.max)
                if not videos:
                    print("  未获取到视频")
                    return

                # 导出元数据
                meta_path = downloader.download_dir / "video_metadata.json"
                text_path = downloader.download_dir / "video_list.txt"
                if hasattr(downloader, "export_metadata"):
                    downloader.export_metadata(videos, str(meta_path))
                    downloader.export_text_list(videos, str(text_path))

                # 下载
                downloader.download_batch(videos, str(downloader.download_dir))
                return

        # 单视频模式
        print(f"\n{'='*60}")
        print(f"  视频下载器 - 单视频")
        print(f"  平台: {args.platform}")
        print(f"{'='*60}")

        video = downloader.resolve_video(url)
        if not video:
            print("  ✗ 解析失败")
            return

        print(f"\n  标题: {video.title[:60]}")
        print(f"  作者: {video.author}")
        if video.create_time:
            print(f"  发布: {video.date_str}")
        if video.duration:
            from core import format_duration
            print(f"  时长: {format_duration(video.duration)}")

        print(f"\n  开始下载...")
        ok, info = downloader.download(video, str(downloader.download_dir))
        if ok:
            print(f"\n  ✓ 下载成功: {info}")
        else:
            print(f"\n  ✗ 下载失败: {info}")

    finally:
        downloader._close_browser()


def cmd_login(args):
    """登录"""
    downloader = get_downloader(args.platform, headless=False)
    try:
        downloader.login()
    finally:
        downloader._close_browser()


def cmd_check(args):
    """检查登录状态"""
    downloader = get_downloader(args.platform, headless=True)
    try:
        ok = downloader.check_login()
        if ok:
            print(f"  ✓ {args.platform} 已登录")
        else:
            print(f"  ✗ {args.platform} 未登录")
            print(f"  请运行: python main.py {args.platform} --login")
    finally:
        downloader._close_browser()


def main():
    parser = argparse.ArgumentParser(
        description="视频下载器 - 支持抖音 / 微信视频号",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 抖音单视频
  python main.py douyin "https://www.douyin.com/video/123456"

  # 抖音分享链接
  python main.py douyin "https://v.douyin.com/abcd123/"

  # 抖音用户批量
  python main.py douyin "https://www.douyin.com/user/MS4wLjAB..." --batch

  # 抖音登录
  python main.py douyin --login

  # 微信视频号
  python main.py wechat "https://channels.weixin.qq.com/share/finder?..."

  # 指定输出目录
  python main.py douyin "https://..." -o ~/Videos/downloads
        """,
    )

    subparsers = parser.add_subparsers(dest="platform", help="选择平台")

    # 抖音
    douyin_parser = subparsers.add_parser("douyin", help="抖音视频下载")
    douyin_parser.add_argument("url", nargs="?", help="视频或用户主页链接")
    douyin_parser.add_argument("--batch", action="store_true", help="批量下载模式")
    douyin_parser.add_argument("--max", type=int, default=0, help="最大下载数量 (0=全部)")
    douyin_parser.add_argument("-o", "--output", default=None, help="输出目录")
    douyin_parser.add_argument("--show-browser", action="store_true", help="显示浏览器窗口")
    douyin_parser.add_argument("--login", action="store_true", help="扫码登录")
    douyin_parser.add_argument("--check", action="store_true", help="检查登录状态")

    # 微信视频号
    wechat_parser = subparsers.add_parser("wechat", help="微信视频号下载")
    wechat_parser.add_argument("url", nargs="?", help="视频号链接")
    wechat_parser.add_argument("-o", "--output", default=None, help="输出目录")
    wechat_parser.add_argument("--show-browser", action="store_true", help="显示浏览器窗口")
    wechat_parser.add_argument("--login", action="store_true", help="登录")
    wechat_parser.add_argument("--check", action="store_true", help="检查登录状态")

    args = parser.parse_args()

    if not args.platform:
        parser.print_help()
        sys.exit(0)

    if args.login:
        cmd_login(args)
    elif getattr(args, "check", False):
        cmd_check(args)
    elif args.url:
        cmd_download(args)
    else:
        print(f"  请提供链接或使用 --login 登录")
        if args.platform == "douyin":
            print(f"  python main.py douyin --login")
            print(f"  python main.py douyin <URL>")
        else:
            print(f"  python main.py wechat --login")
            print(f"  python main.py wechat <URL>")
        sys.exit(1)


if __name__ == "__main__":
    main()
