"""
WeChat ClawBot (Tencent iLink Protocol) Native Client
内置腾讯官方 iLink 微信 Bot 长轮询引擎（无需 WorkBuddy 客户端、无需公网服务器/内网穿透）：
1. 网页扫码绑定（/ilink/bot/get_bot_qrcode & get_qrcode_status），凭证仅保存在本地 local_clawbot_config.json（已加入 .gitignore）。
2. 长轮询接收个人微信转发链接/文章卡片与查询指令（/ilink/bot/getupdates）。
3. 自动规范化查重、抓取原图、调用大模型结构化归包并在微信秒回结果（/ilink/bot/sendmessage）。
"""
import base64
import io
import json
import logging
import random
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import httpx

logger = logging.getLogger("hermes.clawbot")

CONFIG_FILE = Path(__file__).resolve().parent.parent / "local_clawbot_config.json"
DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "1.0.2"

URL_PATTERN = re.compile(r'https?://[^\s<>"\'\]）}，。；]+')
IGNORED_MEDIA_HOSTS = ("mmbiz.qpic.cn", "wx.qlogo.cn", "thirdwx.qlogo.cn", "ilinkai.weixin.qq.com")
IGNORED_STATIC_EXTS = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico",
    ".mp4", ".mp3", ".wav", ".silk", ".css", ".js", ".woff", ".woff2",
)


def _mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def _render_qr_data_url(content: str) -> str:
    if not content:
        return ""
    try:
        import segno

        qr = segno.make(content)
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=6, border=2, xmldecl=False)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/svg+xml;base64,{b64}"
    except Exception as e:
        logger.warning(f"Failed to render QR SVG: {e}")
        return ""


class WeChatClawBotManager:
    def __init__(self, pm, wechat_sync, exporter):
        self.pm = pm
        self.wechat_sync = wechat_sync
        self.exporter = exporter

        self.lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

        self._seen_ids: deque = deque(maxlen=500)
        self._seen_id_set: Set[str] = set()

        self.state: str = "unbound"  # unbound | running | paused | expired | error
        self.last_error: str = ""
        self.last_poll_ok_at: str = ""
        self.handled_count: int = 0
        self.recent_events: List[Dict[str, Any]] = []

        self.config: Dict[str, Any] = self._load_config()
        if self.config.get("bot_token") and self.config.get("enabled", True):
            self.start_polling()
        elif self.config.get("bot_token"):
            self.state = "paused"

    def _default_config(self) -> Dict[str, Any]:
        return {
            "enabled": False,
            "bot_token": "",
            "ilink_bot_id": "",
            "ilink_user_id": "",
            "base_url": DEFAULT_BASE_URL,
            "get_updates_buf": "",
            "bound_at": "",
        }

    def _load_config(self) -> Dict[str, Any]:
        cfg = self._default_config()
        if CONFIG_FILE.exists():
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg.update(raw)
            except Exception as e:
                logger.warning(f"Failed to load clawbot config: {e}")
        if not cfg.get("base_url"):
            cfg["base_url"] = DEFAULT_BASE_URL
        return cfg

    def _save_config(self):
        try:
            CONFIG_FILE.write_text(
                json.dumps(self.config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.error(f"Failed to save clawbot config: {e}")

    def _record_event(self, kind: str, summary: str, detail: str = ""):
        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "kind": kind,
            "summary": summary,
            "detail": detail,
        }
        with self.lock:
            self.recent_events.insert(0, entry)
            self.recent_events = self.recent_events[:20]
            if kind in ("ingested", "skipped", "search", "status"):
                self.handled_count += 1

    def get_status(self) -> Dict[str, Any]:
        with self.lock:
            has_token = bool((self.config.get("bot_token") or "").strip())
            state = self.state
            if not has_token and state not in ("expired", "error"):
                state = "unbound"
            return {
                "bound": has_token,
                "enabled": bool(self.config.get("enabled", False)),
                "state": state,
                "bot_id_masked": _mask_secret(self.config.get("ilink_bot_id", "")),
                "user_id_masked": _mask_secret(self.config.get("ilink_user_id", "")),
                "base_url": self.config.get("base_url") or DEFAULT_BASE_URL,
                "bound_at": self.config.get("bound_at") or "",
                "last_poll_ok_at": self.last_poll_ok_at,
                "last_error": self.last_error,
                "handled_count": self.handled_count,
                "recent_events": list(self.recent_events),
            }

    def _build_headers(self, bot_token: str) -> Dict[str, str]:
        rand_uin = str(random.randint(100000, 2**32 - 1)).encode("ascii")
        x_uin = base64.b64encode(rand_uin).decode("ascii")
        return {
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "Authorization": f"Bearer {bot_token}",
            "X-WECHAT-UIN": x_uin,
        }

    def start_qr_login(self) -> Dict[str, Any]:
        """向腾讯 iLink 申请扫码登录二维码并渲染为本地内联 SVG"""
        try:
            with httpx.Client(trust_env=False, timeout=15.0) as client:
                resp = client.get(
                    f"{DEFAULT_BASE_URL}/ilink/bot/get_bot_qrcode",
                    params={"bot_type": 3},
                )
            if resp.status_code != 200:
                return {"success": False, "message": f"获取二维码失败: HTTP {resp.status_code}"}
            data = resp.json()
            qrcode = (data.get("qrcode") or "").strip()
            img_content = (data.get("qrcode_img_content") or "").strip()
            if not qrcode or not img_content:
                return {"success": False, "message": f"二维码响应缺少必要字段: {data}"}

            qr_data_url = _render_qr_data_url(img_content)
            return {
                "success": True,
                "qrcode": qrcode,
                "qrcode_img_content": img_content,
                "qr_data_url": qr_data_url,
            }
        except Exception as e:
            logger.error(f"start_qr_login failed: {e}", exc_info=True)
            return {"success": False, "message": f"请求微信二维码异常: {e}"}

    def poll_qr_status(self, qrcode: str) -> Dict[str, Any]:
        """轮询微信扫码状态；确认登录后自动持久化凭证并启动长轮询"""
        clean_qr = (qrcode or "").strip()
        if not clean_qr:
            return {"success": False, "status": "expired", "message": "无效的二维码标识"}

        try:
            with httpx.Client(trust_env=False, timeout=38.0) as client:
                resp = client.get(
                    f"{DEFAULT_BASE_URL}/ilink/bot/get_qrcode_status",
                    params={"qrcode": clean_qr},
                )
            if resp.status_code != 200:
                return {"success": False, "status": "error", "message": f"查询扫码状态 HTTP {resp.status_code}"}

            data = resp.json()
            status = (data.get("status") or "wait").strip()
            bot_token = (data.get("bot_token") or "").strip()

            if status == "confirmed" or bot_token:
                if not bot_token:
                    return {"success": False, "status": "error", "message": "扫码已确认但未返回 bot_token"}
                with self.lock:
                    self.config["bot_token"] = bot_token
                    self.config["ilink_bot_id"] = (data.get("ilink_bot_id") or "").strip()
                    self.config["ilink_user_id"] = (data.get("ilink_user_id") or "").strip()
                    ret_base = (data.get("baseurl") or "").strip().rstrip("/")
                    self.config["base_url"] = ret_base or DEFAULT_BASE_URL
                    self.config["get_updates_buf"] = ""
                    self.config["enabled"] = True
                    self.config["bound_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.last_error = ""
                    self._save_config()

                self.start_polling()
                self._record_event("system", "微信 ClawBot 扫码绑定成功", "已启动后台长轮询接收")
                return {
                    "success": True,
                    "status": "confirmed",
                    "message": "微信 ClawBot 绑定成功！现在可直接向微信 Bot 转发链接。",
                    "bot_status": self.get_status(),
                }

            return {
                "success": True,
                "status": status,
                "message": "已扫码，请在手机微信点击确认登录" if status == "scaned" else "",
            }
        except httpx.TimeoutException:
            return {"success": True, "status": "wait", "message": ""}
        except Exception as e:
            logger.warning(f"poll_qr_status error: {e}")
            return {"success": False, "status": "error", "message": f"轮询状态异常: {e}"}

    def start_polling(self):
        with self.lock:
            if not (self.config.get("bot_token") or "").strip():
                self.state = "unbound"
                return
            if self._poll_thread and self._poll_thread.is_alive():
                self.state = "running"
                return
            self._stop_event.clear()
            self.state = "running"
            self.last_error = ""
            self._poll_thread = threading.Thread(
                target=self._poll_loop,
                name="clawbot-ilink-poll",
                daemon=True,
            )
            self._poll_thread.start()
            logger.info("WeChat ClawBot iLink long-polling thread started.")

    def stop_polling(self):
        self._stop_event.set()
        with self.lock:
            if (self.config.get("bot_token") or "").strip():
                if self.state != "expired":
                    self.state = "paused"
            else:
                self.state = "unbound"

    def toggle(self, enable: bool) -> Dict[str, Any]:
        with self.lock:
            self.config["enabled"] = bool(enable)
            self._save_config()
        if enable:
            self.start_polling()
        else:
            self.stop_polling()
        return self.get_status()

    def unbind(self) -> Dict[str, Any]:
        self._stop_event.set()
        with self.lock:
            self.config = self._default_config()
            self.state = "unbound"
            self.last_error = ""
            self._save_config()
        self._record_event("system", "已解绑本地微信 ClawBot 凭证", "")
        return self.get_status()

    def send_text(self, to_user_id: str, context_token: str, text: str) -> bool:
        """通过 iLink sendmessage 接口回传文本到个人微信"""
        with self.lock:
            bot_token = (self.config.get("bot_token") or "").strip()
            base_url = (self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")

        if not bot_token or not to_user_id:
            return False

        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": f"kb-{uuid.uuid4().hex[:16]}",
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token or "",
                "item_list": [
                    {
                        "type": 1,
                        "text_item": {"text": text},
                    }
                ],
            },
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self._build_headers(bot_token)

        try:
            with httpx.Client(trust_env=False, timeout=15.0) as client:
                resp = client.post(
                    f"{base_url}/ilink/bot/sendmessage",
                    content=raw_body,
                    headers=headers,
                )
            if resp.status_code != 200:
                logger.warning(f"ClawBot sendmessage HTTP {resp.status_code}: {resp.text[:200]}")
                return False
            data = resp.json()
            if data.get("ret", 0) not in (0, None) or data.get("errcode", 0) not in (0, None):
                logger.warning(f"ClawBot sendmessage API error: {data}")
                return False
            return True
        except Exception as e:
            logger.warning(f"ClawBot send_text error: {e}")
            return False

    def _poll_loop(self):
        while not self._stop_event.is_set():
            with self.lock:
                if not self.config.get("enabled", False) or not (self.config.get("bot_token") or "").strip():
                    break
                bot_token = self.config["bot_token"].strip()
                base_url = (self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
                buf = self.config.get("get_updates_buf") or ""

            payload = {
                "get_updates_buf": buf,
                "base_info": {"channel_version": CHANNEL_VERSION},
            }
            raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = self._build_headers(bot_token)

            try:
                with httpx.Client(trust_env=False, timeout=45.0) as client:
                    resp = client.post(
                        f"{base_url}/ilink/bot/getupdates",
                        content=raw_body,
                        headers=headers,
                    )

                if resp.status_code == 401:
                    with self.lock:
                        self.state = "expired"
                        self.last_error = "微信登录态已过期 (HTTP 401)，请重新扫码绑定"
                        self.config["enabled"] = False
                        self._save_config()
                    break

                if resp.status_code != 200:
                    with self.lock:
                        self.last_error = f"getupdates HTTP {resp.status_code}"
                    time.sleep(3)
                    continue

                data = resp.json()
                ret_code = data.get("ret", 0)
                err_code = data.get("errcode", 0)
                if ret_code == -14 or err_code == -14:
                    with self.lock:
                        self.state = "expired"
                        self.last_error = "微信登录态已过期，请重新扫码绑定"
                        self.config["enabled"] = False
                        self._save_config()
                    self._record_event("error", "微信 Bot 会话已过期，请重新扫码", "")
                    break

                if ret_code not in (0, None) or err_code not in (0, None):
                    with self.lock:
                        self.last_error = f"iLink ret={ret_code}, err={err_code} {data.get('errmsg', '')}".strip()
                    time.sleep(3)
                    continue

                with self.lock:
                    self.state = "running"
                    self.last_error = ""
                    self.last_poll_ok_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    new_buf = data.get("get_updates_buf")
                    if isinstance(new_buf, str) and new_buf != buf:
                        self.config["get_updates_buf"] = new_buf
                        self._save_config()

                for msg in data.get("msgs") or []:
                    if not isinstance(msg, dict):
                        continue
                    # 仅处理用户发来的消息 (message_type == 1 或未标注)
                    if msg.get("message_type") == 2:
                        continue
                    dedup_key = str(msg.get("msg_id") or msg.get("seq") or msg.get("client_id") or "")
                    if dedup_key:
                        with self.lock:
                            if dedup_key in self._seen_id_set:
                                continue
                            if len(self._seen_ids) == self._seen_ids.maxlen:
                                oldest = self._seen_ids.popleft()
                                self._seen_id_set.discard(oldest)
                            self._seen_ids.append(dedup_key)
                            self._seen_id_set.add(dedup_key)

                    threading.Thread(
                        target=self._handle_message,
                        args=(msg,),
                        daemon=True,
                    ).start()

            except httpx.TimeoutException:
                # 正常长轮询超时，继续下一轮
                with self.lock:
                    if self.state == "running":
                        self.last_poll_ok_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                continue
            except Exception as e:
                logger.warning(f"ClawBot getupdates exception: {e}")
                with self.lock:
                    self.last_error = str(e)
                time.sleep(3)

    def _extract_text_from_msg(self, msg: Dict[str, Any]) -> str:
        parts: List[str] = []
        for item in msg.get("item_list") or []:
            if not isinstance(item, dict):
                continue
            ti = item.get("text_item")
            if isinstance(ti, dict) and ti.get("text"):
                parts.append(str(ti["text"]).strip())
        if not parts and isinstance(msg.get("text"), dict) and msg["text"].get("content"):
            parts.append(str(msg["text"]["content"]).strip())
        return "\n".join(parts).strip()

    def _extract_urls_from_msg(self, msg: Any) -> List[str]:
        """递归扫描整个 msg payload（含引用/卡片/链接对象）中的有效知识 URL"""
        collected: List[str] = []

        def _walk(node: Any):
            if isinstance(node, str):
                for raw in URL_PATTERN.findall(node):
                    collected.append(raw)
            elif isinstance(node, dict):
                for v in node.values():
                    _walk(v)
            elif isinstance(node, list):
                for elem in node:
                    _walk(elem)

        _walk(msg)

        unique: List[str] = []
        seen: Set[str] = set()
        for raw in collected:
            clean = re.sub(r'#.*$', '', raw.strip()).rstrip(").,，。；;】]}'\"`")
            try:
                parsed = urlparse(clean)
                host = (parsed.hostname or "").lower()
                path = (parsed.path or "").lower()
                if parsed.scheme not in ("http", "https") or not host:
                    continue
                if any(host == h or host.endswith(f".{h}") for h in IGNORED_MEDIA_HOSTS):
                    continue
                if path.endswith(IGNORED_STATIC_EXTS):
                    continue
                if clean not in seen:
                    seen.add(clean)
                    unique.append(clean)
            except Exception:
                continue
        return unique

    def _handle_message(self, msg: Dict[str, Any]):
        from_user = (msg.get("from_user_id") or msg.get("from_user") or "").strip()
        context_token = (msg.get("context_token") or "").strip()
        if not from_user:
            return

        text = self._extract_text_from_msg(msg)
        urls = self._extract_urls_from_msg(msg)

        # 1. 检索指令：查 xxx / 搜 xxx / /search xxx
        search_m = re.match(r'^(?:查|搜|/search)\s+(.+)$', text, re.IGNORECASE)
        if search_m and not urls:
            kw = search_m.group(1).strip()
            res = self.exporter.search(kw)
            pkgs = res.get("packages") or []
            srcs = res.get("sources") or []
            if not pkgs and not srcs:
                self.send_text(from_user, context_token, f"🔍 未找到与「{kw}」相关的知识资产或文档。")
                self._record_event("search", f"检索「{kw}」无结果")
                return

            lines = [f"🔍 知识库检索「{kw}」结果："]
            if pkgs:
                lines.append("\n📦 相关资产包：")
                for p in pkgs[:5]:
                    lines.append(f"• {p.get('name')}（得分 {p.get('score')}）")
            if srcs:
                lines.append("\n📄 相关脱机文档：")
                for s in srcs[:5]:
                    lines.append(f"• [{s.get('package_name')}] {s.get('filename')}")
            self.send_text(from_user, context_token, "\n".join(lines))
            self._record_event("search", f"检索「{kw}」命中 {len(pkgs)} 包 / {len(srcs)} 篇")
            return

        # 2. 状态/帮助指令
        if text.lower() in ("状态", "统计", "帮助", "help", "/help", "/status") and not urls:
            pkgs = self.pm.list_packages()
            total_docs = sum(int(p.get("item_count", 0) or 0) for p in pkgs)
            reply = (
                f"📚 知识资产中心实时状态\n"
                f"• 资产包总数：{len(pkgs)} 个\n"
                f"• 脱机文档数：{total_docs} 篇\n\n"
                f"💡 使用方式：\n"
                f"1. 直接转发/粘贴文章或 B站 链接 → 自动去重并大模型结构化入库\n"
                f"2. 发送「强制 链接」→ 忽略去重强制重新结构化\n"
                f"3. 发送「查 关键词」→ 全库检索知识卡片与文档"
            )
            self.send_text(from_user, context_token, reply)
            self._record_event("status", f"查询状态 ({len(pkgs)}包·{total_docs}篇)")
            return

        # 3. 链接入库（支持单条与多条，支持 "强制" 前缀）
        if urls:
            force = text.startswith("强制")
            target_urls = urls[:10]
            if len(target_urls) == 1:
                u = target_urls[0]
                if not force:
                    existing = self.pm.find_existing_source_by_url(u)
                    if existing:
                        self.send_text(
                            from_user,
                            context_token,
                            f"⏭️ 该文章已收录于「{existing.get('package_name')}」（{existing.get('domain_name')} > {existing.get('sub_category_name')}），已自动跳过。\n如需重新解析，请发送：强制 {u}",
                        )
                        self._record_event("skipped", f"跳过重复链接: {existing.get('title', '')[:30]}")
                        return

                self.send_text(from_user, context_token, "⏳ 收到链接，正在抓取正文配图并调用大模型结构化整理...")
                res = self.wechat_sync.ingest_url(u, channel="微信 ClawBot 转发", force=force)
                if res.get("success"):
                    if res.get("skipped"):
                        self.send_text(
                            from_user,
                            context_token,
                            f"⏭️ {res.get('message')}",
                        )
                        self._record_event("skipped", f"跳过: {res.get('title', '')[:30]}")
                    else:
                        reply = (
                            f"✅ 已结构化入库！\n"
                            f"📄 《{res.get('title')}》\n"
                            f"📁 分类：{res.get('domain_name')} > {res.get('sub_category_name')}\n"
                            f"📦 资产包：{res.get('package_name')}"
                        )
                        self.send_text(from_user, context_token, reply)
                        self._record_event("ingested", f"入库《{str(res.get('title', ''))[:26]}》", f"{res.get('domain_name')} > {res.get('sub_category_name')}")
                else:
                    err = res.get("message") or "采集失败"
                    self.send_text(from_user, context_token, f"❌ 入库失败：{err}")
                    self._record_event("error", f"入库失败: {u[:36]}", err)
                return

            # 多条链接批量汇报
            self.send_text(from_user, context_token, f"⏳ 收到 {len(target_urls)} 条链接，正在逐篇去重与结构化整理...")
            ok_cnt, skip_cnt, err_cnt = 0, 0, 0
            summary_lines = []
            for u in target_urls:
                res = self.wechat_sync.ingest_url(u, channel="微信 ClawBot 批量转发", force=force)
                if res.get("success") and res.get("skipped"):
                    skip_cnt += 1
                    summary_lines.append(f"⏭️ 跳过：{str(res.get('title', ''))[:24]}")
                elif res.get("success"):
                    ok_cnt += 1
                    summary_lines.append(f"✅ {str(res.get('title', ''))[:22]} → {res.get('package_name')}")
                else:
                    err_cnt += 1
                    summary_lines.append(f"❌ 失败：{str(res.get('message', ''))[:30]}")
            self.send_text(
                from_user,
                context_token,
                f"📚 批量处理完成（新增 {ok_cnt} · 跳过 {skip_cnt} · 失败 {err_cnt}）：\n" + "\n".join(summary_lines[:10]),
            )
            self._record_event("ingested", f"批量入库 {ok_cnt} 篇 / 跳过 {skip_cnt} 篇")
            return

        # 4. 纯文本默认提示
        self.send_text(
            from_user,
            context_token,
            "👋 已连接「知识资产中心」\n• 直接转发公众号/B站/网页链接给我，即可自动结构化入库\n• 发送「查 关键词」可检索已收录知识\n• 发送「状态」可查看全库统计",
        )
