"""
WeChat Favorites & Multi-Source Async Queue Sync Manager
微信收藏夹 & 知识链接异步连点队列同步引擎

核心功能：
1. 0.3 秒无阻塞剪贴板连点队列 (Zero-Wait Async Clipboard Queue)：
   用户在微信或浏览器连续点击「复制链接」，后台 0.3 秒高频扫描剪贴板并秒级入队，
   触发清脆音效反馈（Pop.aiff），无需等待抓包完成即可连续复制下一篇。
   支持公众号、B站、GitHub、知乎、掘金、少数派、36Kr、X/Twitter、YouTube、arXiv、小红书等主流知识源。
2. 后台串行消费者线程 (Sequential Background Consumer)：
   严格串行消费队列，避免并发写入 package.yaml 与 Git 提交冲突，全程自动结构化归包、
   多模态配图离线、记录状态与报错，完成后弹出 macOS 原生横幅通知。
3. 微信收藏投递箱监听 (Inbox Folder Watcher)：
   约每 2 秒监控 wechat_favorites_inbox 与 ~/Downloads/微信收藏 目录，
   支持直接拖入或保存的 .webloc、.url、.txt、.html、.md 文件解析入队。
4. 快捷指令 / Webhook 直连通道 (/api/wechat/favorite, /api/wechat/batch)。
"""
import json
import logging
import plistlib
import queue
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from core.package_manager import canonicalize_url

logger = logging.getLogger("hermes.wechat_sync")

GENERAL_URL_PATTERN = re.compile(r'https?://[^\s<>"\'\]）}，。；]+')

ALLOWED_CLIPBOARD_DOMAINS = (
    "mp.weixin.qq.com",
    "weixin.qq.com",
    "bilibili.com",
    "b23.tv",
    "github.com",
    "zhihu.com",
    "juejin.cn",
    "csdn.net",
    "sspai.com",
    "36kr.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "youtu.be",
    "medium.com",
    "arxiv.org",
    "notion.site",
    "feishu.cn",
    "yuque.com",
    "xiaohongshu.com",
    "xhslink.com",
)

IGNORED_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".css", ".js", ".zip", ".dmg", ".pdf",
)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0"}
POP_SOUND_PATH = Path("/System/Library/Sounds/Pop.aiff")


class WeChatSyncManager:
    def __init__(self, package_manager=None, dispatcher=None, git_manager=None, root_dir: Optional[Path] = None):
        self.pm = package_manager
        self.dispatcher = dispatcher
        self.git_mgr = git_manager
        self.root_dir = root_dir or Path(__file__).resolve().parent.parent

        # 投递箱目录
        self.inbox_dir = self.root_dir / "wechat_favorites_inbox"
        self.inbox_dir.mkdir(parents=True, exist_ok=True)

        # 用户下载目录下的候选收藏目录
        self.user_downloads_inbox = Path.home() / "Downloads" / "微信收藏"

        # 历史记录文件
        self.history_file = self.root_dir / "temp" / "wechat_sync_history.json"
        self.history_file.parent.mkdir(parents=True, exist_ok=True)

        self.lock = threading.Lock()
        self.is_running = False
        self.watch_clipboard = True
        self.watch_inbox = True
        self.sound_feedback = True

        self.watcher_thread: Optional[threading.Thread] = None
        self.consumer_thread: Optional[threading.Thread] = None
        self.pending_queue: "queue.Queue[Tuple[str, str, Optional[str]]]" = queue.Queue()

        self._last_clipboard_content = ""
        self.history: List[Dict[str, Any]] = self._load_history()
        self.processed_urls = {h.get("url") for h in self.history if h.get("url")}
        self.queued_urls: set = set()
        self.pending_urls: List[str] = []
        self.current_processing: Optional[str] = None
        self.recent_errors: List[Dict[str, Any]] = []

    def _load_history(self) -> List[Dict[str, Any]]:
        if self.history_file.exists():
            try:
                with open(self.history_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Failed to load wechat sync history: {e}")
        return []

    def _save_history(self):
        try:
            with open(self.history_file, "w", encoding="utf-8") as f:
                json.dump(self.history[-200:], f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Failed to save wechat sync history: {e}")

    def get_status(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "is_running": self.is_running,
                "watch_clipboard": self.watch_clipboard,
                "watch_inbox": self.watch_inbox,
                "sound_feedback": self.sound_feedback,
                "inbox_path": str(self.inbox_dir),
                "user_downloads_inbox": str(self.user_downloads_inbox),
                "total_synced": len(self.history),
                "queue_size": len(self.pending_urls),
                "current_processing": self.current_processing,
                "pending_urls": list(self.pending_urls[:10]),
                "recent_errors": self.recent_errors[-10:][::-1],
                "recent_history": self.history[-20:][::-1],
            }

    def _start_threads_locked(self):
        self._last_clipboard_content = self._get_clipboard_text()
        if not self.watcher_thread or not self.watcher_thread.is_alive():
            self.watcher_thread = threading.Thread(
                target=self._watcher_loop,
                daemon=True,
                name="WeChatClipboardInboxWatcher",
            )
            self.watcher_thread.start()
        if not self.consumer_thread or not self.consumer_thread.is_alive():
            self.consumer_thread = threading.Thread(
                target=self._consumer_loop,
                daemon=True,
                name="WeChatQueueConsumer",
            )
            self.consumer_thread.start()

    def start(self):
        with self.lock:
            if self.is_running:
                return
            self.is_running = True
            self._start_threads_locked()
            logger.info("WeChat Async Queue Sync Daemon started.")

    def stop(self):
        with self.lock:
            self.is_running = False
            logger.info("WeChat Async Queue Sync Daemon stopped.")

    def toggle(
        self,
        enable: Optional[bool] = None,
        watch_clipboard: Optional[bool] = None,
        watch_inbox: Optional[bool] = None,
        sound_feedback: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self.lock:
            if enable is not None:
                if enable and not self.is_running:
                    self.is_running = True
                    self._start_threads_locked()
                elif not enable and self.is_running:
                    self.is_running = False
            if watch_clipboard is not None:
                self.watch_clipboard = watch_clipboard
            if watch_inbox is not None:
                self.watch_inbox = watch_inbox
            if sound_feedback is not None:
                self.sound_feedback = sound_feedback
        return self.get_status()

    def _watcher_loop(self):
        logger.info("WeChat 0.3s non-blocking watcher loop initialized.")
        last_inbox_check = 0.0
        while self.is_running:
            try:
                if self.watch_clipboard:
                    self._check_clipboard()
                now = time.monotonic()
                if self.watch_inbox and (now - last_inbox_check >= 2.0):
                    self._check_inbox_folders()
                    last_inbox_check = now
            except Exception as e:
                logger.error(f"Error in WeChat watcher loop: {e}", exc_info=True)
            time.sleep(0.3)

    def _consumer_loop(self):
        logger.info("WeChat sequential background consumer loop initialized.")
        while self.is_running or not self.pending_queue.empty():
            try:
                url, channel, preferred_package = self.pending_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            with self.lock:
                self.current_processing = url
                if url in self.pending_urls:
                    self.pending_urls.remove(url)

            try:
                self.ingest_url(url, channel=channel, preferred_package=preferred_package)
            except Exception as e:
                logger.error(f"Consumer failed on {url}: {e}", exc_info=True)
            finally:
                with self.lock:
                    self.queued_urls.discard(url)
                    self.current_processing = None
                self.pending_queue.task_done()

    def _get_clipboard_text(self) -> str:
        try:
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=1.5)
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return ""

    def _normalize_url(self, url: str) -> str:
        if not url:
            return ""
        clean = url.strip()
        clean = re.sub(r'#.*$', '', clean)
        clean = clean.rstrip(").,，。；;】]}'\"`")
        try:
            parsed = urlparse(clean)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return ""
            host = (parsed.hostname or "").lower()
            if not host or host in LOCAL_HOSTS:
                return ""
        except Exception:
            return ""
        return clean

    def _is_ignored_asset_url(self, url: str) -> bool:
        try:
            path_lower = (urlparse(url).path or "").lower()
            return path_lower.endswith(IGNORED_EXTENSIONS)
        except Exception:
            return False

    def _is_allowed_clipboard_domain(self, url: str) -> bool:
        try:
            host = (urlparse(url).hostname or "").lower()
            return any(host == dom or host.endswith(f".{dom}") for dom in ALLOWED_CLIPBOARD_DOMAINS)
        except Exception:
            return False

    def extract_urls(self, text: str, strict_domains: bool = True) -> List[str]:
        """从文本中提取合法的知识 URL，过滤本地回环与静态资源后缀"""
        if not text:
            return []
        raw_matches = GENERAL_URL_PATTERN.findall(text)
        extracted: List[str] = []
        seen = set()
        for raw in raw_matches:
            clean = self._normalize_url(raw)
            if not clean or clean in seen:
                continue
            if self._is_ignored_asset_url(clean):
                continue
            if strict_domains and not self._is_allowed_clipboard_domain(clean):
                continue
            seen.add(clean)
            extracted.append(clean)
        return extracted

    def _play_enqueue_sound(self):
        if not self.sound_feedback:
            return
        try:
            if POP_SOUND_PATH.exists():
                subprocess.Popen(
                    ["afplay", str(POP_SOUND_PATH)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception as e:
            logger.debug(f"Failed to play sound feedback: {e}")

    def enqueue_url_detailed(
        self,
        url: str,
        channel: str = "剪贴板队列捕获",
        preferred_package: Optional[str] = None,
        force: bool = False,
    ) -> str:
        """非阻塞快速入队，返回精确状态: queued / already_queued / already_synced / invalid"""
        clean = self._normalize_url(url)
        if not clean or self._is_ignored_asset_url(clean):
            return "invalid"

        canon = canonicalize_url(clean)
        with self.lock:
            queued_canons = {canonicalize_url(u) for u in self.queued_urls}
            current_canon = canonicalize_url(self.current_processing) if self.current_processing else ""
            if canon and (canon in queued_canons or canon == current_canon):
                return "already_queued"
            if not force:
                processed_canons = {canonicalize_url(u) for u in self.processed_urls}
                if (clean in self.processed_urls) or (canon and canon in processed_canons):
                    return "already_synced"
                if self.pm.find_existing_source_by_url(clean):
                    return "already_synced"
            self.queued_urls.add(clean)
            self.pending_urls.append(clean)
            self.recent_errors = [e for e in self.recent_errors if e.get("url") != clean]
            self.pending_queue.put((clean, channel, preferred_package))

        logger.info(f"Enqueued URL for async ingestion ({channel}): {clean}")
        self._play_enqueue_sound()
        return "queued"

    def enqueue_url(
        self,
        url: str,
        channel: str = "剪贴板队列捕获",
        preferred_package: Optional[str] = None,
        force: bool = False,
    ) -> bool:
        """非阻塞快速入队并播放清脆入队音效"""
        return self.enqueue_url_detailed(url, channel=channel, preferred_package=preferred_package, force=force) == "queued"

    def _check_clipboard(self) -> int:
        text = self._get_clipboard_text()
        if not text or text == self._last_clipboard_content:
            return 0

        self._last_clipboard_content = text
        urls = self.extract_urls(text, strict_domains=True)
        added = 0
        for url in urls:
            if self.enqueue_url(url, channel="剪贴板队列捕获"):
                added += 1
        return added

    def _check_inbox_folders(self) -> int:
        candidate_dirs = [self.inbox_dir]
        if self.user_downloads_inbox.exists() and self.user_downloads_inbox.is_dir():
            candidate_dirs.append(self.user_downloads_inbox)

        added = 0
        for folder in candidate_dirs:
            try:
                for file_path in folder.iterdir():
                    if file_path.is_file() and not file_path.name.startswith((".", "[已入库]")):
                        added += self._process_inbox_file(file_path)
            except Exception as e:
                logger.error(f"Error reading inbox folder {folder}: {e}")
        return added

    def _process_inbox_file(self, file_path: Path) -> int:
        ext = file_path.suffix.lower()
        extracted_urls: List[str] = []

        try:
            # 1. macOS .webloc 书签文件
            if ext == ".webloc":
                try:
                    with open(file_path, "rb") as f:
                        plist_data = plistlib.load(f)
                        url_val = plist_data.get("URL")
                        if url_val:
                            extracted_urls.extend(self.extract_urls(str(url_val), strict_domains=False))
                except Exception as e:
                    logger.warning(f"Failed to parse .webloc {file_path}: {e}")

            # 2. Windows/通用 .url 快捷方式
            elif ext == ".url":
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r'URL=(https?://[^\r\n]+)', content)
                    if m:
                        extracted_urls.extend(self.extract_urls(m.group(1), strict_domains=False))
                except Exception as e:
                    logger.warning(f"Failed to parse .url {file_path}: {e}")

            # 3. .txt / .html / .htm / .md 导出文件
            elif ext in [".txt", ".html", ".htm", ".md"]:
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    extracted_urls.extend(self.extract_urls(content, strict_domains=False))
                except Exception as e:
                    logger.warning(f"Failed to parse text/html {file_path}: {e}")

            added = 0
            if extracted_urls:
                for u in extracted_urls:
                    if self.enqueue_url(u, channel=f"投递箱文件 ({file_path.name})"):
                        added += 1

                try:
                    new_name = f"[已入库]_{datetime.now().strftime('%m%d_%H%M')}_{file_path.name}"
                    file_path.rename(file_path.parent / new_name)
                except Exception:
                    pass
            return added
        except Exception as e:
            logger.error(f"Failed to process inbox file {file_path}: {e}")
            return 0

    def ingest_url(self, url: str, channel: str = "微信自动同步", preferred_package: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
        """核心处理方法：单条知识链接全自动结构化入库与 Git 归档"""
        clean_url = self._normalize_url(url)
        if not clean_url:
            return {"success": False, "message": "非有效的知识链接 (需为非本地的 http/https 地址)"}

        if not force:
            existing = self.pm.find_existing_source_by_url(clean_url)
            if existing:
                return {
                    "success": True,
                    "skipped": True,
                    "already_exists": True,
                    "title": existing.get("title") or "",
                    "package_id": existing.get("package_id"),
                    "package_name": existing.get("package_name"),
                    "domain_name": existing.get("domain_name"),
                    "sub_category_name": existing.get("sub_category_name"),
                    "message": f"该文章已在知识库中（{existing.get('package_name')}），已自动跳过",
                }

        logger.info(f"Ingesting URL: {clean_url} via {channel}")

        try:
            # 1. 抓取与解析正文，同时离线化高清配图/关键帧
            item = self.dispatcher.dispatch(clean_url)

            # 2. 结构化入库与自动路由
            pkg_id, source_path = self.pm.ingest_item(item, preferred_package=preferred_package)
            pkg = self.pm.get_package(pkg_id)
            pkg_name = pkg.get("name", pkg_id) if pkg else pkg_id
            domain_name = pkg.get("domain_name", "通用") if pkg else "通用"
            sub_name = pkg.get("sub_category_name", "专题") if pkg else "专题"

            # 3. 自动 Git Commit
            commit_msg = f"feat(wechat-sync): auto ingest: 《{item.title[:30]}》 into {pkg_name}"
            commit_hash = self.git_mgr.commit(commit_msg)

            # 4. 记录同步历史
            record = {
                "id": f"wechat_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                "title": item.title,
                "url": clean_url,
                "author": item.author,
                "channel": channel,
                "package_id": pkg_id,
                "package_name": pkg_name,
                "domain_name": domain_name,
                "sub_category_name": sub_name,
                "synced_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "commit_hash": commit_hash[:7] if commit_hash else "local",
            }
            with self.lock:
                self.history.append(record)
                self.processed_urls.add(clean_url)
                self.recent_errors = [e for e in self.recent_errors if e.get("url") != clean_url]
                self._save_history()

            # 5. 触发 macOS 原生桌面通知
            self._notify_user(item.title, f"已结构化归入 [{domain_name} > {sub_name}]")

            logger.info(f"Successfully synced 《{item.title}》 into package {pkg_id}")
            return {
                "success": True,
                "title": item.title,
                "package_id": pkg_id,
                "package_name": pkg_name,
                "domain_name": domain_name,
                "sub_category_name": sub_name,
                "commit": commit_hash,
                "message": f"成功自动结构化《{item.title}》并归入「{domain_name} > {sub_name}」",
            }
        except Exception as e:
            err_msg = str(e)
            logger.error(f"Error ingesting URL {clean_url}: {err_msg}", exc_info=True)
            with self.lock:
                self.recent_errors.append({
                    "url": clean_url,
                    "channel": channel,
                    "error": err_msg,
                    "failed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                self.recent_errors = self.recent_errors[-30:]
            return {"success": False, "message": f"采集入库异常: {err_msg}"}

    def _notify_user(self, title: str, subtitle: str):
        """macOS 原生横幅通知"""
        try:
            safe_title = title.replace('"', '\\"').replace("'", "\\'")[:40]
            safe_sub = subtitle.replace('"', '\\"').replace("'", "\\'")[:40]
            script = f'display notification "{safe_sub}" with title "知识库已自动结构化入库" subtitle "{safe_title}"'
            subprocess.run(["osascript", "-e", script], capture_output=True, timeout=2.0)
        except Exception as e:
            logger.debug(f"Failed to display notification: {e}")
