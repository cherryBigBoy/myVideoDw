#!/usr/bin/env python3
"""
视频下载器 GUI
================
基于 CustomTkinter 的跨平台图形界面，支持 macOS / Windows。

功能：
  - 平台切换（抖音 / 微信视频号）
  - 单视频下载 / 用户主页批量下载
  - 扫码登录（弹出浏览器）
  - 实时日志输出
  - 下载进度显示
  - 自定义下载目录
"""

import os
import sys
import threading
import queue
import time
from pathlib import Path

import customtkinter as ctk

# 确保能导入同目录模块
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import DOWNLOAD_DIR, format_duration, format_size
from douyin import DouyinDownloader
from wechat_channels import WechatChannelsDownloader

# ============================================================
# 主题配置
# ============================================================

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

FONT_TITLE = ("Helvetica", 22, "bold")
FONT_SUB = ("Helvetica", 13)
FONT_BODY = ("Helvetica", 12)
FONT_SMALL = ("Helvetica", 11)
FONT_MONO = ("Menlo", 11)

BG_MAIN = "#1a1b1e"
BG_CARD = "#25272d"
BG_INPUT = "#2d2f36"
ACCENT = "#3b82f6"
TEXT_PRI = "#e4e4e7"
TEXT_SEC = "#9ca3af"
TEXT_SUCCESS = "#22c55e"
TEXT_ERROR = "#ef4444"
TEXT_WARN = "#f59e0b"


# ============================================================
# 主窗口
# ============================================================

class VideoDownloaderApp(ctk.CTk):
    """视频下载器主界面"""

    def __init__(self):
        super().__init__()

        self.title("视频下载器")
        self.geometry("720x640")
        self.minsize(600, 560)
        self.configure(fg_color=BG_MAIN)

        # 状态
        self._downloader = None
        self._worker_thread = None
        self._cancel_flag = False
        self._log_queue: queue.Queue = queue.Queue()
        self._progress_queue: queue.Queue = queue.Queue()

        # 布局
        self._build_header()
        self._build_platform_selector()
        self._build_input_area()
        self._build_action_buttons()
        self._build_progress_bar()
        self._build_log_area()
        self._build_status_bar()

        # 轮询队列
        self.after(100, self._poll_queues)

    # ---- 头部 ----

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 4))

        ctk.CTkLabel(
            header, text="视频下载器", font=FONT_TITLE, text_color=TEXT_PRI
        ).pack(anchor="w")

        ctk.CTkLabel(
            header,
            text="支持抖音 / 微信视频号，无水印下载",
            font=FONT_SMALL,
            text_color=TEXT_SEC,
        ).pack(anchor="w", pady=(2, 0))

    # ---- 平台选择 ----

    def _build_platform_selector(self):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", padx=24, pady=(12, 4))

        ctk.CTkLabel(
            frame, text="平台", font=FONT_BODY, text_color=TEXT_SEC
        ).pack(side="left", padx=(0, 8))

        self.platform_var = ctk.StringVar(value="douyin")

        self.seg_platform = ctk.CTkSegmentedButton(
            frame,
            values=["抖音", "微信视频号"],
            variable=self.platform_var,
            command=self._on_platform_change,
            font=FONT_BODY,
            height=32,
        )
        self.seg_platform.set("抖音")
        self.seg_platform.pack(side="left")

    def _on_platform_change(self, value):
        if value == "微信视频号":
            self.batch_var.set(False)
            self.batch_check.configure(state="disabled")
            self.max_entry.configure(state="disabled")
            self.url_entry.configure(
                placeholder_text="粘贴微信视频号分享链接或分享文案，如 https://weixin.qq.com/sph/xxxxx"
            )
        else:
            self.batch_check.configure(state="normal")
            self.max_entry.configure(state="normal")
            self.url_entry.configure(
                placeholder_text="粘贴抖音视频链接 / 分享链接 / 用户主页链接 / 视频号链接"
            )

    # ---- 输入区域 ----

    def _build_input_area(self):
        frame = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=12)
        frame.pack(fill="x", padx=24, pady=(8, 4))

        # URL 输入
        url_frame = ctk.CTkFrame(frame, fg_color="transparent")
        url_frame.pack(fill="x", padx=16, pady=(14, 4))

        ctk.CTkLabel(
            url_frame, text="视频链接", font=FONT_BODY, text_color=TEXT_SEC
        ).pack(anchor="w")

        self.url_entry = ctk.CTkEntry(
            url_frame,
            placeholder_text="粘贴抖音视频链接 / 分享链接 / 用户主页链接 / 视频号链接",
            font=FONT_BODY,
            height=38,
            fg_color=BG_INPUT,
            border_color=ACCENT,
            border_width=1,
        )
        self.url_entry.pack(fill="x", pady=(4, 0))

        # 选项行
        opt_frame = ctk.CTkFrame(frame, fg_color="transparent")
        opt_frame.pack(fill="x", padx=16, pady=(8, 14))

        self.batch_var = ctk.BooleanVar(value=False)
        self.batch_check = ctk.CTkCheckBox(
            opt_frame,
            text="批量模式（用户主页）",
            variable=self.batch_var,
            font=FONT_SMALL,
            text_color=TEXT_SEC,
        )
        self.batch_check.pack(side="left")

        self.max_label = ctk.CTkLabel(
            opt_frame, text="最大数量:", font=FONT_SMALL, text_color=TEXT_SEC
        )
        self.max_label.pack(side="left", padx=(16, 4))

        self.max_entry = ctk.CTkEntry(
            opt_frame, width=60, font=FONT_SMALL, height=28, fg_color=BG_INPUT
        )
        self.max_entry.insert(0, "0")
        self.max_entry.pack(side="left")

        # 输出目录
        dir_frame = ctk.CTkFrame(frame, fg_color="transparent")
        dir_frame.pack(fill="x", padx=16, pady=(0, 14))

        ctk.CTkLabel(
            dir_frame, text="保存到", font=FONT_BODY, text_color=TEXT_SEC
        ).pack(anchor="w")

        dir_inner = ctk.CTkFrame(dir_frame, fg_color="transparent")
        dir_inner.pack(fill="x", pady=(4, 0))

        self.dir_var = ctk.StringVar(value=str(DOWNLOAD_DIR))
        self.dir_entry = ctk.CTkEntry(
            dir_inner,
            textvariable=self.dir_var,
            font=FONT_SMALL,
            height=32,
            fg_color=BG_INPUT,
        )
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ctk.CTkButton(
            dir_inner,
            text="浏览",
            width=70,
            height=32,
            font=FONT_SMALL,
            command=self._browse_dir,
        ).pack(side="right")

    def _browse_dir(self):
        chosen = ctk.filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    # ---- 操作按钮 ----

    def _build_action_buttons(self):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", padx=24, pady=(8, 4))

        self.btn_download = ctk.CTkButton(
            frame,
            text="下载",
            font=FONT_SUB,
            height=40,
            command=self._on_download,
        )
        self.btn_download.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.btn_login = ctk.CTkButton(
            frame,
            text="扫码登录",
            font=FONT_SUB,
            height=40,
            width=120,
            fg_color=BG_CARD,
            border_color=ACCENT,
            border_width=1,
            command=self._on_login,
        )
        self.btn_login.pack(side="left", padx=(0, 8))

        self.btn_cancel = ctk.CTkButton(
            frame,
            text="取消",
            font=FONT_SUB,
            height=40,
            width=80,
            fg_color="#3a1d1d",
            hover_color="#4a2222",
            state="disabled",
            command=self._on_cancel,
        )
        self.btn_cancel.pack(side="right")

    # ---- 进度条 ----

    def _build_progress_bar(self):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", padx=24, pady=(4, 4))

        self.progress_label = ctk.CTkLabel(
            frame, text="", font=FONT_SMALL, text_color=TEXT_SEC
        )
        self.progress_label.pack(anchor="w")

        self.progress_bar = ctk.CTkProgressBar(
            frame, height=6, fg_color=BG_CARD, progress_color=ACCENT
        )
        self.progress_bar.pack(fill="x", pady=(2, 0))
        self.progress_bar.set(0)

    # ---- 日志区域 ----

    def _build_log_area(self):
        frame = ctk.CTkFrame(self, fg_color=BG_CARD, corner_radius=12)
        frame.pack(fill="both", expand=True, padx=24, pady=(4, 4))

        header = ctk.CTkFrame(frame, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(8, 2))

        ctk.CTkLabel(
            header, text="日志", font=FONT_SMALL, text_color=TEXT_SEC
        ).pack(side="left")

        ctk.CTkButton(
            header,
            text="清空",
            width=50,
            height=22,
            font=("Helvetica", 10),
            fg_color="transparent",
            text_color=TEXT_SEC,
            command=lambda: self.log_text.delete("1.0", "end"),
        ).pack(side="right")

        self.log_text = ctk.CTkTextbox(
            frame,
            font=FONT_MONO,
            fg_color=BG_INPUT,
            text_color=TEXT_PRI,
            wrap="word",
            corner_radius=8,
        )
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    # ---- 状态栏 ----

    def _build_status_bar(self):
        frame = ctk.CTkFrame(self, fg_color=BG_CARD, height=32, corner_radius=0)
        frame.pack(fill="x", side="bottom")

        self.status_label = ctk.CTkLabel(
            frame,
            text="就绪",
            font=FONT_SMALL,
            text_color=TEXT_SEC,
        )
        self.status_label.pack(side="left", padx=16, pady=4)

        self.count_label = ctk.CTkLabel(
            frame,
            text="",
            font=FONT_SMALL,
            text_color=TEXT_SEC,
        )
        self.count_label.pack(side="right", padx=16, pady=4)

    # ============================================================
    # 日志 & 进度
    # ============================================================

    def log(self, msg: str, level: str = "info"):
        """线程安全的日志输出"""
        self._log_queue.put((msg, level))

    def _poll_queues(self):
        """主线程轮询日志和进度队列"""
        try:
            while True:
                msg, level = self._log_queue.get_nowait()
                color = {
                    "info": TEXT_PRI,
                    "success": TEXT_SUCCESS,
                    "error": TEXT_ERROR,
                    "warn": TEXT_WARN,
                }.get(level, TEXT_PRI)
                self.log_text.insert("end", msg + "\n", level)
                self.log_text.tag_config(level, foreground=color)
                self.log_text.see("end")
        except queue.Empty:
            pass

        try:
            while True:
                pct, text = self._progress_queue.get_nowait()
                self.progress_bar.set(pct)
                self.progress_label.configure(text=text)
        except queue.Empty:
            pass

        self.after(100, self._poll_queues)

    def set_status(self, text: str):
        self.status_label.configure(text=text)

    def set_progress(self, pct: float, text: str = ""):
        self._progress_queue.put((pct, text))

    def set_buttons_busy(self, busy: bool):
        if busy:
            self.btn_download.configure(state="disabled")
            self.btn_login.configure(state="disabled")
            self.btn_cancel.configure(state="normal")
        else:
            self.btn_download.configure(state="normal")
            self.btn_login.configure(state="normal")
            self.btn_cancel.configure(state="disabled")

    # ============================================================
    # 获取下载器实例
    # ============================================================

    def _get_platform_key(self) -> str:
        val = self.platform_var.get()
        if val == "抖音":
            return "douyin"
        return "wechat"

    def _create_downloader(self, headless=True):
        key = self._get_platform_key()
        out_dir = self.dir_var.get().strip() or str(DOWNLOAD_DIR)
        if key == "douyin":
            return DouyinDownloader(headless=headless, download_dir=out_dir)
        else:
            return WechatChannelsDownloader(headless=headless, download_dir=out_dir)

    # ============================================================
    # 事件处理
    # ============================================================

    def _on_download(self):
        url = self.url_entry.get().strip()
        if not url:
            self.log("请输入视频链接", "warn")
            return

        self._cancel_flag = False
        self.set_buttons_busy(True)
        self.progress_bar.set(0)
        self.log_text.delete("1.0", "end")

        self._worker_thread = threading.Thread(
            target=self._worker_download, args=(url,), daemon=True
        )
        self._worker_thread.start()

    def _on_login(self):
        self._cancel_flag = False
        self.set_buttons_busy(True)
        self.set_status("等待扫码登录...")

        self._worker_thread = threading.Thread(
            target=self._worker_login, daemon=True
        )
        self._worker_thread.start()

    def _on_cancel(self):
        self._cancel_flag = True
        if self._downloader:
            self._downloader.cancel()
        self.log("正在取消...", "warn")

    # ============================================================
    # 后台工作线程
    # ============================================================

    def _worker_download(self, url: str):
        try:
            self._downloader = self._create_downloader(headless=True)
            self._downloader._cancel = False
            platform_key = self._get_platform_key()
            out_dir = self._downloader.download_dir

            # 判断是否批量
            is_batch = self.batch_var.get()
            if platform_key == "wechat":
                is_batch = False
            elif platform_key == "douyin":
                parsed = DouyinDownloader.parse_url(url)
                if parsed["type"] == "user":
                    is_batch = True
                elif parsed["type"] == "share" and not self.batch_var.get():
                    is_batch = False

            if is_batch:
                self._do_batch_download(self._downloader, url, out_dir)
            else:
                self._do_single_download(self._downloader, url)

        except Exception as e:
            self.log(f"错误: {e}", "error")
        finally:
            if self._downloader:
                self._downloader._close_browser()
            self.log("─" * 50, "info")
            self.set_buttons_busy(False)
            self.set_status("就绪")
            self.set_progress(0, "")

    def _do_single_download(self, downloader, url: str):
        self.set_status("解析视频中...")
        self.log("正在解析视频链接...", "info")
        self.set_progress(0.1, "解析中...")

        video = downloader.resolve_video(
            url, log_callback=lambda msg, level="info": self.log(msg, level)
        )
        if not video:
            self.log("解析失败，请检查链接", "error")
            self.set_progress(0, "")
            return

        self.log(f"标题: {video.title}", "info")
        self.log(f"作者: {video.author}", "info")
        if video.create_time:
            self.log(f"发布: {video.date_str}", "info")
        if video.duration:
            self.log(f"时长: {format_duration(video.duration)}", "info")

        self.set_status("下载中...")
        self.set_progress(0.3, "开始下载...")

        # 下载（带进度回调）
        ok, info = self._download_with_progress(downloader, video)
        if ok:
            self.set_progress(1.0, "完成")
            self.log(f"下载成功: {info}", "success")
        else:
            self.set_progress(0, "")
            self.log(f"下载失败: {info}", "error")

    def _do_batch_download(self, downloader, url: str, out_dir):
        self.set_status("获取视频列表中...")
        self.log("正在获取用户视频列表...", "info")
        self.set_progress(0.05, "获取列表...")

        max_count = 0
        try:
            max_count = int(self.max_entry.get() or "0")
        except ValueError:
            max_count = 0

        videos = downloader.fetch_user_videos(url, max_count=max_count)
        if not videos:
            self.log("未获取到视频", "warn")
            self.set_progress(0, "")
            return

        self.log(f"共 {len(videos)} 个视频", "info")

        # 导出元数据
        if hasattr(downloader, "export_metadata"):
            meta_path = out_dir / "video_metadata.json"
            text_path = out_dir / "video_list.txt"
            try:
                downloader.export_metadata(videos, str(meta_path))
                downloader.export_text_list(videos, str(text_path))
            except Exception:
                pass

        total = len(videos)
        success = 0
        failed = 0
        skipped = 0

        for i, video in enumerate(videos, 1):
            if self._cancel_flag:
                self.log("已取消", "warn")
                break

            self.set_status(f"下载中 [{i}/{total}]")
            self.log(f"[{i}/{total}] {video.title[:50]}", "info")

            ok, info = self._download_with_progress(downloader, video)
            if ok:
                success += 1
                self.log(f"  ✓ {Path(info).name}", "success")
            else:
                failed += 1
                self.log(f"  ✗ {info}", "error")

            # 更新总进度
            pct = i / total
            self.set_progress(pct, f"进度: {i}/{total}")

            time.sleep(0.3)

        self.log(f"─" * 50, "info")
        self.log(
            f"完成: 成功 {success}, 失败 {failed}, 共 {total}",
            "success" if failed == 0 else "warn",
        )
        self.count_label.configure(text=f"✓{success} ✗{failed} / {total}")

    def _download_with_progress(self, downloader, video) -> tuple:
        """下载视频，带进度回调"""
        import requests
        from core import sanitize_filename

        out_dir = downloader.download_dir
        filepath = out_dir / video.filename

        if filepath.exists() and filepath.stat().st_size > 10240:
            return True, str(filepath)

        if not video.video_url:
            return False, "无视频地址"

        try:
            headers = downloader.get_download_headers(video)

            r = requests.get(
                video.video_url, headers=headers, stream=True, timeout=120, allow_redirects=True
            )
            r.raise_for_status()

            total = int(r.headers.get("content-length", 0))
            downloaded = 0

            with open(filepath, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if self._cancel_flag:
                        filepath.unlink(missing_ok=True)
                        return False, "cancelled"
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = downloaded / total
                            self.set_progress(
                                pct,
                                f"下载中 {pct*100:.0f}% ({format_size(downloaded)}/{format_size(total)})",
                            )
            return True, str(filepath)

        except Exception as e:
            if filepath.exists():
                filepath.unlink(missing_ok=True)
            return False, str(e)

    def _worker_login(self):
        try:
            self._downloader = self._create_downloader(headless=False)

            ok = self._downloader.login(log_callback=lambda msg: self.log(msg, "info"))
            if ok:
                self.log("登录成功！Cookie 已保存", "success")
            else:
                self.log("登录失败或超时", "error")
        except Exception as e:
            self.log(f"登录错误: {e}", "error")
        finally:
            if self._downloader:
                self._downloader._close_browser()
            self.set_buttons_busy(False)
            self.set_status("就绪")


# ============================================================
# 启动
# ============================================================

def main():
    app = VideoDownloaderApp()
    app.mainloop()


if __name__ == "__main__":
    main()
