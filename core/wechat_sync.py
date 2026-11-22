"""
WeChat Favorites Automatic Sync Manager
微信收藏夹自动连接与智能结构化入库引擎

核心功能：
1. 剪贴板隔空无感监听 (Universal Clipboard Watcher)：
   用户在手机或Mac微信中阅读文章并点击「复制链接」或「收藏」，
   借助苹果生态通用剪贴板，后台自动秒级捕获微信文章链接并全自动结构化入库。
2. 微信收藏投递箱监听 (Inbox Folder Watcher)：
   监控 wechat_favorites_inbox 与 ~/Downloads/微信收藏 目录，
   支持直接从微信拖出或保存的 .webloc、.url、.txt、.html 快速解析入库。
3. 移动端快捷指令与 Webhook 直连通道 (/api/wechat/favorite)：
   支持 iOS 快捷指令与移动设备一键推送。
4. 全自动多模态图文离线、知识矩阵提炼、精准归包、Git 原子提交与 macOS 桌面通知。
"""
import json
import logging
import os
import plistlib
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("hermes.wechat_sync")

WECHAT_URL_PATTERN = re.compile(r'https?://mp\.weixin\.qq\.com/s(?:/[a-zA-Z0-9_\-]+|\?[^ \r\n\t\"\'<>]+)')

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
        self.worker_thread: Optional[threading.Thread] = None

        self._last_clipboard_content = ""
        self.history: List[Dict[str, Any]] = self._load_history()
        self.processed_urls = {h.get("url") for h in self.history if h.get("url")}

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
                "inbox_path": str(self.inbox_dir),
                "user_downloads_inbox": str(self.user_downloads_inbox),
                "total_synced": len(self.history),
                "recent_history": self.history[-20:][::-1]
            }

    def start(self):
        with self.lock:
            if self.is_running:
                return
            self.is_running = True
            self.worker_thread = threading.Thread(target=self._run_loop, daemon=True, name="WeChatFavoritesWatcher")
            self.worker_thread.start()
            logger.info("WeChat Favorites Sync Daemon started.")

    def stop(self):
        with self.lock:
            self.is_running = False
            logger.info("WeChat Favorites Sync Daemon stopped.")

    def toggle(self, enable: Optional[bool] = None, watch_clipboard: Optional[bool] = None, watch_inbox: Optional[bool] = None) -> Dict[str, Any]:
        with self.lock:
            if enable is not None:
                if enable and not self.is_running:
                    self.is_running = True
                    self.worker_thread = threading.Thread(target=self._run_loop, daemon=True, name="WeChatFavoritesWatcher")
                    self.worker_thread.start()
                elif not enable and self.is_running:
                    self.is_running = False
            if watch_clipboard is not None:
                self.watch_clipboard = watch_clipboard
            if watch_inbox is not None:
                self.watch_inbox = watch_inbox
        return self.get_status()

    def _run_loop(self):
        logger.info("WeChat sync loop initialized.")
        while self.is_running:
            try:
                if self.watch_clipboard:
                    self._check_clipboard()
                if self.watch_inbox:
                    self._check_inbox_folders()
            except Exception as e:
                logger.error(f"Error in WeChat sync loop: {e}", exc_info=True)
            time.sleep(2.0)

    def _get_clipboard_text(self) -> str:
        try:
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return ""

    def _check_clipboard(self):
        text = self._get_clipboard_text()
        if not text or text == self._last_clipboard_content:
            return

        self._last_clipboard_content = text
        urls = WECHAT_URL_PATTERN.findall(text)
        for url in urls:
            clean_url = self._normalize_wechat_url(url)
            if clean_url and clean_url not in self.processed_urls:
                logger.info(f"Detected new WeChat article URL in clipboard: {clean_url}")
                self.ingest_url(clean_url, channel="通用剪贴板无感捕获")

    def _check_inbox_folders(self):
        candidate_dirs = [self.inbox_dir]
        if self.user_downloads_inbox.exists() and self.user_downloads_inbox.is_dir():
            candidate_dirs.append(self.user_downloads_inbox)

        for folder in candidate_dirs:
            try:
                for file_path in folder.iterdir():
                    if file_path.is_file() and not file_path.name.startswith((".", "[已入库]")):
                        self._process_inbox_file(file_path)
            except Exception as e:
                logger.error(f"Error reading inbox folder {folder}: {e}")

    def _process_inbox_file(self, file_path: Path):
        ext = file_path.suffix.lower()
        extracted_urls = []

        try:
            # 1. macOS .webloc 书签文件
            if ext == ".webloc":
                try:
                    with open(file_path, "rb") as f:
                        plist_data = plistlib.load(f)
                        url_val = plist_data.get("URL")
                        if url_val and "mp.weixin.qq.com" in url_val:
                            extracted_urls.append(url_val)
                except Exception as e:
                    logger.warning(f"Failed to parse .webloc {file_path}: {e}")

            # 2. Windows/通用 .url 快捷方式
            elif ext == ".url":
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r'URL=(https?://mp\.weixin\.qq\.com/[^\r\n]+)', content)
                    if m:
                        extracted_urls.append(m.group(1))
                except Exception as e:
                    logger.warning(f"Failed to parse .url {file_path}: {e}")

            # 3. .txt 文本 / .html 导出文件
            elif ext in [".txt", ".html", ".htm", ".md"]:
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    found = WECHAT_URL_PATTERN.findall(content)
                    extracted_urls.extend(found)
                except Exception as e:
                    logger.warning(f"Failed to parse text/html {file_path}: {e}")

            if extracted_urls:
                for u in extracted_urls:
                    clean_u = self._normalize_wechat_url(u)
                    if clean_u:
                        self.ingest_url(clean_u, channel=f"投递箱文件 ({file_path.name})")

                # 处理完成后重命名标记
                try:
                    new_name = f"[已入库]_{datetime.now().strftime('%m%d_%H%M')}_{file_path.name}"
                    file_path.rename(file_path.parent / new_name)
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Failed to process inbox file {file_path}: {e}")

    def _normalize_wechat_url(self, url: str) -> str:
        url = url.strip()
        # 清理多余尾缀
        url = re.sub(r'#.*$', '', url)
        if "mp.weixin.qq.com" in url:
            return url
        return ""

    def ingest_url(self, url: str, channel: str = "微信自动同步", preferred_package: Optional[str] = None) -> Dict[str, Any]:
        """核心处理方法：单篇微信文章全自动结构化入库与 Git 归档"""
        clean_url = self._normalize_wechat_url(url)
        if not clean_url:
            return {"success": False, "message": "非有效的微信公众号文章链接"}

        logger.info(f"Ingesting WeChat Favorite: {clean_url} via {channel}")

        try:
            # 1. 抓取与解析微信正文，同时离线化高清配图
            item = self.dispatcher.dispatch(clean_url)
            
            # 2. 结构化入库与自动路由
            pkg_id, source_path = self.pm.ingest_item(item, preferred_package=preferred_package)
            pkg = self.pm.get_package(pkg_id)
            pkg_name = pkg.get("name", pkg_id) if pkg else pkg_id
            domain_name = pkg.get("domain_name", "通用") if pkg else "通用"
            sub_name = pkg.get("sub_category_name", "专题") if pkg else "专题"

            # 3. 自动 Git Commit
            commit_msg = f"feat(wechat-sync): auto ingest from wechat favorite: 《{item.title[:30]}》 into {pkg_name}"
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
                "commit_hash": commit_hash[:7] if commit_hash else "local"
            }
            with self.lock:
                self.history.append(record)
                self.processed_urls.add(clean_url)
                self._save_history()

            # 5. 触发 macOS 原生桌面通知
            self._notify_user(item.title, f"已结构化归入 [{domain_name} > {sub_name}]")

            logger.info(f"Successfully synced WeChat article 《{item.title}》 into package {pkg_id}")
            return {
                "success": True,
                "title": item.title,
                "package_id": pkg_id,
                "package_name": pkg_name,
                "domain_name": domain_name,
                "sub_category_name": sub_name,
                "commit": commit_hash,
                "message": f"成功自动结构化《{item.title}》并归入「{domain_name} > {sub_name}」"
            }
        except Exception as e:
            logger.error(f"Error ingesting WeChat article {clean_url}: {e}", exc_info=True)
            return {"success": False, "message": f"采集入库异常: {str(e)}"}

    def _notify_user(self, title: str, subtitle: str):
        """macOS 原生横幅通知"""
        try:
            safe_title = title.replace('"', '\\"').replace("'", "\\'")[:40]
            safe_sub = subtitle.replace('"', '\\"').replace("'", "\\'")[:40]
            script = f'display notification "{safe_sub}" with title "微信收藏已自动入库" subtitle "{safe_title}"'
            subprocess.run(["osascript", "-e", script], capture_output=True, timeout=2.0)
        except Exception as e:
            logger.debug(f"Failed to display notification: {e}")
