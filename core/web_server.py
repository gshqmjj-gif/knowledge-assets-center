"""
Hermes Knowledge Base Web Server & API
提供本地可视化操作台：多级知识分层、全局检索、一键采集、多渠道知识库浏览、关键帧视觉预览、一键导出给 Cursor / Codex / Hermes
"""
import logging
import re
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import PACKAGES_DIR, PRIMARY_DOMAINS
from core.agent_exporter import AgentExporter
from core.clawbot_client import WeChatClawBotManager
from core.git_manager import GitManager
from core.package_manager import KnowledgePackageManager
from core.wechat_sync import WeChatSyncManager
from crawlers.dispatcher import CrawlerDispatcher

logger = logging.getLogger("hermes.web")

app = FastAPI(title="知识资产中心 (Knowledge Assets Hub)", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

pm = KnowledgePackageManager()
exporter = AgentExporter(pm)
git_mgr = GitManager()
dispatcher = CrawlerDispatcher()
wechat_sync = WeChatSyncManager(pm, dispatcher, git_mgr)
clawbot = WeChatClawBotManager(pm=pm, wechat_sync=wechat_sync, exporter=exporter)

@app.on_event("startup")
def startup_wechat_sync():
    wechat_sync.start()

# 静态资源挂载 (查看关键帧与架构图)
app.mount("/packages", StaticFiles(directory=str(PACKAGES_DIR)), name="packages")

# 兼容 Markdown 内部相对路径请求降级路由
@app.get("/keyframes/{file_path:path}")
def get_keyframe_fallback(file_path: str):
    from fastapi.responses import FileResponse
    for kf_file in PACKAGES_DIR.glob(f"*/keyframes/{file_path}"):
        if kf_file.is_file():
            return FileResponse(kf_file)
    raise HTTPException(status_code=404, detail="Keyframe not found")

@app.get("/assets/{file_path:path}")
def get_asset_fallback(file_path: str):
    from fastapi.responses import FileResponse
    for asset_file in PACKAGES_DIR.glob(f"*/assets/{file_path}"):
        if asset_file.is_file():
            return FileResponse(asset_file)
    raise HTTPException(status_code=404, detail="Asset not found")

class IngestRequest(BaseModel):
    url: str
    package: Optional[str] = None
    domain: Optional[str] = None
    sub_category: Optional[str] = None
    allow_create_new: Optional[bool] = False
    new_domain_key: Optional[str] = None
    new_domain_name: Optional[str] = None
    new_domain_icon: Optional[str] = None
    new_sub_key: Optional[str] = None
    new_sub_name: Optional[str] = None
    new_sub_icon: Optional[str] = None
    force_confirm: Optional[bool] = False
    force_reingest: Optional[bool] = False

class CopyRequest(BaseModel):
    text: str

class MovePackageRequest(BaseModel):
    domain: str
    sub_category: Optional[str] = None

class RenamePackageRequest(BaseModel):
    name: str
    description: Optional[str] = None

class RenameSourceRequest(BaseModel):
    file: str
    new_title: str

class MoveSourceRequest(BaseModel):
    file: str
    target_package_id: str

class RenameCategoryRequest(BaseModel):
    domain_key: str
    sub_key: Optional[str] = None
    new_name: str
    new_icon: Optional[str] = None

class CreatePackageRequest(BaseModel):
    name: str
    description: Optional[str] = ""
    domain: str
    sub_category: str

class SplitSourcePackageRequest(BaseModel):
    file: str
    new_name: str
    new_description: Optional[str] = None
    domain: Optional[str] = None
    sub_category: Optional[str] = None

class PromotePackageRequest(BaseModel):
    new_sub_name: str
    new_sub_icon: Optional[str] = "📌"
    domain_key: Optional[str] = None

class WeChatToggleRequest(BaseModel):
    enable: Optional[bool] = None
    watch_clipboard: Optional[bool] = None
    watch_inbox: Optional[bool] = None
    sound_feedback: Optional[bool] = None

class WeChatFavoriteRequest(BaseModel):
    url: Optional[str] = None
    text: Optional[str] = None
    channel: Optional[str] = "移动端/快捷指令推送"

class WeChatBatchRequest(BaseModel):
    urls: Optional[list] = None
    text: Optional[str] = None
    force: Optional[bool] = False

class LLMConfigRequest(BaseModel):
    provider: Optional[str] = None
    api_key: Optional[str] = None
    enabled: Optional[bool] = None
    base_url: Optional[str] = None
    model: Optional[str] = None

class ClawbotToggleRequest(BaseModel):
    enable: bool

@app.get("/api/clawbot/status")
def get_clawbot_status_api():
    return clawbot.get_status()

@app.post("/api/clawbot/qr/start")
def start_clawbot_qr_api():
    return clawbot.start_qr_login()

@app.get("/api/clawbot/qr/status")
def poll_clawbot_qr_api(qrcode: str):
    return clawbot.poll_qr_status(qrcode)

@app.post("/api/clawbot/toggle")
def toggle_clawbot_api(req: ClawbotToggleRequest):
    return clawbot.toggle(req.enable)

@app.post("/api/clawbot/unbind")
def unbind_clawbot_api():
    return clawbot.unbind()

@app.get("/api/llm/config")
def get_llm_config_api():
    from core.llm_client import get_public_llm_config
    return get_public_llm_config()

@app.post("/api/llm/config")
def save_llm_config_api(req: LLMConfigRequest):
    from core.llm_client import save_llm_config
    cfg = save_llm_config(
        provider=req.provider,
        api_key=req.api_key,
        enabled=req.enabled,
        base_url=req.base_url,
        model=req.model,
    )
    return {"success": True, "config": cfg, "message": f"{cfg.get('short_name', '大模型')} API 配置已保存至本地"}

@app.post("/api/llm/test")
def test_llm_config_api(req: LLMConfigRequest):
    from core.llm_client import test_llm_connection
    return test_llm_connection(
        provider=req.provider,
        api_key=req.api_key,
        base_url=req.base_url,
        model=req.model,
    )

@app.get("/api/wechat/status")
def wechat_sync_status():
    return wechat_sync.get_status()

@app.post("/api/wechat/toggle")
def wechat_sync_toggle(req: WeChatToggleRequest):
    return wechat_sync.toggle(req.enable, req.watch_clipboard, req.watch_inbox, req.sound_feedback)

@app.post("/api/wechat/favorite")
def wechat_sync_favorite(req: WeChatFavoriteRequest):
    target_url = req.url
    if not target_url and req.text:
        extracted = wechat_sync.extract_urls(req.text, strict_domains=False)
        if extracted:
            target_url = extracted[0]
    if not target_url:
        raise HTTPException(status_code=400, detail="未检测到有效的知识文章链接")
    res = wechat_sync.ingest_url(target_url, channel=req.channel or "移动端/快捷指令推送")
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("message", "采集入库失败"))
    return res

@app.post("/api/wechat/scan")
def wechat_sync_scan():
    added = 0
    added += wechat_sync._check_clipboard()
    added += wechat_sync._check_inbox_folders()
    st = wechat_sync.get_status()
    st["scanned_added"] = added
    return st

@app.post("/api/wechat/batch")
def wechat_sync_batch(req: WeChatBatchRequest):
    target_urls = list(req.urls or [])
    if req.text:
        target_urls.extend(wechat_sync.extract_urls(req.text, strict_domains=False))

    unique_urls = list(dict.fromkeys([u for u in target_urls if u]))
    if not unique_urls:
        raise HTTPException(status_code=400, detail="未提取到有效的知识链接")

    queued_count = 0
    already_queued_count = 0
    already_synced_count = 0
    for u in unique_urls:
        status = wechat_sync.enqueue_url_detailed(u, channel="批量队列导入", force=bool(req.force))
        if status == "queued":
            queued_count += 1
        elif status == "already_queued":
            already_queued_count += 1
        elif status == "already_synced":
            already_synced_count += 1

    parts = [f"共识别 {len(unique_urls)} 条链接"]
    if queued_count > 0:
        parts.append(f"新入队 {queued_count} 条")
    if already_queued_count > 0:
        parts.append(f"已在排队中 {already_queued_count} 条")
    if already_synced_count > 0:
        parts.append(f"已入库跳过 {already_synced_count} 条")
    msg = "：".join([parts[0], "，".join(parts[1:])]) if len(parts) > 1 else parts[0]
    if queued_count > 0:
        msg += "（正在后台自动抓取与结构化...）"

    return {
        "success": True,
        "queued": queued_count,
        "already_queued": already_queued_count,
        "already_synced": already_synced_count,
        "total": len(unique_urls),
        "message": msg,
    }

@app.get("/api/taxonomy")
def get_taxonomy():
    pkgs = pm.list_packages()
    stats = {}
    doc_stats = {}
    for p in pkgs:
        d = p.get("domain", "inbox")
        sub = p.get("sub_category", "default")
        stats.setdefault(d, {}).setdefault(sub, 0)
        stats[d][sub] += 1
        doc_stats.setdefault(d, {}).setdefault(sub, 0)
        doc_stats[d][sub] += int(p.get("item_count", 0) or 0)
    total_sources = sum(p.get("item_count", 0) for p in pkgs)
    return {
        "domains": PRIMARY_DOMAINS,
        "stats": stats,
        "doc_stats": doc_stats,
        "total_packages": len(pkgs),
        "total_sources": total_sources
    }

@app.get("/api/domains")
def list_domains():
    return {"domains": PRIMARY_DOMAINS}

@app.get("/api/packages")
def list_packages(domain: Optional[str] = None, sub: Optional[str] = None):
    pkgs = pm.list_packages()
    if domain and domain != "all":
        pkgs = [p for p in pkgs if p.get("domain") == domain]
    if sub and sub != "all":
        pkgs = [p for p in pkgs if p.get("sub_category") == sub]
    return {"packages": pkgs}

@app.delete("/api/packages/{package_id}")
def delete_package_api(package_id: str):
    ok = pm.delete_package(package_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Package not found")
    git_mgr.commit(f"feat(kb): delete package '{package_id}'")
    return {"success": True, "message": f"Package {package_id} deleted."}

@app.delete("/api/packages/{package_id}/sources")
def delete_source_api(package_id: str, file: str):
    ok = pm.delete_source(package_id, file)
    if not ok:
        raise HTTPException(status_code=404, detail="Source not found")
    git_mgr.commit(f"feat(kb): delete source '{file}' from '{package_id}'")
    return {"success": True, "message": f"Source {file} deleted."}

@app.post("/api/packages/{package_id}/move")
def move_package_api(package_id: str, req: MovePackageRequest):
    ok = pm.move_package(package_id, req.domain, req.sub_category)
    if not ok:
        raise HTTPException(status_code=400, detail="Failed to move package")
    git_mgr.commit(f"feat(kb): move package '{package_id}' to [{req.domain} > {req.sub_category}]")
    return {"success": True, "message": f"资产包归属已成功调整"}

@app.post("/api/packages/{package_id}/rename")
def rename_package_api(package_id: str, req: RenamePackageRequest):
    ok = pm.rename_package(package_id, req.name, req.description)
    if not ok:
        raise HTTPException(status_code=400, detail="Failed to rename package")
    git_mgr.commit(f"feat(kb): rename package '{package_id}' to '{req.name}'")
    return {"success": True, "message": f"资产包已重命名为 {req.name}"}

@app.post("/api/packages/{package_id}/sources/rename")
def rename_source_api(package_id: str, req: RenameSourceRequest):
    ok = pm.rename_source(package_id, req.file, req.new_title)
    if not ok:
        raise HTTPException(status_code=400, detail="Failed to rename source")
    git_mgr.commit(f"feat(kb): rename source '{req.file}' in '{package_id}' to '{req.new_title}'")
    return {"success": True, "message": f"文献资料已重命名为 {req.new_title}"}

@app.post("/api/packages/{package_id}/sources/move")
def move_source_api(package_id: str, req: MoveSourceRequest):
    ok = pm.move_source(package_id, req.target_package_id, req.file)
    if not ok:
        raise HTTPException(status_code=400, detail="Failed to move source")
    git_mgr.commit(f"feat(kb): move source '{req.file}' from '{package_id}' to '{req.target_package_id}'")
    return {"success": True, "message": f"文献资料已迁移至资产包 {req.target_package_id}"}

@app.post("/api/taxonomy/rename")
def rename_category_api(req: RenameCategoryRequest):
    from config import PRIMARY_DOMAINS, save_custom_domain
    if req.domain_key not in PRIMARY_DOMAINS:
        raise HTTPException(status_code=404, detail="Domain not found")

    dom = PRIMARY_DOMAINS[req.domain_key]
    if req.sub_key:
        if req.sub_key not in dom.get("sub_categories", {}):
            raise HTTPException(status_code=404, detail="Sub-category not found")
        dom["sub_categories"][req.sub_key]["name"] = req.new_name
        if req.new_icon:
            dom["sub_categories"][req.sub_key]["icon"] = req.new_icon
        save_custom_domain(
            req.domain_key, dom["name"], dom.get("icon", "📁"),
            req.sub_key, req.new_name, req.new_icon or dom["sub_categories"][req.sub_key].get("icon", "📌")
        )
    else:
        dom["name"] = req.new_name
        if req.new_icon:
            dom["icon"] = req.new_icon
        first_sub = list(dom.get("sub_categories", {}).keys())[0] if dom.get("sub_categories") else "general"
        first_sub_name = dom.get("sub_categories", {}).get(first_sub, {}).get("name", "通用")
        first_sub_icon = dom.get("sub_categories", {}).get(first_sub, {}).get("icon", "📌")
        save_custom_domain(
            req.domain_key, req.new_name, req.new_icon or dom.get("icon", "📁"),
            first_sub, first_sub_name, first_sub_icon
        )

    git_mgr.commit(f"feat(kb): rename category [{req.domain_key}/{req.sub_key or ''}] to '{req.new_name}'")
    return {"success": True, "message": f"分类板块已重命名为 {req.new_name}"}

@app.post("/api/packages/create")
def create_package_api(req: CreatePackageRequest):
    clean_slug = re.sub(r'[^a-zA-Z0-9_]', '_', req.name).strip('_').lower()
    if not clean_slug:
        clean_slug = "subproject"
    pkg_id = f"{req.domain}_{clean_slug}"[:36].rstrip('_')
    if (PACKAGES_DIR / pkg_id).exists():
        pkg_id = f"{pkg_id}_{datetime.now().strftime('%m%d_%H%M%S')}"

    dom_info = PRIMARY_DOMAINS.get(req.domain, PRIMARY_DOMAINS.get("inbox", {}))
    dom_name = dom_info.get("name", req.domain)
    sub_info = dom_info.get("sub_categories", {}).get(req.sub_category, {})
    sub_name = sub_info.get("name", req.sub_category)

    desc = req.description.strip() if req.description else f"{dom_name} > {sub_name} 独立子项目知识资产"
    pm.create_package(
        package_id=pkg_id,
        name=req.name.strip(),
        description=desc,
        domain=req.domain,
        sub_category=req.sub_category,
        tags=[dom_name, sub_name, req.name.strip()]
    )
    pm.synthesize_package(pkg_id)
    git_mgr.commit(f"feat(kb): create package '{req.name.strip()}' ({pkg_id})")
    return {"success": True, "package_id": pkg_id, "message": f"独立资产包「{req.name.strip()}」创建成功"}

@app.post("/api/packages/{package_id}/sources/split_to_new")
def split_source_to_package_api(package_id: str, req: SplitSourcePackageRequest):
    new_pkg_id = pm.split_source_to_package(
        source_package_id=package_id,
        source_filename=req.file,
        new_package_name=req.new_name,
        new_description=req.new_description,
        target_domain=req.domain,
        target_sub_category=req.sub_category
    )
    if not new_pkg_id:
        raise HTTPException(status_code=400, detail="Failed to split source to new package")
    git_mgr.commit(f"feat(kb): split source '{req.file}' from '{package_id}' to new package '{new_pkg_id}' ('{req.new_name}')")
    return {"success": True, "new_package_id": new_pkg_id, "message": f"已将资料成功拆解为独立子项目「{req.new_name}」！"}

@app.post("/api/packages/{package_id}/promote_to_subcategory")
def promote_package_api(package_id: str, req: PromotePackageRequest):
    res = pm.promote_package_to_subcategory(
        package_id=package_id,
        new_sub_name=req.new_sub_name,
        new_sub_icon=req.new_sub_icon or "📌",
        target_domain=req.domain_key
    )
    if not res:
        raise HTTPException(status_code=400, detail="Failed to promote package to subcategory")
    dom_key, sub_key = res
    git_mgr.commit(f"feat(kb): promote package '{package_id}' to subcategory '{req.new_sub_name}' in domain '{dom_key}'")
    return {"success": True, "domain_key": dom_key, "sub_key": sub_key, "message": f"资产包已升级为二级子板块「{req.new_sub_name}」！"}

@app.get("/api/search")
def search_api(q: str):
    return exporter.search(q)

@app.get("/api/packages/{package_id}")
def get_package(package_id: str):
    pkg = pm.get_package(package_id)
    if not pkg:
        raise HTTPException(status_code=404, detail="Asset package not found")
    
    pkg_dir = Path(pkg["path"])
    summary_file = pkg_dir / "SUMMARY.md"
    agent_file = pkg_dir / "AGENT_CONTEXT.md"

    summary_text = summary_file.read_text(encoding="utf-8") if summary_file.exists() else ""
    agent_text = agent_file.read_text(encoding="utf-8") if agent_file.exists() else ""

    # 获取所有关键帧图片链接
    keyframes = []
    kf_dir = pkg_dir / "keyframes"
    if kf_dir.exists():
        for f in sorted(kf_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
                keyframes.append(f"/packages/{package_id}/keyframes/{f.name}")

    # 获取所有离线正文配图/幻灯片资产链接
    assets = []
    assets_dir = pkg_dir / "assets"
    if assets_dir.exists():
        for f in sorted(assets_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
                assets.append(f"/packages/{package_id}/assets/{f.name}")

    return {
        "metadata": pkg,
        "summary": summary_text,
        "agent_context": agent_text,
        "keyframes": keyframes,
        "assets": assets,
    }

@app.post("/api/ingest")
def ingest_api(req: IngestRequest):
    try:
        import re
        if not req.force_reingest:
            existing = pm.find_existing_source_by_url(req.url)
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
                    "message": f"该链接已收录于「{existing.get('package_name')}」，已自动跳过（勾选“强制重新结构化”可重新解析）",
                }
        item = dispatcher.dispatch(req.url)

        # 1. 用户允许创建新类别
        if req.allow_create_new and req.new_domain_name and req.new_sub_name:
            import hashlib
            clean_dom = re.sub(r'[^a-zA-Z0-9_]', '_', req.new_domain_name).lower().strip('_')
            dom_key = req.new_domain_key or clean_dom or f"custom_{hashlib.md5(req.new_domain_name.encode()).hexdigest()[:6]}"
            clean_sub = re.sub(r'[^a-zA-Z0-9_]', '_', req.new_sub_name).lower().strip('_')
            sub_key = req.new_sub_key or clean_sub or f"sub_{hashlib.md5(req.new_sub_name.encode()).hexdigest()[:6]}"
            new_pkg_id = pm.create_custom_domain_and_package(
                domain_key=dom_key,
                domain_name=req.new_domain_name,
                domain_icon=req.new_domain_icon or "📁",
                sub_key=sub_key,
                sub_name=req.new_sub_name,
                sub_icon=req.new_sub_icon or "📌"
            )
            pkg_id, source_path = pm.ingest_item(
                item,
                preferred_package=new_pkg_id,
                preferred_domain=dom_key,
                preferred_sub_category=sub_key
            )

        # 2. 用户显式指定了现有领域/子方向或已有资产包
        elif req.package or req.domain or req.sub_category:
            pkg_id, source_path = pm.ingest_item(
                item,
                preferred_package=req.package,
                preferred_domain=req.domain,
                preferred_sub_category=req.sub_category
            )

        # 3. 自动识别：若无法按照现有分类表结构化，弹出确认对话框
        else:
            has_sub_items = getattr(item, "sub_items", None) and len(item.sub_items) >= 2
            if not has_sub_items:
                clf_result = pm.classify_content(item)
                if not clf_result["is_matched"] and not req.force_confirm:
                    # 构建完整分类树供用户选择现有类别
                    taxonomy_list = []
                    for dk, dv in PRIMARY_DOMAINS.items():
                        subs = [
                            {"id": sk, "name": sv.get("name", sk), "icon": sv.get("icon", "📌")}
                            for sk, sv in dv.get("sub_categories", {}).items()
                        ]
                        taxonomy_list.append({
                            "domain_key": dk,
                            "domain_name": dv.get("name", dk),
                            "domain_icon": dv.get("icon", "📁"),
                            "sub_categories": subs
                        })

                    return {
                        "success": False,
                        "needs_confirmation": True,
                        "message": "未能精准匹配现有分类体系，请确认是否允许创建新类别或指定某一现有类别。",
                        "item_preview": {
                            "title": item.title,
                            "source_type": item.source_type,
                            "author": item.author,
                            "summary": item.summary,
                            "tags": item.tags,
                            "url": req.url
                        },
                        "suggested_category": clf_result["suggested"],
                        "existing_taxonomy": taxonomy_list
                    }

            pkg_id, source_path = pm.ingest_item(item)
        
        # Git 自动提交
        commit_hash = git_mgr.commit(f"feat(kb): ingest [{item.source_type}] {item.title[:40]} into package '{pkg_id}'")

        pkg_meta = pm.get_package(pkg_id) or {}
        packages_affected = item.metadata.get("packages_affected", [pkg_id])
        sub_items_count = len(getattr(item, "sub_items", []))

        return {
            "success": True,
            "title": item.title,
            "source_type": item.source_type,
            "package_id": pkg_id,
            "package_name": pkg_meta.get("name"),
            "domain": pkg_meta.get("domain"),
            "domain_name": pkg_meta.get("domain_name"),
            "domain_icon": pkg_meta.get("domain_icon"),
            "sub_category": pkg_meta.get("sub_category"),
            "sub_category_name": pkg_meta.get("sub_category_name"),
            "sub_category_icon": pkg_meta.get("sub_category_icon"),
            "source_file": source_path.name if source_path else "",
            "keyframes_count": len(item.keyframes),
            "snippets_count": len(item.code_snippets),
            "decomposed": sub_items_count >= 2,
            "sub_items_count": sub_items_count,
            "packages_affected": packages_affected,
            "commit": commit_hash
        }
    except Exception as e:
        logger.error(f"Ingest failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/export/{package_id}")
def export_api(package_id: str, target: str = "cursor"):
    try:
        if target == "cursor":
            content = exporter.export_for_cursor(package_id, format_type="mdc")
        elif target == "codex":
            content = exporter.export_for_codex(package_id)
        elif target == "hermes":
            content = exporter.export_for_hermes(package_id)
        elif target == "antigravity":
            content = exporter.export_for_antigravity(package_id)
        elif target == "qoder":
            content = exporter.export_for_qoder(package_id)
        else:
            raise HTTPException(status_code=400, detail="Invalid target agent")
        return {"content": content, "target": target}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/copy")
def copy_api(req: CopyRequest):
    success = exporter.copy_to_clipboard(req.text)
    return {"success": success}

@app.get("/api/clipboard")
def get_clipboard_api():
    text = exporter.read_from_clipboard()
    return {"text": text}

_BILI_STREAM_CACHE: Dict[str, Tuple[float, str]] = {}


def _resolve_bilibili_stream_url(bvid: str, page: int = 1, force_refresh: bool = False) -> str:
    """无盘提取 B站 高清 HTML5 MP4 流地址（绕过外链 iframe 412/禁止外链限制，零本地视频存储）"""
    import httpx
    from config import DEFAULT_USER_AGENT

    cache_key = f"{bvid}_{page}"
    now = time.monotonic()
    if not force_refresh and cache_key in _BILI_STREAM_CACHE:
        cached_ts, cached_url = _BILI_STREAM_CACHE[cache_key]
        if now - cached_ts < 1800 and cached_url:
            return cached_url

    mobile_ua = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
    )
    with httpx.Client(trust_env=False, follow_redirects=True, timeout=10.0) as client:
        page_resp = client.get(
            f"https://m.bilibili.com/video/{bvid}",
            headers={"User-Agent": mobile_ua},
        )
        html_text = page_resp.text
        if page > 1:
            cid_match = (
                re.search(rf'"page"\s*:\s*{page}\b[^}}]*"cid"\s*:\s*(\d+)', html_text)
                or re.search(rf'"cid"\s*:\s*(\d+)[^}}]*"page"\s*:\s*{page}\b', html_text)
                or re.search(r'"cid"\s*:\s*(\d+)', html_text)
            )
        else:
            cid_match = re.search(r'"cid"\s*:\s*(\d+)', html_text)

        if not cid_match:
            raise HTTPException(status_code=404, detail="无法获取该 B站 视频的 cid")
        cid = cid_match.group(1)

        play_resp = client.get(
            f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn=64&fnval=1&platform=html5&high_quality=1",
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Referer": f"https://www.bilibili.com/video/{bvid}",
            },
        )
        play_data = play_resp.json()
        durl = (play_data.get("data") or {}).get("durl") or []
        if play_data.get("code") != 0 or not durl:
            raise HTTPException(status_code=502, detail=f"B站播放流解析失败: {play_data.get('message', 'unknown')}")

        stream_url = durl[0]["url"]
        _BILI_STREAM_CACHE[cache_key] = (now, stream_url)
        return stream_url


@app.get("/api/bilibili/stream")
async def bilibili_stream_proxy(request: Request, bvid: str, p: int = 1):
    """支持 HTTP Range 拖拽与章节定位的 B站 流式代理接口（纯内存转发，不写磁盘）"""
    import httpx
    from config import DEFAULT_USER_AGENT

    clean_bvid = (bvid or "").strip()
    if not re.match(r"^BV[a-zA-Z0-9]+$", clean_bvid):
        raise HTTPException(status_code=400, detail="无效的 B站 BV 号")

    stream_url = _resolve_bilibili_stream_url(clean_bvid, p)
    upstream_headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": f"https://www.bilibili.com/video/{clean_bvid}",
    }
    range_header = request.headers.get("range")
    if range_header:
        upstream_headers["Range"] = range_header

    client = httpx.AsyncClient(trust_env=False, follow_redirects=True, timeout=30.0)
    upstream = None
    try:
        req = client.build_request("GET", stream_url, headers=upstream_headers)
        upstream = await client.send(req, stream=True)
        if upstream.status_code in (403, 410):
            await upstream.aclose()
            stream_url = _resolve_bilibili_stream_url(clean_bvid, p, force_refresh=True)
            req = client.build_request("GET", stream_url, headers=upstream_headers)
            upstream = await client.send(req, stream=True)
    except Exception:
        if upstream is not None:
            await upstream.aclose()
        await client.aclose()
        raise

    resp_headers = {
        "Content-Type": upstream.headers.get("content-type", "video/mp4"),
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-cache",
    }
    for h_key in ("content-length", "content-range"):
        if h_key in upstream.headers:
            resp_headers[h_key.title()] = upstream.headers[h_key]

    async def _stream_iter():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _stream_iter(),
        status_code=upstream.status_code,
        headers=resp_headers,
    )


@app.get("/api/resolve_video_url")
def resolve_video_url(url: str):
    """解析 b23.tv 等短链跳转后的真实视频链接（如 BV 号地址）"""
    target = (url or "").strip()
    if not target.startswith(("http://", "https://")):
        return {"resolved_url": target}
    try:
        import httpx
        from config import DEFAULT_USER_AGENT
        with httpx.Client(
            headers={"User-Agent": DEFAULT_USER_AGENT},
            follow_redirects=True,
            timeout=8.0,
            trust_env=False,
        ) as client:
            resp = client.get(target)
            return {"resolved_url": str(resp.url)}
    except Exception:
        return {"resolved_url": target}

@app.get("/api/source_content/{package_id}")
def get_source_content(package_id: str, file: str):
    pkg = pm.get_package(package_id)
    if not pkg:
        raise HTTPException(status_code=404, detail="Package not found")
    
    pkg_dir = Path(pkg["path"])
    clean_file = file.lstrip("/")
    target_file = pkg_dir / clean_file
    
    try:
        target_file.resolve().relative_to(pkg_dir.resolve())
    except Exception:
        raise HTTPException(status_code=403, detail="Forbidden file access")
        
    if not target_file.exists():
        raise HTTPException(status_code=404, detail="Source file not found")
        
    content = target_file.read_text(encoding="utf-8")
    return {
        "filename": target_file.name,
        "path": str(target_file),
        "content": content
    }

@app.get("/", response_class=HTMLResponse)
def index_page():
    return HTML_DASHBOARD

HTML_DASHBOARD = r"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="referrer" content="no-referrer">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>知识资产中心</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
  <style>
    body { background-color: #0b0f17; color: #c9d1d9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
    .glass-card { background: rgba(18, 23, 33, 0.88); backdrop-filter: blur(12px); border: 1px solid #232b38; }
    .glass-pane { background: rgba(14, 18, 26, 0.95); border: 1px solid #232b38; }
    .btn-gradient { background: linear-gradient(135deg, #10b981 0%, #059669 100%); }
    .btn-agent { background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%); }
    .active-nav-item { background: rgba(99, 102, 241, 0.18) !important; border-color: #6366f1 !important; color: #ffffff !important; }
    .active-pkg-card { border-color: #6366f1 !important; background: rgba(99, 102, 241, 0.1) !important; box-shadow: 0 0 15px rgba(99, 102, 241, 0.2); }
    .prose-clean h1 { font-size: 1.4rem; font-weight: 700; color: #ffffff; margin-top: 1.25rem; margin-bottom: 0.6rem; }
    .prose-clean h2 { font-size: 1.2rem; font-weight: 600; color: #e6edf3; margin-top: 1.25rem; margin-bottom: 0.5rem; border-bottom: 1px solid #2d3748; padding-bottom: 0.25rem; }
    .prose-clean h3 { font-size: 1.05rem; font-weight: 600; color: #93c5fd; margin-top: 1rem; margin-bottom: 0.4rem; }
    .prose-clean p { margin-bottom: 0.75rem; line-height: 1.65; color: #cbd5e1; }
    .prose-clean pre { background: #0d1117; padding: 0.85rem; border-radius: 0.5rem; border: 1px solid #30363d; overflow-x: auto; margin-bottom: 0.85rem; }
    .prose-clean code { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 0.85rem; color: #fbcfe8; }
    .prose-clean img { max-width: 100%; height: auto; border-radius: 0.5rem; margin: 0.85rem 0; border: 1px solid #30363d; }
    .prose-clean table { width: 100%; border-collapse: collapse; margin-bottom: 1rem; font-size: 0.82rem; }
    .prose-clean th, .prose-clean td { border: 1px solid #30363d; padding: 0.45rem 0.65rem; text-align: left; }
    .prose-clean th { background: #161b22; color: #ffffff; font-weight: 600; }
    .prose-clean tr:nth-child(even) { background: #0d1117; }
    .prose-clean blockquote { border-left: 3px solid #6366f1; padding-left: 0.75rem; color: #94a3b8; margin: 0.75rem 0; font-style: italic; }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: #0b0f17; }
    ::-webkit-scrollbar-thumb { background: #232b38; border-radius: 3px; }
    ::-webkit-scrollbar-thumb:hover { background: #374151; }
  </style>
</head>
<body class="min-h-screen flex flex-col">
  <!-- Toast Notification Container -->
  <div id="toast" class="fixed top-5 right-5 z-[100] transform transition-all duration-300 translate-y-[-100px] opacity-0 pointer-events-none">
    <div id="toastContent" class="glass-card px-4 py-3 rounded-xl shadow-2xl flex items-center gap-3 text-sm font-medium border border-indigo-500/50">
      <i id="toastIcon" class="fa-solid fa-circle-check text-emerald-400"></i>
      <span id="toastMsg" class="text-white">通知内容</span>
    </div>
  </div>

  <!-- Top Sticky Header -->
  <header class="sticky top-0 z-40 bg-[#0b0f17]/90 backdrop-blur-md border-b border-gray-800/80 px-5 py-3">
    <div class="max-w-[1720px] mx-auto flex items-center justify-between gap-4">
      <!-- Logo & Title -->
      <div class="flex items-center space-x-3 shrink-0">
        <div class="w-9 h-9 rounded-xl bg-gradient-to-tr from-indigo-600 to-purple-600 flex items-center justify-center text-white font-black text-xl shadow-md shadow-indigo-500/30 tracking-tight">
          K
        </div>
        <div>
          <div class="flex items-center gap-2">
            <h1 class="text-base font-bold text-white tracking-tight">知识资产中心</h1>
            <span class="text-[10px] bg-indigo-950/80 text-indigo-300 border border-indigo-800/60 px-1.5 py-0.2 rounded font-mono">v2.0</span>
          </div>
          <p class="text-[11px] text-gray-400">微信/视频号/B站/网页/图片多模态沉淀 · 纯本地 Git 离线脱机存储</p>
        </div>
      </div>

      <!-- Center: Global Real-time Search -->
      <div class="flex-1 max-w-2xl relative">
        <div class="relative flex items-center">
          <i class="fa-solid fa-magnifying-glass absolute left-3.5 text-gray-400 text-xs"></i>
          <input id="globalSearchInput" type="text" oninput="handleSearch(this.value)" placeholder="全库实时检索：资产包、技术实体、硬件配置、代码或作者... (支持全文字段匹配)" 
            class="w-full bg-gray-900/90 border border-gray-700/80 rounded-xl pl-9 pr-8 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-indigo-500 transition shadow-inner">
          <button id="btnClearSearch" onclick="clearSearch()" class="absolute right-3 text-gray-400 hover:text-white hidden text-xs">
            <i class="fa-solid fa-circle-xmark"></i>
          </button>
        </div>
      </div>

      <!-- Right Actions & Status Badges -->
      <div class="flex items-center space-x-3 shrink-0 text-xs">
        <!-- WeChat ClawBot Direct Integration Pill -->
        <button onclick="openClawbotModal()" id="clawbotNavBtn" class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900/90 text-gray-300 hover:bg-gray-800 transition shadow" title="扫码直连微信 ClawBot（无需 WorkBuddy、无需公网穿透）">
          <span id="clawbotNavDot" class="w-2 h-2 rounded-full bg-gray-500"></span>
          <i class="fa-brands fa-weixin text-emerald-400"></i>
          <span id="clawbotNavLabel">微信 Bot</span>
        </button>

        <!-- Multi-Provider LLM API Config Pill -->
        <button onclick="openLlmConfigModal()" id="llmConfigNavBtn" class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900/90 text-gray-300 hover:bg-gray-800 transition shadow" title="配置大模型 API（预设10种服务商）">
          <span id="llmConfigStatusDot" class="w-2 h-2 rounded-full bg-gray-500"></span>
          <i class="fa-solid fa-gear text-indigo-400"></i>
          <span id="llmConfigNavLabel">大模型 API</span>
        </button>

        <!-- WeChat Favorites Auto-Sync Status Pill -->
        <button onclick="openWechatSyncModal()" id="wechatSyncNavBtn" class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-emerald-800/80 bg-emerald-950/60 text-emerald-300 hover:bg-emerald-900/70 transition shadow" title="点击打开微信收藏夹自动连接中枢">
          <span id="wechatSyncStatusDot" class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
          <span id="wechatSyncStatusText">微信收藏同步中</span>
        </button>

        <div class="hidden sm:flex items-center gap-2 bg-gray-900 border border-gray-800 px-3 py-1.5 rounded-xl text-gray-300 font-mono">
          <i class="fa-solid fa-cubes text-indigo-400"></i>
          <span id="statPkgCount">0</span> 资产包
          <span class="text-gray-600">|</span>
          <i class="fa-solid fa-file-shield text-emerald-400"></i>
          <span id="statSrcCount">0</span> 脱机文档
        </div>
        <button onclick="toggleIngestPanel()" class="btn-gradient hover:opacity-95 text-white px-3.5 py-1.5 rounded-xl font-medium transition flex items-center gap-1.5 shadow">
          <i class="fa-solid fa-plus-circle"></i> 录入新知识
        </button>
      </div>
    </div>
  </header>

  <!-- Collapsible Ingestion Panel -->
  <div id="ingestPanel" class="bg-gray-950/95 border-b border-gray-800/80 px-6 py-5 hidden transition-all">
    <div class="max-w-[1720px] mx-auto">
      <div class="flex justify-between items-center mb-3">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-bolt text-emerald-400"></i> 一键极速采集并结构化入库
        </h3>
        <span class="text-xs text-gray-400">支持：微信公众号文章、视频号分享卡片、B站视频(免下原片截取关键帧)、技术网页、本地图片</span>
      </div>
      <div class="grid grid-cols-1 md:grid-cols-12 gap-3 items-center">
        <!-- 一级领域选择 -->
        <div class="md:col-span-2">
          <select id="selectDomain" onchange="handleDomainChange()" class="w-full bg-gray-900 border border-gray-700 rounded-xl px-3 py-2 text-white text-xs focus:outline-none focus:border-indigo-500">
            <option value="">⚡ 智能识别一级领域</option>
            <option value="ai_tech">🤖 AI科技与大模型</option>
            <option value="business">💼 商业与商业模式</option>
            <option value="architecture">🏛️ 建筑设计与空间计算</option>
            <option value="3d_visual">🎨 三维与数字艺术</option>
            <option value="engineering">⚙️ 全栈工程与研发</option>
            <option value="inbox">📥 待整理临时收件箱</option>
          </select>
        </div>
        <!-- 二级子方向选择 -->
        <div class="md:col-span-2">
          <select id="selectSubCategory" class="w-full bg-gray-900 border border-gray-700 rounded-xl px-3 py-2 text-white text-xs focus:outline-none focus:border-indigo-500">
            <option value="">📌 智能识别二级子方向</option>
          </select>
        </div>
        <!-- URL 输入 -->
        <div class="md:col-span-6 flex gap-2">
          <input id="inputUrl" type="text" placeholder="粘贴微信公众号文章链接、视频号分享文本、B站视频地址、网页 URL 或图片路径..." 
            class="flex-1 bg-gray-900 border border-gray-700 rounded-xl px-3.5 py-2 text-white placeholder-gray-500 focus:outline-none focus:border-indigo-500 text-xs">
          <button onclick="readFromClip()" class="px-3 py-2 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-xl text-xs font-medium border border-gray-700 transition flex items-center gap-1.5 shrink-0">
            <i class="fa-regular fa-clipboard"></i> 剪贴板
          </button>
        </div>
        <!-- 提交采集按钮 -->
        <div class="md:col-span-2 flex flex-col gap-1.5">
          <button id="btnIngest" onclick="handleIngest()" class="w-full btn-gradient hover:opacity-95 text-white py-2 rounded-xl text-xs font-semibold transition flex items-center justify-center gap-1.5 shadow">
            <i class="fa-solid fa-download"></i> 抓取并增量归包
          </button>
          <label class="flex items-center justify-end gap-1.5 text-[10px] text-gray-400 cursor-pointer select-none pr-1" title="默认命中已收录链接会直接跳过；勾选后会忽略重复并重新抓取与大模型结构化">
            <input type="checkbox" id="chkForceReingest" class="accent-indigo-500 w-3 h-3 cursor-pointer">
            <span>强制重新结构化</span>
          </label>
        </div>
      </div>
      <div id="ingestStatus" class="mt-2 text-xs hidden"></div>
    </div>
  </div>

  <!-- Main 3-Column Body -->
  <main class="flex-1 max-w-[1720px] w-full mx-auto px-5 py-4 overflow-hidden flex flex-col">
    <!-- Search Results View (Shown when searching) -->
    <div id="searchResultsView" class="hidden flex-1 overflow-y-auto space-y-4">
      <div class="flex justify-between items-center border-b border-gray-800 pb-3">
        <h3 class="text-base font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-magnifying-glass text-indigo-400"></i> 全库综合检索结果: <span id="searchQueryLabel" class="text-indigo-400 font-mono"></span>
        </h3>
        <button onclick="clearSearch()" class="text-xs text-gray-400 hover:text-white px-3 py-1 bg-gray-800 rounded-lg">
          <i class="fa-solid fa-arrow-left mr-1"></i> 返回层级导航
        </button>
      </div>
      <div id="searchResultsContent" class="space-y-6">
        <!-- Rendered by JS -->
      </div>
    </div>

    <!-- Normal 3-Pane Hierarchy View -->
    <div id="normalHierarchyView" class="flex-1 grid grid-cols-12 gap-5 h-[calc(100vh-100px)]">
      <!-- Column 1: Knowledge Taxonomy Tree (一级领域与二级专题导航) -->
      <aside id="colTaxonomy" class="col-span-12 md:col-span-3 lg:col-span-2 flex flex-col glass-pane rounded-2xl p-3 overflow-hidden">
        <div class="flex justify-between items-center px-2 py-2 border-b border-gray-800/80 mb-2">
          <span class="text-xs font-bold uppercase tracking-wider text-gray-400 flex items-center gap-1.5">
            <i class="fa-solid fa-sitemap text-indigo-400"></i> 知识层级分类
          </span>
          <button onclick="loadTaxonomy()" class="text-[11px] text-gray-400 hover:text-white" title="刷新分类"><i class="fa-solid fa-rotate-right"></i></button>
        </div>
        
        <div class="flex-1 overflow-y-auto space-y-1.5 pr-1" id="taxonomyTree">
          <!-- Rendered dynamically -->
          <div class="text-center py-10 text-xs text-gray-500">加载层级树...</div>
        </div>
      </aside>

      <!-- Column 2: Packages List (资产包精选卡片) -->
      <section id="colPackages" class="col-span-12 md:col-span-4 lg:col-span-3 flex flex-col glass-pane rounded-2xl p-3 overflow-hidden">
        <div class="flex justify-between items-center px-2 py-2 border-b border-gray-800/80 mb-2">
          <div>
            <h3 id="currentFilterTitle" class="text-xs font-bold text-white flex items-center gap-1.5">
              <i class="fa-solid fa-cubes text-indigo-400"></i> 全部知识资产包
            </h3>
            <span id="pkgListSubTitle" class="text-[10px] text-gray-400">包含 0 个资产包</span>
          </div>
          <div class="flex items-center gap-1.5">
            <button onclick="openCreatePackageModal()" class="text-[10px] px-2 py-1 rounded bg-indigo-600/80 hover:bg-indigo-500 text-white font-medium flex items-center gap-1 transition" title="在此板块下新建独立资产包/子项目">
              <i class="fa-solid fa-plus text-[9px]"></i> 新建项目
            </button>
            <button onclick="loadPackages()" class="text-[11px] text-gray-400 hover:text-white p-1 rounded hover:bg-gray-800 transition" title="刷新列表"><i class="fa-solid fa-arrows-rotate"></i></button>
          </div>
        </div>

        <div class="flex-1 overflow-y-auto space-y-2 pr-1" id="packagesList">
          <div class="text-center py-12 text-xs text-gray-500">加载中...</div>
        </div>
      </section>

      <!-- Column 3: Package Inspector & Agent Dispatch Hub (资产包深度检视与 Agent 派发) -->
      <section id="colInspector" class="col-span-12 md:col-span-5 lg:col-span-7 flex flex-col glass-pane rounded-2xl p-5 overflow-hidden">
        <div id="inspectorContent" class="flex-1 overflow-y-auto pr-2">
          <div class="text-center py-32 text-gray-500">
            <div class="w-16 h-16 mx-auto mb-4 rounded-2xl bg-gray-900 border border-gray-800 flex items-center justify-center text-gray-600">
              <i class="fa-solid fa-cubes-stacked text-3xl"></i>
            </div>
            <h4 class="text-sm font-semibold text-gray-400">请选择左侧的知识资产包</h4>
            <p class="text-xs text-gray-500 mt-1">检视硬件/环境/优劣势对比矩阵、100%本地脱机源文，并一键派发给 Cursor、Codex 或 Hermes</p>
          </div>
        </div>
      </section>
    </div>
  </main>

  <!-- Local Offline Reader Modal (100% 本地脱机阅读器) -->
  <div id="readerModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-6xl max-h-[94vh] rounded-2xl flex flex-col shadow-2xl">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80 rounded-t-2xl">
        <div>
          <div class="flex items-center gap-2">
            <span class="text-xs px-2.5 py-0.5 rounded-full bg-emerald-950 text-emerald-400 border border-emerald-800 font-medium">
              <i class="fa-solid fa-hard-drive mr-1"></i> 100% 本地脱机永久归档 (免依赖原链接)
            </span>
            <span id="modalPath" class="text-[11px] text-gray-500 font-mono"></span>
          </div>
          <h3 id="modalTitle" class="text-base font-bold text-white mt-1"></h3>
        </div>
        <button onclick="closeReaderModal()" class="text-gray-400 hover:text-white p-2 rounded-lg bg-gray-800 hover:bg-gray-700 transition">
          <i class="fa-solid fa-xmark text-lg"></i>
        </button>
      </div>
      <div id="modalBody" class="p-6 md:p-8 overflow-y-auto flex-1 text-sm md:text-[15px] text-gray-200 leading-7 font-sans space-y-4">
      </div>
    </div>
  </div>

  <!-- Video Player Modal (控制台内嵌免流播放器) -->
  <div id="videoModal" class="fixed inset-0 bg-black/90 backdrop-blur-md z-[60] hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-4xl max-h-[92vh] rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <div class="flex items-center gap-2.5">
          <span class="w-2.5 h-2.5 rounded-full bg-rose-500 animate-pulse"></span>
          <h3 id="videoModalTitle" class="text-sm font-bold text-white truncate max-w-xl"></h3>
        </div>
        <button onclick="closeVideoModal()" class="text-gray-400 hover:text-white p-2 rounded-lg bg-gray-800 hover:bg-gray-700 transition">
          <i class="fa-solid fa-xmark text-lg"></i>
        </button>
      </div>
      <div id="videoPlayerContainer" class="p-6 overflow-y-auto flex-1 flex flex-col items-center justify-center">
      </div>
    </div>
  </div>

  <!-- Keyframe Full-Resolution Lightbox Modal -->
  <div id="lightboxModal" class="fixed inset-0 bg-black/95 backdrop-blur-md z-50 hidden flex items-center justify-center p-4" onclick="closeLightboxModal()">
    <div class="max-w-5xl max-h-[90vh] flex flex-col items-center justify-center relative" onclick="event.stopPropagation()">
      <button onclick="closeLightboxModal()" class="absolute -top-10 right-0 text-gray-400 hover:text-white p-2 rounded-lg bg-gray-800 transition">
        <i class="fa-solid fa-xmark text-lg"></i>
      </button>
      <img id="lightboxImg" src="" class="max-w-full max-h-[85vh] rounded-xl border border-gray-800 shadow-2xl object-contain">
      <div id="lightboxCaption" class="mt-2 text-xs font-mono text-gray-400 text-center"></div>
    </div>
  </div>

  <!-- Interactive Classification Decision Modal (分类未命中交互决策弹窗) -->
  <div id="classificationModal" class="fixed inset-0 bg-black/90 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-yellow-500/40 w-full max-w-2xl max-h-[92vh] rounded-2xl flex flex-col shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-200">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/90">
        <div class="flex items-center gap-3">
          <div class="w-8 h-8 rounded-lg bg-yellow-500/20 text-yellow-400 flex items-center justify-center text-sm font-bold border border-yellow-500/30">
            <i class="fa-solid fa-triangle-exclamation"></i>
          </div>
          <div>
            <h3 class="text-sm font-bold text-white">未能精准匹配现有知识分类表</h3>
            <p class="text-[11px] text-gray-400">系统对该内容的分析未命中现有领域，请决策分类归属：</p>
          </div>
        </div>
        <button onclick="closeClassificationModal()" class="text-gray-400 hover:text-white p-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 transition">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>

      <div class="p-6 overflow-y-auto flex-1 space-y-5 text-xs text-gray-200">
        <!-- Ingested Content Preview Card -->
        <div class="bg-gray-950/80 border border-gray-800 rounded-xl p-3.5 space-y-2">
          <div class="flex items-center justify-between text-[11px] text-gray-400">
            <span class="flex items-center gap-1.5 text-indigo-400 font-medium">
              <i class="fa-solid fa-file-lines"></i> 待入库实体
            </span>
            <span id="clfSourceType" class="font-mono bg-gray-900 px-2 py-0.5 rounded border border-gray-800"></span>
          </div>
          <h4 id="clfTitle" class="text-sm font-bold text-white leading-snug"></h4>
          <p id="clfSummary" class="text-xs text-gray-400 line-clamp-2"></p>
        </div>

        <!-- Choice 1: Allow Creating New Category -->
        <div class="border border-emerald-500/40 bg-emerald-950/10 rounded-xl p-4 space-y-3">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <span class="w-2.5 h-2.5 rounded-full bg-emerald-400"></span>
              <span class="text-xs font-bold text-white">选项一：我允许创建新的分类类别 (推荐)</span>
            </div>
            <span class="text-[10px] bg-emerald-950 text-emerald-400 border border-emerald-800 px-2 py-0.5 rounded font-mono">智能推荐</span>
          </div>
          <p class="text-[11px] text-gray-400">系统将根据您确认的名称，永久扩展分类体系并自动生成专属资产包：</p>
          
          <div class="grid grid-cols-2 gap-3 pt-1">
            <div>
              <label class="block text-[11px] text-gray-400 mb-1">一级所属领域名称</label>
              <input id="clfNewDomainName" type="text" class="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-emerald-500">
            </div>
            <div>
              <label class="block text-[11px] text-gray-400 mb-1">二级子方向专题名称</label>
              <input id="clfNewSubName" type="text" class="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-emerald-500">
            </div>
          </div>

          <button id="btnAllowCreateNew" onclick="confirmCreateNewCategory()" class="w-full mt-2 bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white font-medium py-2 rounded-lg text-xs shadow-md shadow-emerald-900/30 flex items-center justify-center gap-2 transition">
            <i class="fa-solid fa-folder-plus"></i> 允许并以新类别创建资产包入库
          </button>
        </div>

        <!-- Choice 2: Disallow, Let User Select Existing Category -->
        <div class="border border-indigo-500/30 bg-indigo-950/10 rounded-xl p-4 space-y-3">
          <div class="flex items-center gap-2">
            <span class="w-2.5 h-2.5 rounded-full bg-indigo-400"></span>
            <span class="text-xs font-bold text-white">选项二：我不允许，由我指定归入某一现有类别</span>
          </div>
          <p class="text-[11px] text-gray-400">从当前的知识库领域分类表中选择最符合的分类：</p>

          <div class="pt-1">
            <select id="clfSelectExisting" class="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
            </select>
          </div>

          <button id="btnSelectExisting" onclick="confirmSelectExistingCategory()" class="w-full mt-2 bg-gray-800 hover:bg-gray-700 text-white font-medium py-2 rounded-lg text-xs border border-gray-700 flex items-center justify-center gap-2 transition">
            <i class="fa-solid fa-check"></i> 归入所选现有类别
          </button>
        </div>
      </div>

      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end">
        <button onclick="closeClassificationModal()" class="text-xs text-gray-400 hover:text-white px-3 py-1.5 rounded-lg hover:bg-gray-800 transition">
          放弃本次录入
        </button>
      </div>
    </div>
  </div>

  <!-- Rename Package Modal (重命名知识资产包) -->
  <div id="renamePackageModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-pen-to-square text-indigo-400"></i> 重命名知识资产包
        </h3>
        <button onclick="closeRenamePackageModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="renamePkgId" value="">
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">资产包名称:</label>
          <input type="text" id="renamePkgNameInput" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3.5 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">定位阐述与简介:</label>
          <textarea id="renamePkgDescInput" rows="3" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3.5 py-2 text-xs text-white focus:outline-none focus:border-indigo-500 leading-relaxed"></textarea>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeRenamePackageModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button id="btnSubmitRenamePkg" onclick="submitRenamePackage()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">保存修改</button>
      </div>
    </div>
  </div>

  <!-- Move Package Modal (调整资产包从属板块) -->
  <div id="movePackageModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-arrows-up-down-left-right text-indigo-400"></i> 调整资产包从属板块
        </h3>
        <button onclick="closeMovePackageModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="movePkgId" value="">
        <div class="text-xs text-gray-400">
          正在为资产包 <span id="movePkgNameLabel" class="text-white font-bold font-mono"></span> 变更所属领域与子方向：
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">目标一级领域:</label>
          <select id="movePkgDomainSelect" onchange="handleMoveDomainChange()" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">目标二级子方向:</label>
          <select id="movePkgSubSelect" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeMovePackageModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button id="btnSubmitMovePkg" onclick="submitMovePackage()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">确认迁移归属</button>
      </div>
    </div>
  </div>

  <!-- Rename Source Modal (重命名单篇文献资料标题) -->
  <div id="renameSourceModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-pen-to-square text-emerald-400"></i> 重命名文献资料标题
        </h3>
        <button onclick="closeRenameSourceModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="renameSourcePkgId" value="">
        <input type="hidden" id="renameSourceFile" value="">
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">资料标题:</label>
          <input type="text" id="renameSourceTitleInput" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3.5 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeRenameSourceModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitRenameSource()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">保存更改</button>
      </div>
    </div>
  </div>

  <!-- Move Source to Another Package Modal (迁移资料到其他资产包) -->
  <div id="moveSourceModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-arrow-right-to-bracket text-indigo-400"></i> 迁移文献至其他资产包
        </h3>
        <button onclick="closeMoveSourceModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="moveSourceFromPkgId" value="">
        <input type="hidden" id="moveSourceFile" value="">
        <div class="text-xs text-gray-400">
          将资料 <span id="moveSourceTitleLabel" class="text-white font-bold font-mono"></span> 移入以下目标资产包：
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">选择目标知识资产包:</label>
          <select id="moveSourceTargetPkgSelect" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeMoveSourceModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitMoveSource()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">确认迁移</button>
      </div>
    </div>
  </div>

  <!-- Rename Category Modal (重命名知识板块分类) -->
  <div id="renameCategoryModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-tags text-indigo-400"></i> 重命名板块分类
        </h3>
        <button onclick="closeRenameCategoryModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="renameCatDomainKey" value="">
        <input type="hidden" id="renameCatSubKey" value="">
        <div class="grid grid-cols-4 gap-3">
          <div class="col-span-1">
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">图标:</label>
            <input type="text" id="renameCatIconInput" maxlength="4" class="w-full text-center bg-gray-950 border border-gray-700 rounded-xl px-2 py-2 text-sm text-white focus:outline-none focus:border-indigo-500">
          </div>
          <div class="col-span-3">
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">板块名称:</label>
            <input type="text" id="renameCatNameInput" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
          </div>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeRenameCategoryModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitRenameCategory()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">保存修改</button>
      </div>
    </div>
  </div>

  <!-- Create Package Modal (新建独立子项目/知识资产包) -->
  <div id="createPackageModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-lg rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <h3 class="text-sm font-bold text-white flex items-center gap-2">
          <i class="fa-solid fa-plus-circle text-indigo-400"></i> 新建独立子项目 / 资产包
        </h3>
        <button onclick="closeCreatePackageModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">子项目/资产包名称 <span class="text-rose-400">*</span>:</label>
          <input type="text" id="createPkgNameInput" placeholder="例如：WorkBuddy AI视频制作工坊" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">一句话定位阐述与简介:</label>
          <textarea id="createPkgDescInput" rows="2" placeholder="简述该子项目的核心定位、解决的技术痛点或工程能力..." class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></textarea>
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">所属一级领域:</label>
            <select id="createPkgDomainSelect" onchange="handleCreatePkgDomainChange()" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
          </div>
          <div>
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">所属二级子类别:</label>
            <select id="createPkgSubSelect" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
          </div>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeCreatePackageModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitCreatePackage()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">立即创建</button>
      </div>
    </div>
  </div>

  <!-- Split Source Modal (拆解文献为独立子项目/新资产包) -->
  <div id="splitSourceModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-lg rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <div>
          <h3 class="text-sm font-bold text-white flex items-center gap-2">
            <i class="fa-solid fa-scissors text-emerald-400"></i> 拆解文献为独立子项目
          </h3>
          <p class="text-[11px] text-gray-400 mt-0.5">将三级文献从当前包剥离，单独升级为全新的知识资产标签</p>
        </div>
        <button onclick="closeSplitSourceModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="splitSourceFromPkgId" value="">
        <input type="hidden" id="splitSourceFile" value="">
        <div class="bg-black/40 p-3 rounded-xl border border-gray-800/80">
          <span class="text-[11px] text-gray-400 block mb-1">正在剥离的文献:</span>
          <span id="splitSourceCurrentTitleLabel" class="text-xs font-bold text-indigo-300"></span>
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">新子项目/资产包名称 <span class="text-rose-400">*</span>:</label>
          <input type="text" id="splitPkgNameInput" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-300 mb-1.5">定位阐述与简介:</label>
          <textarea id="splitPkgDescInput" rows="2" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></textarea>
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">归属一级领域:</label>
            <select id="splitDomainSelect" onchange="handleSplitDomainChange()" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
          </div>
          <div>
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">归属二级子类别:</label>
            <select id="splitSubSelect" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500"></select>
          </div>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closeSplitSourceModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitSplitSource()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">确认独立拆解</button>
      </div>
    </div>
  </div>

  <!-- Promote Package Modal (升级资产包为二级子板块) -->
  <div id="promotePackageModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-md rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <div>
          <h3 class="text-sm font-bold text-white flex items-center gap-2">
            <i class="fa-solid fa-star text-amber-400"></i> 提升为二级子板块
          </h3>
          <p class="text-[11px] text-gray-400 mt-0.5">将三级资产包直接提升为所属领域的全新二级分类</p>
        </div>
        <button onclick="closePromotePackageModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4">
        <input type="hidden" id="promotePkgId" value="">
        <input type="hidden" id="promotePkgDomainKey" value="">
        <div class="bg-black/40 p-3 rounded-xl border border-gray-800/80">
          <span class="text-[11px] text-gray-400 block mb-1">当前资产包:</span>
          <span id="promotePkgNameLabel" class="text-xs font-bold text-white"></span>
          <div class="text-[10px] text-indigo-400 mt-1 font-mono">所属领域: <span id="promotePkgDomainLabel"></span></div>
        </div>
        <div class="grid grid-cols-4 gap-3">
          <div class="col-span-1">
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">图标:</label>
            <input type="text" id="promoteSubIconInput" maxlength="4" value="📌" class="w-full text-center bg-gray-950 border border-gray-700 rounded-xl px-2 py-2 text-sm text-white focus:outline-none focus:border-indigo-500">
          </div>
          <div class="col-span-3">
            <label class="block text-xs font-semibold text-gray-300 mb-1.5">新二级板块名称 <span class="text-rose-400">*</span>:</label>
            <input type="text" id="promoteSubNameInput" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500">
          </div>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-end gap-2">
        <button onclick="closePromotePackageModal()" class="px-4 py-1.5 rounded-lg text-xs text-gray-400 hover:text-white hover:bg-gray-800 transition">取消</button>
        <button onclick="submitPromotePackage()" class="bg-amber-600 hover:bg-amber-500 px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">确认升级为二级板块</button>
      </div>
    </div>
  </div>

  <!-- WeChat Favorites Auto-Sync Modal (微信收藏夹自动连接与智能结构化中枢) -->
  <div id="wechatSyncModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-4xl max-h-[92vh] rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <!-- Modal Header -->
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/90">
        <div class="flex items-center gap-3">
          <div class="w-10 h-10 rounded-xl bg-emerald-950/80 border border-emerald-800/80 flex items-center justify-center text-emerald-400 text-xl shadow">
            <i class="fa-brands fa-weixin"></i>
          </div>
          <div>
            <div class="flex items-center gap-2">
              <h3 class="text-base font-bold text-white">微信收藏夹自动连接与智能结构化中枢</h3>
              <span id="modalWechatStatusBadge" class="text-[10px] px-2 py-0.5 rounded-full font-mono bg-emerald-950 text-emerald-400 border border-emerald-800">运行中</span>
            </div>
            <p class="text-xs text-gray-400 mt-0.5">手机/Mac 微信收藏即入库 · 正文多模态离线化 · 知识矩阵提炼 · 自动归包与 Git 版本沉淀</p>
          </div>
        </div>
        <button onclick="closeWechatSyncModal()" class="text-gray-400 hover:text-white p-2 rounded-lg bg-gray-800/60 hover:bg-gray-700 transition">
          <i class="fa-solid fa-xmark text-base"></i>
        </button>
      </div>

      <!-- Modal Body -->
      <div class="p-6 overflow-y-auto space-y-6 flex-1 text-xs text-gray-200">
        <!-- 1. 三大直连通道控制卡片 -->
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <!-- 通道 1: 0.3秒无阻塞连点队列 -->
          <div class="bg-gray-950/60 border border-gray-800 p-4 rounded-xl flex flex-col justify-between">
            <div>
              <div class="flex items-center justify-between mb-2">
                <span class="font-bold text-white flex items-center gap-1.5">
                  <i class="fa-solid fa-clipboard-check text-indigo-400"></i> 零等待剪贴板连点队列
                </span>
                <input type="checkbox" id="checkSyncClipboard" onchange="toggleWechatSetting('clipboard', this.checked)" class="accent-indigo-500 cursor-pointer w-4 h-4" checked>
              </div>
              <p class="text-[11px] text-gray-400 leading-relaxed">
                0.3秒无阻塞连点队列（支持公众号/B站/GitHub/知乎等，复制即响声入队，无需等待与粘贴）。
              </p>
            </div>
            <div class="mt-3 flex items-center justify-between text-[10px]">
              <span class="text-indigo-400 font-mono flex items-center gap-1">
                <i class="fa-solid fa-wave-square"></i> 0.3s 高频捕获
              </span>
              <label class="flex items-center gap-1 text-gray-300 cursor-pointer select-none">
                <input type="checkbox" id="checkSyncSound" onchange="toggleWechatSetting('sound', this.checked)" class="accent-indigo-500 cursor-pointer w-3.5 h-3.5" checked>
                <span>声音提示</span>
              </label>
            </div>
          </div>

          <!-- 通道 2: 微信投递箱 -->
          <div class="bg-gray-950/60 border border-gray-800 p-4 rounded-xl flex flex-col justify-between">
            <div>
              <div class="flex items-center justify-between mb-2">
                <span class="font-bold text-white flex items-center gap-1.5">
                  <i class="fa-solid fa-box-archive text-emerald-400"></i> 本地微信投递箱
                </span>
                <input type="checkbox" id="checkSyncInbox" onchange="toggleWechatSetting('inbox', this.checked)" class="accent-emerald-500 cursor-pointer w-4 h-4" checked>
              </div>
              <p class="text-[11px] text-gray-400 leading-relaxed">
                监控本地目录：直接把微信收藏的文章拖到投递箱或下载目录，自动识别 <code class="text-emerald-400">.webloc / .url / .txt</code> 并解析。
              </p>
            </div>
            <div class="mt-3 text-[10px] text-emerald-400 font-mono truncate" id="labelInboxPath" title="点击可在终端打开">
              📁 wechat_favorites_inbox
            </div>
          </div>

          <!-- 通道 3: 移动端 Webhook -->
          <div class="bg-gray-950/60 border border-gray-800 p-4 rounded-xl flex flex-col justify-between">
            <div>
              <div class="flex items-center justify-between mb-2">
                <span class="font-bold text-white flex items-center gap-1.5">
                  <i class="fa-solid fa-bolt text-yellow-400"></i> 移动快捷指令直连
                </span>
                <span class="text-[10px] text-emerald-400 font-mono font-bold">API 就绪</span>
              </div>
              <p class="text-[11px] text-gray-400 leading-relaxed">
                iOS 快捷指令 (Shortcuts)：微信文章点击右上角分享 -> 运行「存入知识库」，1 秒直连本地服务结构化。
              </p>
            </div>
            <button onclick="copyWebhookUrl()" class="mt-3 text-[10px] bg-gray-900 hover:bg-gray-800 border border-gray-700 text-gray-300 px-2 py-1 rounded flex items-center justify-between transition">
              <span class="truncate font-mono">/api/wechat/favorite</span>
              <span class="text-indigo-400 shrink-0 ml-1"><i class="fa-regular fa-copy"></i> 复制</span>
            </button>
          </div>
        </div>

        <!-- 2. 操作操作栏 -->
        <div class="bg-gray-950/40 border border-gray-800/80 p-3.5 rounded-xl flex flex-wrap justify-between items-center gap-3">
          <div class="flex items-center gap-3">
            <button id="btnToggleDaemon" onclick="toggleWechatDaemon()" class="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white shadow transition flex items-center gap-1.5">
              <i class="fa-solid fa-power-off"></i> <span>暂停自动同步</span>
            </button>
            <button onclick="triggerWechatScan()" class="px-3 py-1.5 rounded-lg text-xs bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 transition flex items-center gap-1.5">
              <i class="fa-solid fa-rotate text-indigo-400"></i> 立即扫描剪贴板与投递箱
            </button>
          </div>
          <div class="text-[11px] text-gray-400 font-mono">
            已自动同步: <span id="statTotalSynced" class="text-emerald-400 font-bold">0</span> 篇
          </div>
        </div>

        <!-- 实时异步队列进度横幅 -->
        <div id="wechatQueueBanner" class="hidden bg-indigo-950/50 border border-indigo-700/70 p-3 rounded-xl flex items-center justify-between gap-3">
          <div class="flex items-center gap-2.5 min-w-0">
            <i class="fa-solid fa-spinner animate-spin text-indigo-400 shrink-0"></i>
            <div class="min-w-0">
              <div class="text-xs font-semibold text-indigo-200">后台队列正在自动抓取与结构化入库...</div>
              <div id="wechatQueueCurrentText" class="text-[10px] text-indigo-300/80 font-mono truncate">准备中</div>
            </div>
          </div>
          <span id="wechatQueueRemainBadge" class="text-[10px] px-2 py-0.5 rounded-full bg-indigo-900/90 text-indigo-200 border border-indigo-700 font-mono shrink-0">剩余 0</span>
        </div>

        <!-- 3. 批量快速补录微信收藏 -->
        <div class="bg-gray-950/60 border border-gray-800/80 p-4 rounded-xl space-y-2">
          <div class="flex justify-between items-center">
            <span class="font-bold text-white flex items-center gap-1.5">
              <i class="fa-solid fa-list-check text-indigo-400"></i> 批量快速录入知识收藏链接
            </span>
            <span class="text-[10px] text-gray-400">支持公众号、B站、网页等多类型链接，提交后后台异步排队入库</span>
          </div>
          <textarea id="wechatBatchText" rows="2" placeholder="在此粘贴一条或多条链接（支持公众号 mp.weixin.qq.com、B站、GitHub、知乎等），提交后自动进入后台队列处理..." class="w-full bg-gray-900 border border-gray-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-indigo-500 font-mono placeholder-gray-500"></textarea>
          <div class="flex justify-end">
            <button id="btnSubmitBatch" onclick="submitWechatBatch()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition flex items-center gap-1.5">
              <i class="fa-solid fa-arrow-down-to-bracket"></i> 立即批量结构化入库
            </button>
          </div>
          <div id="wechatBatchFeedback" class="hidden text-xs px-3 py-2 rounded-lg border"></div>
        </div>

        <!-- 近期采集失败/异常横幅 -->
        <div id="wechatErrorBanner" class="hidden bg-rose-950/50 border border-rose-800/70 p-3 rounded-xl space-y-2">
          <div class="flex justify-between items-center">
            <span class="text-xs font-bold text-rose-300 flex items-center gap-1.5">
              <i class="fa-solid fa-triangle-exclamation"></i> 最近抓取异常链接 (<span id="wechatErrorCount">0</span>)
            </span>
            <button onclick="retryWechatErrors()" class="px-2.5 py-1 rounded bg-rose-800/80 hover:bg-rose-700 text-white text-[11px] font-medium transition flex items-center gap-1">
              <i class="fa-solid fa-rotate-right"></i> 重试全部失败链接
            </button>
          </div>
          <div id="wechatErrorList" class="space-y-1 max-h-32 overflow-y-auto text-[11px] font-mono"></div>
        </div>

        <!-- 4. 最近自动同步历史流水 -->
        <div class="space-y-2">
          <div class="flex justify-between items-center">
            <h4 class="font-bold text-white flex items-center gap-1.5">
              <i class="fa-solid fa-clock-rotate-left text-emerald-400"></i> 最近自动同步流水与归包记录
            </h4>
            <span class="text-[10px] text-gray-500 font-mono">自动 Git 版本化提交</span>
          </div>
          <div class="bg-gray-950/80 border border-gray-800 rounded-xl overflow-hidden">
            <div id="wechatHistoryContainer" class="divide-y divide-gray-800/80 max-h-60 overflow-y-auto">
              <div class="text-center py-8 text-gray-500 text-xs">暂无同步记录，开启后复制微信文章链接即可自动入库</div>
            </div>
          </div>
        </div>
      </div>

      <!-- Modal Footer -->
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-between items-center">
        <span class="text-[11px] text-gray-500">
          <i class="fa-solid fa-circle-info mr-1"></i> 微信收藏内容将自动完成正文配图本地离线存储，杜绝防盗链与内容失效。
        </span>
        <button onclick="closeWechatSyncModal()" class="px-4 py-1.5 rounded-lg text-xs bg-gray-800 hover:bg-gray-700 text-white transition">关闭</button>
      </div>
    </div>
  </div>

  <!-- Multi-Provider LLM API Config Modal (大模型 API 配置中心) -->
  <div id="llmConfigModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-gray-700 w-full max-w-lg rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/80">
        <div>
          <h3 class="text-sm font-bold text-white flex items-center gap-2">
            <i class="fa-solid fa-microchip text-indigo-400"></i> 大模型 API 配置中心
          </h3>
          <p class="text-[11px] text-gray-400 mt-0.5">已预设主流服务商地址与默认模型，切换后仅需填写您的 API Key 即可</p>
        </div>
        <button onclick="closeLlmConfigModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4 text-xs text-gray-200">
        <div>
          <div class="flex items-center justify-between mb-1.5">
            <label class="font-semibold text-gray-200">选择模型服务商:</label>
            <span id="llmModalKeyBadge" class="text-[10px] px-2 py-0.5 rounded-full bg-gray-800 text-gray-400 border border-gray-700 shrink-0">未配置 Key</span>
          </div>
          <select id="llmProviderSelect" onchange="handleLlmProviderChange()" class="w-full bg-gray-950 border border-gray-700 rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-indigo-500 font-medium"></select>
        </div>

        <div class="bg-indigo-950/40 border border-indigo-800/60 px-3.5 py-2 rounded-xl">
          <span class="text-indigo-200 font-mono text-[11px] block truncate" id="llmPrefillSummary">
            已预填接口: https://api.siliconflow.cn/v1 · 默认模型: Qwen/Qwen2.5-7B-Instruct
          </span>
        </div>

        <div>
          <label id="llmApiKeyLabel" class="block text-xs font-semibold text-gray-200 mb-1.5">
            API Key <span class="text-rose-400">*</span>:
          </label>
          <div class="flex gap-2">
            <input type="password" id="llmApiKeyInput" placeholder="粘贴您的 API Key（sk-...）"
              class="flex-1 bg-gray-950 border border-gray-700 rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-indigo-500 font-mono">
            <button type="button" onclick="toggleLlmKeyVisibility()" id="btnToggleLlmKey" class="px-3 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 rounded-xl border border-gray-700 transition" title="显示/隐藏 Key">
              <i class="fa-regular fa-eye"></i>
            </button>
          </div>
          <p id="llmMaskedHint" class="text-[10px] text-gray-500 mt-1 hidden"></p>
        </div>

        <label class="flex items-center gap-2 cursor-pointer select-none text-xs text-gray-300">
          <input type="checkbox" id="llmEnabledCheck" class="accent-indigo-500 w-4 h-4 cursor-pointer" checked>
          <span>启用大模型智能结构化提炼（未配置或异常时自动无缝降级为本地规则提取）</span>
        </label>

        <details id="llmAdvancedDetails" class="bg-gray-950/60 border border-gray-800 rounded-xl px-3.5 py-2.5">
          <summary class="cursor-pointer text-[11px] text-gray-400 hover:text-gray-200 font-medium select-none">
            高级设置（已按所选服务商预填，通常无需修改）
          </summary>
          <div class="mt-3 space-y-3">
            <div>
              <label class="block text-[11px] text-gray-400 mb-1">API Base URL:</label>
              <input type="text" id="llmBaseUrlInput" value="https://api.siliconflow.cn/v1"
                class="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-gray-200 font-mono focus:outline-none focus:border-indigo-500">
            </div>
            <div>
              <label class="block text-[11px] text-gray-400 mb-1">模型名称:</label>
              <select id="llmModelSelect" onchange="handleLlmModelSelectChange()" class="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-gray-200 font-mono focus:outline-none focus:border-indigo-500"></select>
              <input type="text" id="llmCustomModelInput" placeholder="输入自定义模型名称 (如 gpt-4o)"
                class="hidden mt-2 w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-gray-200 font-mono focus:outline-none focus:border-indigo-500">
            </div>
          </div>
        </details>

        <div id="llmTestFeedback" class="hidden text-xs px-3 py-2 rounded-lg border"></div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-between items-center gap-2">
        <span class="text-[10px] text-gray-500">密钥仅存于本地 local_llm_config.json，已屏蔽 Git 同步</span>
        <div class="flex items-center gap-2 shrink-0">
          <button id="btnTestLlm" onclick="testLlmConfig()" class="px-3.5 py-1.5 rounded-lg text-xs bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 transition">测试连通性</button>
          <button id="btnSaveLlm" onclick="saveLlmConfig()" class="btn-gradient px-4 py-1.5 rounded-lg text-xs font-semibold text-white shadow transition">保存配置</button>
        </div>
      </div>
    </div>
  </div>

  <!-- WeChat ClawBot Modal (直连个人微信 ClawBot) -->
  <div id="clawbotModal" class="fixed inset-0 bg-black/85 backdrop-blur-md z-50 hidden flex items-center justify-center p-4">
    <div class="bg-gray-900 border border-emerald-500/40 w-full max-w-lg rounded-2xl flex flex-col shadow-2xl overflow-hidden">
      <div class="flex justify-between items-center px-6 py-4 border-b border-gray-800 bg-gray-950/90">
        <div>
          <h3 class="text-sm font-bold text-white flex items-center gap-2">
            <i class="fa-brands fa-weixin text-emerald-400 text-base"></i> 微信 ClawBot 直连中枢
          </h3>
          <p class="text-[11px] text-gray-400 mt-0.5">内置腾讯官方 iLink 协议 · 免开 WorkBuddy、免公网穿透、转发即入库</p>
        </div>
        <button onclick="closeClawbotModal()" class="text-gray-400 hover:text-white p-1 rounded-lg">
          <i class="fa-solid fa-xmark"></i>
        </button>
      </div>
      <div class="p-6 space-y-4 text-xs text-gray-200 max-h-[75vh] overflow-y-auto">
        <!-- Unbound / Expired QR View -->
        <div id="clawbotQrSection" class="space-y-4">
          <div class="bg-amber-950/30 border border-amber-800/50 rounded-xl px-3.5 py-2.5 text-[11px] text-amber-200 leading-relaxed">
            <i class="fa-solid fa-circle-info mr-1"></i>
            注意：同一微信号同时只能在线 1 个 ClawBot（与 WorkBuddy 绑定互斥）。若此前绑定过其他端，此处扫码后将由本知识库接管微信转发。
          </div>
          <div id="clawbotQrBox" class="flex flex-col items-center justify-center bg-gray-950/80 border border-gray-800 rounded-xl p-5 min-h-[220px]">
            <p class="text-gray-400 text-xs mb-3">点击下方按钮生成绑定二维码，使用手机微信扫码授权</p>
            <button id="btnStartClawbotQr" onclick="startClawbotQr()" class="btn-gradient px-4 py-2 rounded-xl text-xs font-semibold text-white shadow flex items-center gap-1.5">
              <i class="fa-solid fa-qrcode"></i> 生成微信扫码二维码
            </button>
            <img id="clawbotQrImg" src="" alt="微信扫码二维码" class="hidden w-48 h-48 bg-white p-2 rounded-xl shadow-lg my-2">
            <div id="clawbotQrStatusText" class="text-[11px] text-indigo-300 mt-2 hidden"></div>
          </div>
        </div>

        <!-- Bound Status View -->
        <div id="clawbotBoundSection" class="hidden space-y-4">
          <div class="bg-gray-950/80 border border-gray-800 rounded-xl p-4 space-y-2.5">
            <div class="flex items-center justify-between">
              <span class="text-gray-400">运行状态:</span>
              <span id="clawbotStateBadge" class="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-950 text-emerald-300 border border-emerald-700/60">运行中</span>
            </div>
            <div class="flex items-center justify-between">
              <span class="text-gray-400">Bot 标识:</span>
              <span id="clawbotIdText" class="font-mono text-gray-200">-</span>
            </div>
            <div class="flex items-center justify-between">
              <span class="text-gray-400">绑定时间:</span>
              <span id="clawbotBoundAtText" class="font-mono text-gray-400">-</span>
            </div>
            <div class="flex items-center justify-between">
              <span class="text-gray-400">最近心跳 / 处理数:</span>
              <span id="clawbotHeartbeatText" class="font-mono text-gray-300">-</span>
            </div>
            <div id="clawbotLastErrorBox" class="hidden text-[11px] text-rose-300 bg-rose-950/40 border border-rose-800/60 rounded-lg px-2.5 py-1.5"></div>
          </div>

          <div class="flex items-center gap-2">
            <button id="btnToggleClawbot" onclick="toggleClawbot()" class="flex-1 py-2 rounded-xl text-xs font-semibold border transition"></button>
            <button onclick="startClawbotQr(true)" class="px-3 py-2 rounded-xl text-xs bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 transition">重新扫码</button>
            <button onclick="unbindClawbot()" class="px-3 py-2 rounded-xl text-xs bg-rose-950/60 hover:bg-rose-900/70 text-rose-300 border border-rose-800/60 transition">解绑 Bot</button>
          </div>

          <div class="bg-indigo-950/30 border border-indigo-800/40 rounded-xl p-3.5 text-[11px] text-indigo-200 space-y-1">
            <div class="font-semibold text-white mb-1"><i class="fa-solid fa-paper-plane text-indigo-400 mr-1"></i> 手机微信直接发指令即可使用：</div>
            <div>• 直接转发/粘贴公众号、B站、网页链接 → 自动查重、抓图、大模型分类并微信回执</div>
            <div>• 发送 <code class="bg-black/40 px-1.5 py-0.5 rounded">强制 链接</code> → 忽略去重强制重新结构化</div>
            <div>• 发送 <code class="bg-black/40 px-1.5 py-0.5 rounded">查 关键词</code> 或 <code class="bg-black/40 px-1.5 py-0.5 rounded">状态</code> → 检索知识库或查看统计</div>
          </div>

          <div>
            <div class="text-[11px] font-semibold text-gray-400 mb-1.5">最近微信处理动态:</div>
            <div id="clawbotEventsList" class="space-y-1.5 max-h-36 overflow-y-auto text-[11px] text-gray-300 bg-gray-950/60 border border-gray-800 rounded-xl p-2.5">
              <div class="text-gray-500 text-center py-2">暂无处理记录</div>
            </div>
          </div>
        </div>
      </div>
      <div class="px-6 py-3 border-t border-gray-800 bg-gray-950/90 flex justify-between items-center text-[10px] text-gray-500">
        <span>凭证仅存于本地 local_clawbot_config.json（已屏蔽 Git 同步）</span>
        <button onclick="closeClawbotModal()" class="px-3 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 text-xs">关闭</button>
      </div>
    </div>
  </div>

  <script>
    let taxonomyData = null;
    let currentDomain = 'all';
    let currentSubCategory = 'all';
    let currentCategoryName = '全部知识资产包';
    let activePackageId = null;
    let searchDebounceTimer = null;

    // Toast 浮动提示
    function showToast(msg, isSuccess = true) {
      const toast = document.getElementById('toast');
      const toastMsg = document.getElementById('toastMsg');
      const toastIcon = document.getElementById('toastIcon');
      toastMsg.innerText = msg;
      toastIcon.className = isSuccess ? 'fa-solid fa-circle-check text-emerald-400' : 'fa-solid fa-triangle-exclamation text-rose-400';
      toast.classList.remove('translate-y-[-100px]', 'opacity-0', 'pointer-events-none');
      setTimeout(() => {
        toast.classList.add('translate-y-[-100px]', 'opacity-0', 'pointer-events-none');
      }, 3500);
    }

    function toggleIngestPanel() {
      const panel = document.getElementById('ingestPanel');
      panel.classList.toggle('hidden');
    }

    // 处理领域联动二级子分类
    function handleDomainChange() {
      const domSelect = document.getElementById('selectDomain');
      const subSelect = document.getElementById('selectSubCategory');
      const domVal = domSelect.value;
      subSelect.innerHTML = '<option value="">📌 智能识别二级子方向</option>';
      if (!domVal || !taxonomyData || !taxonomyData.domains[domVal]) return;

      const subCats = taxonomyData.domains[domVal].sub_categories || {};
      for (const [subId, subInfo] of Object.entries(subCats)) {
        const opt = document.createElement('option');
        opt.value = subId;
        opt.innerText = `${subInfo.icon || '📌'} ${subInfo.name}`;
        subSelect.appendChild(opt);
      }
    }

    // 1. 加载知识层级树 (Taxonomy Tree)
    async function loadTaxonomy() {
      try {
        const res = await fetch('/api/taxonomy');
        taxonomyData = await res.json();
        const treeContainer = document.getElementById('taxonomyTree');
        document.getElementById('statPkgCount').innerText = taxonomyData.total_packages || 0;
        document.getElementById('statSrcCount').innerText = taxonomyData.total_sources || 0;

        let html = `
          <div onclick="selectCategory('all', 'all', '全部知识资产包')" 
            class="px-2.5 py-2 rounded-xl cursor-pointer text-xs flex items-center justify-between transition border border-transparent hover:bg-gray-800/80 ${currentDomain === 'all' ? 'active-nav-item' : 'text-gray-300'}">
            <span class="flex items-center gap-2 font-medium">
              <i class="fa-solid fa-layer-group text-indigo-400"></i> 全部资产
            </span>
            <span class="text-[10px] bg-gray-800 text-gray-300 px-1.5 py-0.5 rounded font-mono shrink-0">${taxonomyData.total_packages}包·${taxonomyData.total_sources || 0}篇</span>
          </div>
        `;

        for (const [domKey, domInfo] of Object.entries(taxonomyData.domains)) {
          const domStats = taxonomyData.stats[domKey] || {};
          const domDocStats = (taxonomyData.doc_stats && taxonomyData.doc_stats[domKey]) || {};
          const domTotal = Object.values(domStats).reduce((a, b) => a + b, 0);
          const domDocTotal = Object.values(domDocStats).reduce((a, b) => a + b, 0);
          const domBadge = (domTotal > 0 || domDocTotal > 0) ? `${domTotal}包·${domDocTotal}篇` : '0';
          const isDomActive = currentDomain === domKey && currentSubCategory === 'all';

          html += `
            <div class="pt-1.5">
              <div id="drop-target-${domKey}"
                ondragover="handleCategoryDragOver(event, this)"
                ondragleave="handleCategoryDragLeave(event, this)"
                ondrop="handleCategoryDrop(event, '${domKey}', null, '${domInfo.name.replace(/'/g, "\\'")}', null)"
                onclick="selectCategory('${domKey}', 'all', '${domInfo.name.replace(/'/g, "\\'")}')" 
                class="px-2.5 py-1.5 rounded-xl cursor-pointer text-xs flex items-center justify-between transition border border-transparent hover:bg-gray-800/60 font-semibold group/dom ${isDomActive ? 'active-nav-item' : 'text-gray-200'}">
                <span class="flex items-center gap-1.5 truncate">
                  <span>${domInfo.icon || '📁'}</span>
                  <span class="truncate">${domInfo.name}</span>
                </span>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button onclick="openRenameCategoryModal(event, '${domKey}', null, '${domInfo.name.replace(/'/g, "\\'")}', '${domInfo.icon || '📁'}')"
                    class="opacity-0 group-hover/dom:opacity-100 text-gray-500 hover:text-indigo-300 p-0.5 rounded transition" title="重命名此一级领域">
                    <i class="fa-solid fa-pen text-[9px]"></i>
                  </button>
                  <span class="text-[10px] bg-gray-800/90 text-gray-300 px-1.5 py-0.2 rounded font-mono">${domBadge}</span>
                </div>
              </div>
              <div class="pl-4 space-y-0.5 mt-0.5 border-l border-gray-800/80 ml-2">
          `;

          for (const [subKey, subInfo] of Object.entries(domInfo.sub_categories || {})) {
            const count = domStats[subKey] || 0;
            const docCount = domDocStats[subKey] || 0;
            const subBadge = (count > 0 || docCount > 0) ? `${count}包·${docCount}篇` : '0';
            const isSubActive = currentDomain === domKey && currentSubCategory === subKey;
            html += `
              <div id="drop-target-${domKey}-${subKey}"
                ondragover="handleCategoryDragOver(event, this)"
                ondragleave="handleCategoryDragLeave(event, this)"
                ondrop="handleCategoryDrop(event, '${domKey}', '${subKey}', '${domInfo.name.replace(/'/g, "\\'")}', '${subInfo.name.replace(/'/g, "\\'")}')"
                onclick="selectCategory('${domKey}', '${subKey}', '${subInfo.name.replace(/'/g, "\\'")}')" 
                class="px-2 py-1 rounded-lg cursor-pointer text-[11px] flex items-center justify-between transition hover:bg-gray-800/50 group/sub ${isSubActive ? 'active-nav-item' : 'text-gray-400 hover:text-gray-200'}">
                <span class="flex items-center gap-1.5 truncate">
                  <span class="text-[10px]">${subInfo.icon || '📌'}</span>
                  <span class="truncate">${subInfo.name}</span>
                </span>
                <div class="flex items-center gap-1 shrink-0">
                  <button onclick="openRenameCategoryModal(event, '${domKey}', '${subKey}', '${subInfo.name.replace(/'/g, "\\'")}', '${subInfo.icon || '📌'}')"
                    class="opacity-0 group-hover/sub:opacity-100 text-gray-500 hover:text-indigo-300 p-0.5 rounded transition" title="重命名此子板块">
                    <i class="fa-solid fa-pen text-[9px]"></i>
                  </button>
                  <span class="text-[10px] ${(count > 0 || docCount > 0) ? 'text-indigo-400 font-bold' : 'text-gray-600'} font-mono">${subBadge}</span>
                </div>
              </div>
            `;
          }

          html += `
              </div>
            </div>
          `;
        }

        treeContainer.innerHTML = html;
      } catch (e) {
        console.error('Failed to load taxonomy:', e);
      }
    }

    function selectCategory(dom, sub, name) {
      currentDomain = dom;
      currentSubCategory = sub;
      currentCategoryName = name;
      loadTaxonomy();
      loadPackages();
    }

    // 2. 加载资产包列表
    async function loadPackages() {
      try {
        let url = '/api/packages';
        const params = [];
        if (currentDomain !== 'all') params.push(`domain=${currentDomain}`);
        if (currentSubCategory !== 'all') params.push(`sub=${currentSubCategory}`);
        if (params.length > 0) url += '?' + params.join('&');

        const res = await fetch(url);
        const data = await res.json();
        const container = document.getElementById('packagesList');
        document.getElementById('currentFilterTitle').innerHTML = `<i class="fa-solid fa-cubes text-indigo-400"></i> ${currentCategoryName}`;
        document.getElementById('pkgListSubTitle').innerText = `包含 ${data.packages.length} 个知识资产包`;

        if (data.packages.length === 0) {
          container.innerHTML = `
            <div class="text-center py-12 px-4 text-gray-500 text-xs">
              <i class="fa-regular fa-folder-open text-2xl mb-2 text-gray-600 block"></i>
              当前分类下暂无资产包<br>
              <button onclick="toggleIngestPanel()" class="mt-3 text-indigo-400 hover:underline">立即录入第一篇资料</button>
            </div>
          `;
          if (!activePackageId) {
            document.getElementById('inspectorContent').innerHTML = `
              <div class="text-center py-32 text-gray-500">
                <h4 class="text-sm font-semibold text-gray-400">当前分类无资产包</h4>
                <p class="text-xs text-gray-500 mt-1">请选择其它分类或录入新知识源</p>
              </div>
            `;
          }
          return;
        }

        container.innerHTML = data.packages.map(p => `
          <div draggable="true"
            id="pkg-card-${p.id}"
            ondragstart="handlePkgDragStart(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${p.domain}', '${p.sub_category}')"
            ondragend="handlePkgDragEnd(event)"
            onclick="selectPackage('${p.id}')" 
            class="glass-card hover:border-indigo-500/60 transition p-3.5 rounded-xl cursor-grab active:cursor-grabbing relative group ${activePackageId === p.id ? 'active-pkg-card' : ''}">
            <div class="flex justify-between items-start mb-1">
              <div class="pr-2">
                <div class="flex items-center gap-1.5 text-[10px] text-indigo-400 font-mono">
                  <i class="fa-solid fa-grip-vertical text-gray-600 hover:text-gray-400 cursor-grab" title="按住可拖拽至左侧任意板块调整从属"></i>
                  <span>${p.domain_icon || '📁'} ${p.domain_name || '通用'}</span>
                  <span>/</span>
                  <span class="text-gray-400">${p.sub_category_name || p.sub_category || '默认'}</span>
                </div>
                <h4 class="font-bold text-white text-xs mt-0.5 leading-snug">${p.name}</h4>
              </div>
              <div class="flex items-center gap-1 shrink-0">
                <span class="text-[10px] px-1.5 py-0.5 bg-indigo-950/70 text-indigo-300 rounded border border-indigo-800/50 font-mono">${p.item_count} 条</span>
              </div>
            </div>
            <p class="text-[11px] text-gray-400 line-clamp-2 mb-2 leading-relaxed">${p.description}</p>
            <div class="flex items-center justify-between pt-1">
              <div class="flex flex-wrap gap-1">
                ${(p.tags || []).slice(0, 3).map(t => `<span class="text-[9px] bg-gray-900 text-gray-300 px-1.5 py-0.5 rounded border border-gray-800">${t}</span>`).join('')}
              </div>
              <div class="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition">
                <button onclick="openMovePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${p.domain}', '${p.sub_category}')" class="text-gray-500 hover:text-indigo-400 p-1 rounded hover:bg-gray-800 transition" title="调整所属板块 (可点击选择或直接拖拽)">
                  <i class="fa-solid fa-arrows-up-down-left-right text-xs"></i>
                </button>
                <button onclick="openPromotePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${p.domain}')" class="text-gray-500 hover:text-amber-400 p-1 rounded hover:bg-gray-800 transition" title="将此项目提升为二级子板块">
                  <i class="fa-solid fa-star text-xs"></i>
                </button>
                <button onclick="openRenamePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${(p.description || '').replace(/'/g, "\\'")}')" class="text-gray-500 hover:text-indigo-400 p-1 rounded hover:bg-gray-800 transition" title="重命名资产包与简介">
                  <i class="fa-solid fa-pen-to-square text-xs"></i>
                </button>
                <button onclick="deletePackage(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}')" class="text-gray-500 hover:text-rose-400 p-1 rounded hover:bg-gray-800 transition" title="彻底删除此资产包">
                  <i class="fa-regular fa-trash-can text-xs"></i>
                </button>
              </div>
            </div>
          </div>
        `).join('');

        // 默认选中第一个
        const exists = data.packages.find(p => p.id === activePackageId);
        if (!exists && data.packages.length > 0) {
          selectPackage(data.packages[0].id);
        }
      } catch (e) {
        console.error('Failed to load packages:', e);
      }
    }

    let currentPackageData = null;
    let currentSourceIndex = 0;
    let currentInspectorTab = 'article';
    let isFocusReader = false;

    function toggleFocusReader() {
      isFocusReader = !isFocusReader;
      const colTax = document.getElementById('colTaxonomy');
      const colPkg = document.getElementById('colPackages');
      const colInsp = document.getElementById('colInspector');
      const btn = document.getElementById('btnFocusReader');
      if (colTax) colTax.classList.toggle('hidden', isFocusReader);
      if (colPkg) colPkg.classList.toggle('hidden', isFocusReader);
      if (colInsp) {
        colInsp.className = isFocusReader
          ? 'col-span-12 flex flex-col glass-pane rounded-2xl p-5 overflow-hidden'
          : 'col-span-12 md:col-span-5 lg:col-span-7 flex flex-col glass-pane rounded-2xl p-5 overflow-hidden';
      }
      if (btn) {
        btn.innerHTML = isFocusReader
          ? '<i class="fa-solid fa-compress text-indigo-400"></i> 退出宽屏'
          : '<i class="fa-solid fa-expand text-indigo-400"></i> 宽屏阅读';
      }
    }

    function switchInspectorTab(tab) {
      currentInspectorTab = tab;
      ['article', 'matrix', 'gallery'].forEach(t => {
        const panel = document.getElementById(`tab-panel-${t}`);
        const btn = document.getElementById(`tab-btn-${t}`);
        if (panel) panel.classList.toggle('hidden', t !== tab);
        if (btn) {
          btn.className = t === tab
            ? 'px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-indigo-600 text-white shadow flex items-center gap-1.5 transition'
            : 'px-3.5 py-1.5 rounded-lg text-xs font-medium text-gray-400 hover:text-white hover:bg-gray-800/80 flex items-center gap-1.5 transition';
        }
      });
    }

    function selectInlineSource(idx) {
      if (!currentPackageData) return;
      currentSourceIndex = idx;
      const sources = currentPackageData.metadata.sources || [];
      sources.forEach((_, i) => {
        const pill = document.getElementById(`src-pill-${i}`);
        if (pill) {
          pill.className = i === idx
            ? 'px-3 py-1 rounded-full text-[11px] font-semibold bg-emerald-700/80 text-white border border-emerald-500/70 transition truncate max-w-xs'
            : 'px-3 py-1 rounded-full text-[11px] bg-gray-900 text-gray-400 hover:text-white border border-gray-800 transition truncate max-w-xs';
        }
      });
      loadInlineSource(idx);
    }

    function openCurrentSourceReader() {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const s = (p.sources || [])[currentSourceIndex];
      if (!s) return;
      openLocalReader(p.id, s.file, encodeURIComponent(s.title || ''), s.url || '');
    }

    function playCurrentSourceVideo() {
      if (!currentPackageData) return;
      const s = (currentPackageData.metadata.sources || [])[currentSourceIndex];
      if (!s || !s.url) return;
      playVideo(s.url, encodeURIComponent(s.title || ''));
    }

    function renameCurrentSource() {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const s = (p.sources || [])[currentSourceIndex];
      if (!s) return;
      openRenameSourceModal(p.id, s.file, s.title || '');
    }

    function splitCurrentSource() {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const s = (p.sources || [])[currentSourceIndex];
      if (!s) return;
      openSplitSourceModal(p.id, s.file, s.title || '', p.domain, p.sub_category);
    }

    function moveCurrentSource() {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const s = (p.sources || [])[currentSourceIndex];
      if (!s) return;
      openMoveSourceModal(p.id, s.file, s.title || '');
    }

    function deleteCurrentSource() {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const s = (p.sources || [])[currentSourceIndex];
      if (!s) return;
      deleteSource(p.id, s.file);
    }

    async function loadInlineSource(idx) {
      if (!currentPackageData) return;
      const p = currentPackageData.metadata;
      const pkgId = p.id;
      const s = (p.sources || [])[idx];
      const toolbar = document.getElementById('inlineSourceToolbar');
      const bodyEl = document.getElementById('inlineArticleBody');
      if (!s || !bodyEl) return;

      const isVideo = isVideoSource(s);
      if (toolbar) {
        toolbar.innerHTML = `
          <div class="flex flex-wrap items-center gap-2 text-[11px] text-gray-400">
            <span class="px-2 py-0.5 rounded bg-indigo-950/70 text-indigo-300 border border-indigo-800/60 font-mono">[${s.type || 'doc'}]</span>
            <span><i class="fa-solid fa-user-pen mr-1"></i>${s.author || '未知'}</span>
            <span>·</span>
            <span><i class="fa-regular fa-clock mr-1"></i>${s.ingested_at || '-'}</span>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 shrink-0">
            ${isVideo ? `<button onclick="playCurrentSourceVideo()" class="px-2.5 py-1 bg-rose-600 hover:bg-rose-500 text-white rounded-lg text-[11px] font-semibold flex items-center gap-1 shadow transition"><i class="fa-solid fa-circle-play"></i> 播放视频</button>` : ''}
            <button onclick="openCurrentSourceReader()" class="px-2.5 py-1 bg-emerald-700/80 hover:bg-emerald-600 text-white rounded-lg text-[11px] font-medium flex items-center gap-1 transition" title="在全屏弹窗中阅读"><i class="fa-solid fa-up-right-and-down-left-from-center"></i> 弹窗阅读</button>
            ${s.url ? `<a href="${s.url}" target="_blank" class="px-2 py-1 bg-gray-800 hover:bg-gray-700 text-gray-300 rounded-lg text-[11px] flex items-center gap-1">原网 <i class="fa-solid fa-arrow-up-right-from-square text-[9px]"></i></a>` : ''}
            <button onclick="renameCurrentSource()" class="text-gray-400 hover:text-indigo-400 p-1.5 rounded-lg hover:bg-gray-800 transition" title="重命名此资料标题"><i class="fa-solid fa-pen-to-square"></i></button>
            <button onclick="splitCurrentSource()" class="text-gray-400 hover:text-emerald-400 p-1.5 rounded-lg hover:bg-gray-800 transition" title="拆解为独立子项目"><i class="fa-solid fa-scissors"></i></button>
            <button onclick="moveCurrentSource()" class="text-gray-400 hover:text-indigo-400 p-1.5 rounded-lg hover:bg-gray-800 transition" title="迁移至其他资产包"><i class="fa-solid fa-arrow-right-to-bracket"></i></button>
            <button onclick="deleteCurrentSource()" class="text-gray-400 hover:text-rose-400 p-1.5 rounded-lg hover:bg-gray-800 transition" title="删除此资料文件"><i class="fa-regular fa-trash-can"></i></button>
          </div>
        `;
      }

      bodyEl.innerHTML = '<div class="text-center py-16 text-gray-400 text-xs"><i class="fa-solid fa-spinner animate-spin text-xl mb-2 block"></i> 正在加载本地脱机正文与配图...</div>';
      try {
        const res = await fetch(`/api/source_content/${pkgId}?file=${encodeURIComponent(s.file)}`);
        const data = await res.json();
        let content = data.content || '';
        let fmHtml = '';
        if (content.startsWith('---')) {
          const parts = content.split('---', 3);
          if (parts.length >= 3) {
            content = parts[2];
            const escFm = parts[1].trim().replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            fmHtml = `
              <details class="mb-4 bg-black/40 border border-gray-800/80 rounded-xl px-3.5 py-2 text-xs">
                <summary class="cursor-pointer text-indigo-300/90 hover:text-indigo-200 font-medium select-none">
                  <i class="fa-solid fa-fingerprint mr-1"></i> 查看归档元数据 (作者 / 来源链接 / 时间)
                </summary>
                <pre class="mt-2 text-emerald-400/90 whitespace-pre-wrap font-mono text-[11px] overflow-x-auto">${escFm}</pre>
              </details>
            `;
          }
        }
        content = content.replace(/\(assets\//g, `(/packages/${pkgId}/assets/`);
        content = content.replace(/\(keyframes\//g, `(/packages/${pkgId}/keyframes/`);

        let parsedHtml = marked.parse(content);
        parsedHtml = parsedHtml.replace(
          /<img /g,
          '<img referrerpolicy="no-referrer" loading="lazy" onclick="viewImageLightbox(this.src)" class="rounded-xl max-h-[65vh] mx-auto my-4 cursor-zoom-in border border-gray-800/80 shadow-lg" '
        );

        bodyEl.innerHTML = fmHtml + (content.trim()
          ? `<div class="prose-clean text-sm md:text-[15px] leading-7 text-gray-200 space-y-4">${parsedHtml}</div>`
          : `<div class="p-8 text-center text-gray-400 bg-gray-950/60 rounded-xl border border-gray-800"><i class="fa-solid fa-file-circle-exclamation text-yellow-500 text-xl mb-2 block"></i>当前资料暂无正文文本，已保留归档元数据与原网链接。</div>`);
      } catch (e) {
        bodyEl.innerHTML = `<div class="text-rose-400 p-4 text-xs">加载脱机正文失败: ${e.message}</div>`;
      }
    }

    // 3. 选中并检视单个资产包
    async function selectPackage(pkgId) {
      activePackageId = pkgId;
      document.querySelectorAll('#packagesList > div').forEach(el => {
        el.classList.remove('active-pkg-card');
      });
      const activeCard = document.getElementById(`pkg-card-${pkgId}`);
      if (activeCard) activeCard.classList.add('active-pkg-card');

      const container = document.getElementById('inspectorContent');
      container.innerHTML = '<div class="text-center py-20 text-gray-400 text-xs"><i class="fa-solid fa-spinner animate-spin text-lg mb-2 block"></i> 正在加载资产包内容...</div>';

      try {
        const res = await fetch(`/api/packages/${pkgId}`);
        const data = await res.json();
        currentPackageData = data;
        currentSourceIndex = 0;

        const p = data.metadata;
        const sources = p.sources || [];
        const matrix = p.knowledge_matrix || [];
        const allGallery = [...new Set([...(data.keyframes || []), ...(data.assets || [])])];
        const defaultTab = sources.length > 0 ? 'article' : 'matrix';

        // 构建结构化对比矩阵
        let matrixHtml = '<div class="p-8 text-center text-gray-500 text-xs bg-gray-900/50 rounded-xl border border-gray-800">当前资产包暂无结构化对比矩阵卡片</div>';
        if (matrix.length > 0) {
          matrixHtml = `
            <div class="space-y-4">
              ${matrix.map((m, idx) => `
                <div class="bg-gray-900/90 border border-gray-800/90 p-4 rounded-xl space-y-3">
                  <div class="flex justify-between items-start border-b border-gray-800 pb-2.5">
                    <div class="flex items-center gap-2">
                      <span class="w-5 h-5 rounded-md bg-indigo-950 text-indigo-400 text-[10px] flex items-center justify-center font-bold border border-indigo-800/50">${idx + 1}</span>
                      <h5 class="text-xs font-bold text-white">${m.entity_name}</h5>
                      ${m.merged_sources_count > 1 ? `<span class="text-[9px] bg-purple-950 text-purple-300 px-1.5 py-0.5 rounded border border-purple-800 flex items-center gap-1"><i class="fa-solid fa-code-merge"></i> 融合 ${m.merged_sources_count} 篇资料</span>` : ''}
                    </div>
                    <span class="text-[10px] px-2 py-0.5 rounded font-medium ${(m.local_deployable || '').includes('纯本地') ? 'bg-emerald-950 text-emerald-400 border border-emerald-800' : 'bg-amber-950 text-amber-400 border border-amber-800'}">
                      ${m.local_deployable || '-'}
                    </span>
                  </div>

                  <div class="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px]">
                    <div class="bg-black/30 p-2.5 rounded-lg border border-gray-800/60">
                      <span class="text-gray-400 block font-semibold mb-0.5"><i class="fa-solid fa-bullseye text-indigo-400 mr-1"></i> 核心功能与定位:</span>
                      <span class="text-gray-200">${m.core_function || '-'}</span>
                    </div>
                    <div class="bg-black/30 p-2.5 rounded-lg border border-gray-800/60">
                      <span class="text-gray-400 block font-semibold mb-0.5"><i class="fa-solid fa-memory text-yellow-400 mr-1"></i> 硬件配置要求:</span>
                      <span class="text-gray-200">${m.hardware_specs || '-'}</span>
                    </div>
                    <div class="bg-black/30 p-2.5 rounded-lg border border-gray-800/60">
                      <span class="text-gray-400 block font-semibold mb-0.5"><i class="fa-solid fa-cubes-stacked text-blue-400 mr-1"></i> 运行环境与依赖:</span>
                      <span class="text-gray-200">${m.environment || '-'}</span>
                    </div>
                    <div class="bg-black/30 p-2.5 rounded-lg border border-gray-800/60">
                      <span class="text-gray-400 block font-semibold mb-0.5"><i class="fa-solid fa-users text-emerald-400 mr-1"></i> 知识贡献来源:</span>
                      <span class="text-gray-200">${(m.sources_contributed || []).join(', ') || '-'}</span>
                    </div>
                  </div>

                  <div class="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px] pt-1">
                    <div class="bg-emerald-950/20 border border-emerald-800/30 p-2.5 rounded-lg">
                      <span class="text-emerald-400 font-semibold block mb-1"><i class="fa-solid fa-thumbs-up mr-1"></i> 同类核心优势:</span>
                      <ul class="list-disc list-inside space-y-0.5 text-gray-300">
                        ${(m.competitive_advantages || []).slice(0, 5).map(a => `<li>${a}</li>`).join('')}
                      </ul>
                    </div>
                    <div class="bg-rose-950/20 border border-rose-800/30 p-2.5 rounded-lg">
                      <span class="text-rose-400 font-semibold block mb-1"><i class="fa-solid fa-triangle-exclamation mr-1"></i> 劣势、边界与避坑要点:</span>
                      <ul class="list-disc list-inside space-y-0.5 text-gray-300">
                        ${(m.limitations_and_pitfalls || []).slice(0, 5).map(pt => `<li>${pt}</li>`).join('')}
                      </ul>
                    </div>
                  </div>
                </div>
              `).join('')}
            </div>
          `;
        }

        const escSummary = (data.summary || '')
          .replace(/\(keyframes\//g, `(/packages/${pkgId}/keyframes/`)
          .replace(/\(assets\//g, `(/packages/${pkgId}/assets/`);

        container.innerHTML = `
          <!-- Compact Header & Actions Bar -->
          <div class="border-b border-gray-800/80 pb-3.5 mb-4">
            <div class="flex flex-col xl:flex-row xl:justify-between xl:items-start gap-3">
              <div class="min-w-0">
                <div class="flex items-center gap-1.5 text-[11px] font-mono text-indigo-400 mb-1">
                  <span>${p.domain_icon || '📁'} ${p.domain_name}</span>
                  <span>></span>
                  <span>${p.sub_category_name || p.sub_category}</span>
                </div>
                <div class="flex flex-wrap items-center gap-2">
                  <h2 class="text-lg font-bold text-white tracking-tight">${p.name}</h2>
                  <button onclick="openRenamePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${(p.description || '').replace(/'/g, "\\'")}')" class="text-gray-400 hover:text-indigo-400 p-1 transition" title="重命名资产包与简介">
                    <i class="fa-solid fa-pen-to-square text-sm"></i>
                  </button>
                  <button onclick="openMovePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${p.domain}', '${p.sub_category}')" class="text-[11px] px-2 py-0.5 bg-gray-800 hover:bg-gray-700 text-gray-300 rounded-lg flex items-center gap-1 transition" title="调整所属板块">
                    <i class="fa-solid fa-arrows-up-down-left-right text-indigo-400"></i> 移动板块
                  </button>
                  <button onclick="openPromotePackageModal(event, '${p.id}', '${p.name.replace(/'/g, "\\'")}', '${p.domain}')" class="text-[11px] px-2 py-0.5 bg-amber-950/60 hover:bg-amber-900/80 text-amber-200 border border-amber-800/60 rounded-lg flex items-center gap-1 transition" title="将此项目提升为二级子板块">
                    <i class="fa-solid fa-star text-amber-400"></i> 升为二级
                  </button>
                </div>
                <p class="text-xs text-gray-400 mt-1 line-clamp-2">${p.description || ''}</p>
              </div>
              <div class="flex flex-wrap items-center gap-1.5 shrink-0">
                <button id="btnFocusReader" onclick="toggleFocusReader()" class="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 hover:bg-gray-700 text-gray-100 border border-indigo-500/40 flex items-center gap-1.5 shadow transition" title="隐藏左侧分类与卡片列表，全宽沉浸阅读">
                  ${isFocusReader ? '<i class="fa-solid fa-compress text-indigo-400"></i> 退出宽屏' : '<i class="fa-solid fa-expand text-indigo-400"></i> 宽屏阅读'}
                </button>
                <button onclick="exportToAgent('${p.id}', 'cursor')" class="btn-agent hover:opacity-90 text-white px-2.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1 shadow" title="复制为 Cursor Rule 上下文">
                  <i class="fa-solid fa-code"></i> Cursor
                </button>
                <button onclick="exportToAgent('${p.id}', 'codex')" class="bg-purple-600 hover:bg-purple-700 text-white px-2.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1 shadow" title="复制为 Codex System Prompt">
                  <i class="fa-solid fa-robot"></i> Codex
                </button>
                <button onclick="exportToAgent('${p.id}', 'hermes')" class="bg-emerald-600 hover:bg-emerald-700 text-white px-2.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1 shadow" title="派发给 Hermes Agent">
                  <i class="fa-solid fa-brain"></i> Hermes
                </button>
                <button onclick="exportToAgent('${p.id}', 'antigravity')" class="bg-sky-600 hover:bg-sky-500 text-white px-2.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1 shadow" title="复制为 Antigravity 知识注入包">
                  <i class="fa-solid fa-rocket"></i> Antigravity
                </button>
                <button onclick="exportToAgent('${p.id}', 'qoder')" class="bg-amber-600 hover:bg-amber-500 text-white px-2.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1 shadow" title="复制为 Qoder / Quest Mode 工程规范上下文">
                  <i class="fa-solid fa-terminal"></i> Qoder
                </button>
                <button onclick="deletePackage(null, '${p.id}', '${p.name.replace(/'/g, "\\'")}')" class="bg-gray-800 hover:bg-rose-950 text-gray-400 hover:text-rose-400 px-2 py-1.5 rounded-lg text-xs font-medium border border-gray-700 transition" title="删除此资产包">
                  <i class="fa-regular fa-trash-can"></i>
                </button>
              </div>
            </div>

            <!-- 3 Clean Tabs -->
            <div class="flex flex-wrap items-center gap-2 mt-4 pt-3 border-t border-gray-800/60">
              <button id="tab-btn-article" onclick="switchInspectorTab('article')" class="px-3.5 py-1.5 rounded-lg text-xs font-medium text-gray-400 hover:text-white flex items-center gap-1.5 transition">
                <i class="fa-solid fa-book-open"></i> 脱机正文阅读 ${sources.length > 0 ? `(${sources.length})` : ''}
              </button>
              <button id="tab-btn-matrix" onclick="switchInspectorTab('matrix')" class="px-3.5 py-1.5 rounded-lg text-xs font-medium text-gray-400 hover:text-white flex items-center gap-1.5 transition">
                <i class="fa-solid fa-microchip"></i> 核心矩阵 ${matrix.length > 0 ? `(${matrix.length})` : ''}
              </button>
              <button id="tab-btn-gallery" onclick="switchInspectorTab('gallery')" class="px-3.5 py-1.5 rounded-lg text-xs font-medium text-gray-400 hover:text-white flex items-center gap-1.5 transition">
                <i class="fa-solid fa-images"></i> 关键帧与图库 (${allGallery.length})
              </button>
            </div>
          </div>

          <!-- Tab 1: Offline Article Reading -->
          <div id="tab-panel-article" class="space-y-4">
            ${sources.length > 0 ? `
              ${sources.length > 1 ? `
                <div class="flex flex-wrap gap-2">
                  ${sources.map((s, idx) => `
                    <button id="src-pill-${idx}" onclick="selectInlineSource(${idx})" class="${idx === 0 ? 'px-3 py-1 rounded-full text-[11px] font-semibold bg-emerald-700/80 text-white border border-emerald-500/70' : 'px-3 py-1 rounded-full text-[11px] bg-gray-900 text-gray-400 hover:text-white border border-gray-800'} transition truncate max-w-xs" title="${(s.title || '').replace(/"/g, '&quot;')}">
                      ${idx + 1}. ${s.title || '未命名资料'}
                    </button>
                  `).join('')}
                </div>
              ` : ''}
              <div id="inlineSourceToolbar" class="bg-gray-900/70 border border-gray-800/80 px-3.5 py-2 rounded-xl flex flex-wrap justify-between items-center gap-2"></div>
              <div id="inlineArticleBody" class="min-h-[300px] pb-6"></div>
            ` : `
              <div class="p-10 text-center text-gray-500 text-xs bg-gray-900/50 rounded-xl border border-gray-800">
                <i class="fa-regular fa-folder-open text-2xl mb-2 block text-gray-600"></i>
                当前资产包暂无脱机文献资料
              </div>
            `}
          </div>

          <!-- Tab 2: Structured Matrix -->
          <div id="tab-panel-matrix" class="hidden space-y-4 pb-6">
            ${matrixHtml}
            ${data.summary ? `
              <details class="bg-gray-900/70 border border-gray-800 rounded-xl px-4 py-3 text-xs">
                <summary class="cursor-pointer text-purple-300 hover:text-purple-200 font-semibold select-none">
                  <i class="fa-solid fa-file-waveform mr-1"></i> 查看汇总大纲原文 (SUMMARY.md)
                </summary>
                <div class="mt-3 pt-3 border-t border-gray-800 prose-clean text-sm leading-7 text-gray-300">
                  ${marked.parse(escSummary)}
                </div>
              </details>
            ` : ''}
          </div>

          <!-- Tab 3: Spacious Gallery -->
          <div id="tab-panel-gallery" class="hidden pb-6">
            ${allGallery.length > 0 ? `
              <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                ${allGallery.map(src => `
                  <div onclick="viewImageLightbox('${src}')" class="group relative rounded-xl overflow-hidden border border-gray-800 bg-black/70 cursor-zoom-in shadow-lg">
                    <img src="${src}" class="w-full h-52 md:h-60 object-contain bg-black/60 group-hover:scale-[1.02] transition duration-200" loading="lazy">
                    <div class="absolute inset-0 bg-black/30 opacity-0 group-hover:opacity-100 transition flex items-center justify-center text-white text-xs gap-1.5 pointer-events-none">
                      <span class="px-3 py-1 rounded-full bg-black/80 border border-gray-700"><i class="fa-solid fa-magnifying-glass-plus mr-1"></i> 点击查看大图</span>
                    </div>
                    <div class="bg-gray-950/90 border-t border-gray-800/80 text-[11px] text-gray-400 px-3 py-1.5 truncate font-mono">${src.split('/').pop()}</div>
                  </div>
                `).join('')}
              </div>
            ` : `
              <div class="p-10 text-center text-gray-500 text-xs bg-gray-900/50 rounded-xl border border-gray-800">
                <i class="fa-regular fa-images text-2xl mb-2 block text-gray-600"></i>
                当前资产包暂无关键帧或配图资产
              </div>
            `}
          </div>
        `;

        switchInspectorTab(defaultTab);
        if (sources.length > 0) {
          loadInlineSource(0);
        }
      } catch (e) {
        console.error(e);
      }
    }

    // 4. 全局检索
    function handleSearch(val) {
      clearTimeout(searchDebounceTimer);
      const btnClear = document.getElementById('btnClearSearch');
      if (val.trim()) {
        btnClear.classList.remove('hidden');
      } else {
        btnClear.classList.add('hidden');
        clearSearch();
        return;
      }

      searchDebounceTimer = setTimeout(async () => {
        const query = val.trim();
        if (!query) return;

        const normalView = document.getElementById('normalHierarchyView');
        const searchView = document.getElementById('searchResultsView');
        const queryLabel = document.getElementById('searchQueryLabel');
        const content = document.getElementById('searchResultsContent');

        normalView.classList.add('hidden');
        searchView.classList.remove('hidden');
        queryLabel.innerText = `"${query}"`;
        content.innerHTML = '<div class="text-center py-20 text-gray-400 text-xs"><i class="fa-solid fa-spinner animate-spin text-lg mb-2 block"></i> 正在全库深度检索...</div>';

        try {
          const res = await fetch(`/api/search?q=${encodeURIComponent(query)}`);
          const data = await res.json();
          let html = '';

          // 匹配到的资产包
          if (data.packages && data.packages.length > 0) {
            html += `
              <div>
                <h4 class="text-xs font-bold uppercase tracking-wider text-white mb-3 flex items-center gap-2">
                  <i class="fa-solid fa-cubes text-indigo-400"></i> 匹配的知识资产包 (${data.packages.length})
                </h4>
                <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  ${data.packages.map(p => `
                    <div onclick="jumpToPackage('${p.id}')" class="glass-card hover:border-indigo-500/60 p-3.5 rounded-xl cursor-pointer transition">
                      <div class="flex justify-between items-start">
                        <h5 class="text-xs font-bold text-white">${p.name}</h5>
                        <span class="text-[10px] bg-indigo-950 text-indigo-300 px-1.5 py-0.5 rounded font-mono">得分: ${p.score}</span>
                      </div>
                      <p class="text-[11px] text-gray-400 line-clamp-2 mt-1 mb-2">${p.description}</p>
                      <div class="flex flex-wrap gap-1">
                        ${(p.tags || []).map(t => `<span class="text-[9px] bg-gray-900 text-gray-400 px-1.5 py-0.5 rounded border border-gray-800">${t}</span>`).join('')}
                      </div>
                    </div>
                  `).join('')}
                </div>
              </div>
            `;
          }

          // 匹配到的具体文档片段
          if (data.sources && data.sources.length > 0) {
            html += `
              <div>
                <h4 class="text-xs font-bold uppercase tracking-wider text-white mb-3 flex items-center gap-2">
                  <i class="fa-solid fa-file-lines text-emerald-400"></i> 匹配的脱机文献与正文片段 (${data.sources.length})
                </h4>
                <div class="space-y-2">
                  ${data.sources.map(s => `
                    <div class="bg-gray-900/90 border border-gray-800 p-3 rounded-xl flex justify-between items-center text-xs">
                      <div class="flex-1 pr-4">
                        <div class="flex items-center gap-2">
                          <span class="text-[10px] text-indigo-400 font-mono">[${s.package_name}]</span>
                          <span class="text-white font-medium">${s.filename}</span>
                        </div>
                        <p class="text-[11px] text-gray-400 mt-1 font-mono bg-black/40 px-2 py-1 rounded border border-gray-800/80">${s.snippet}</p>
                      </div>
                      <button onclick="openLocalReader('${s.package_id}', 'sources/${s.filename}', '${encodeURIComponent(s.filename)}')" class="px-2.5 py-1.5 bg-emerald-700 hover:bg-emerald-600 text-white rounded-lg text-xs font-medium flex items-center gap-1.5 shrink-0">
                        <i class="fa-solid fa-book-open"></i> 本地脱机阅读
                      </button>
                    </div>
                  `).join('')}
                </div>
              </div>
            `;
          }

          if (!html) {
            html = '<div class="text-center py-20 text-gray-500 text-xs">未找到包含该关键词的内容</div>';
          }

          content.innerHTML = html;
        } catch (e) {
          content.innerHTML = `<div class="text-rose-400 text-xs">检索出错: ${e.message}</div>`;
        }
      }, 300);
    }

    function clearSearch() {
      document.getElementById('globalSearchInput').value = '';
      document.getElementById('btnClearSearch').classList.add('hidden');
      document.getElementById('searchResultsView').classList.add('hidden');
      document.getElementById('normalHierarchyView').classList.remove('hidden');
    }

    function jumpToPackage(pkgId) {
      clearSearch();
      selectCategory('all', 'all', '全部知识资产包');
      selectPackage(pkgId);
    }

    // 5. 极速采集与智能分类交互
    let pendingClfData = null;

    function openClassificationModal(data) {
      pendingClfData = data;
      document.getElementById('clfTitle').innerText = data.item_preview.title;
      document.getElementById('clfSourceType').innerText = data.item_preview.source_type || 'web_page';
      document.getElementById('clfSummary').innerText = data.item_preview.summary || '(暂无内容摘要)';

      if (data.suggested_category) {
        document.getElementById('clfNewDomainName').value = data.suggested_category.domain_name || '综合研究领域';
        document.getElementById('clfNewSubName').value = data.suggested_category.sub_name || '实战方法专题';
      } else {
        document.getElementById('clfNewDomainName').value = '新兴前沿专题';
        document.getElementById('clfNewSubName').value = '核心实践';
      }

      // 渲染现有分类下拉选单
      const selectElem = document.getElementById('clfSelectExisting');
      selectElem.innerHTML = '';
      if (data.existing_taxonomy && data.existing_taxonomy.length > 0) {
        data.existing_taxonomy.forEach(d => {
          const optGroup = document.createElement('optgroup');
          optGroup.label = `${d.domain_icon} ${d.domain_name}`;
          (d.sub_categories || []).forEach(s => {
            const opt = document.createElement('option');
            opt.value = `${d.domain_key}::${s.id}`;
            opt.innerText = `${s.icon || '📌'} ${s.name}`;
            optGroup.appendChild(opt);
          });
          selectElem.appendChild(optGroup);
        });
      }

      document.getElementById('classificationModal').classList.remove('hidden');
    }

    function closeClassificationModal() {
      document.getElementById('classificationModal').classList.add('hidden');
      pendingClfData = null;
    }

    async function confirmCreateNewCategory() {
      if (!pendingClfData) return;
      const newDomainName = document.getElementById('clfNewDomainName').value.trim();
      const newSubName = document.getElementById('clfNewSubName').value.trim();
      if (!newDomainName || !newSubName) {
        showToast('请输入完整的一级领域与二级子方向名称', false);
        return;
      }

      const btn = document.getElementById('btnAllowCreateNew');
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> 创建新类别并沉淀中...';

      try {
        const res = await fetch('/api/ingest', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            url: pendingClfData.item_preview.url,
            allow_create_new: true,
            new_domain_key: pendingClfData.suggested_category ? pendingClfData.suggested_category.domain_key : null,
            new_domain_name: newDomainName,
            new_domain_icon: pendingClfData.suggested_category ? pendingClfData.suggested_category.domain_icon : '📁',
            new_sub_key: pendingClfData.suggested_category ? pendingClfData.suggested_category.sub_key : null,
            new_sub_name: newSubName,
            new_sub_icon: pendingClfData.suggested_category ? pendingClfData.suggested_category.sub_icon : '📌',
            force_confirm: true
          })
        });
        const data = await res.json();
        if (data.success) {
          showToast(`成功创建新分类「${newDomainName} > ${newSubName}」并完成归包！`);
          closeClassificationModal();
          document.getElementById('inputUrl').value = '';
          const statusDiv = document.getElementById('ingestStatus');
          statusDiv.className = 'mt-2 text-xs text-emerald-400 block';
          statusDiv.innerText = `成功以新类别入库《${data.title}》！归属 [📁 ${data.domain_name} > 📌 ${data.sub_category_name}]`;
          await loadTaxonomy();
          await loadPackages();
          selectPackage(data.package_id);
        } else {
          throw new Error(data.detail || '创建新类别录入失败');
        }
      } catch (e) {
        showToast('录入异常: ' + e.message, false);
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-folder-plus"></i> 允许并以新类别创建资产包入库';
      }
    }

    async function confirmSelectExistingCategory() {
      if (!pendingClfData) return;
      const selectVal = document.getElementById('clfSelectExisting').value;
      if (!selectVal) {
        showToast('请选择一个现有类别', false);
        return;
      }
      const [domKey, subKey] = selectVal.split('::');

      const btn = document.getElementById('btnSelectExisting');
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> 归入现有分类中...';

      try {
        const res = await fetch('/api/ingest', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            url: pendingClfData.item_preview.url,
            domain: domKey,
            sub_category: subKey,
            force_confirm: true
          })
        });
        const data = await res.json();
        if (data.success) {
          showToast(`成功归入现有类别 [${data.domain_name} > ${data.sub_category_name}]！`);
          closeClassificationModal();
          document.getElementById('inputUrl').value = '';
          const statusDiv = document.getElementById('ingestStatus');
          statusDiv.className = 'mt-2 text-xs text-emerald-400 block';
          statusDiv.innerText = `成功录入《${data.title}》！归属 [${data.domain_icon || '📁'} ${data.domain_name} > ${data.sub_category_name}]`;
          await loadTaxonomy();
          await loadPackages();
          selectPackage(data.package_id);
        } else {
          throw new Error(data.detail || '归入现有类别失败');
        }
      } catch (e) {
        showToast('归入异常: ' + e.message, false);
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-check"></i> 归入所选现有类别';
      }
    }

    async function handleIngest() {
      const urlInput = document.getElementById('inputUrl');
      const statusDiv = document.getElementById('ingestStatus');
      const btn = document.getElementById('btnIngest');
      const url = urlInput.value.trim();

      if (!url) {
        showToast('请输入采集链接或粘贴内容', false);
        return;
      }

      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> 采集与增量融合中...';
      statusDiv.className = 'mt-2 text-xs text-indigo-400 block';
      statusDiv.innerText = '正在智能路由输入源、清洗正文、提取关键帧与硬件/环境特性...';

      try {
        const domain = document.getElementById('selectDomain').value;
        const subCategory = document.getElementById('selectSubCategory').value;
        const forceReingest = document.getElementById('chkForceReingest')?.checked || false;
        const res = await fetch('/api/ingest', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            url, 
            domain: domain || null,
            sub_category: subCategory || null,
            force_reingest: forceReingest
          })
        });
        const data = await res.json();

        // 若无法精准匹配现有分类表，触发用户交互决策弹窗
        if (data.needs_confirmation) {
          statusDiv.className = 'mt-2 text-xs text-yellow-400 block';
          statusDiv.innerText = '⚠️ 该内容未匹配现有分类表，请在弹窗中确认是否创建新类别或指定现有类别...';
          openClassificationModal(data);
          return;
        }

        if (data.success && data.skipped) {
          statusDiv.className = 'mt-2 text-xs text-amber-300 block';
          statusDiv.innerText = `⏭️ ${data.message || `已收录《${data.title}》于「${data.package_name}」，自动跳过`}`;
          showToast(`已收录于「${data.package_name}」，已自动跳过`);
          urlInput.value = '';
          if (data.package_id) selectPackage(data.package_id);
        } else if (data.success) {
          statusDiv.className = 'mt-2 text-xs text-emerald-400 block';
          if (data.decomposed) {
            statusDiv.innerText = `成功原子化拆解《${data.title}》为 ${data.sub_items_count} 个独立项目实体，并已按领域多路定向归纳至对应资产包！Git: ${data.commit || 'ok'}`;
            showToast(`成功拆解 ${data.sub_items_count} 个技术项目并精准归包！`);
          } else {
            statusDiv.innerText = `成功录入《${data.title}》！归入 [${data.domain_icon || '📁'} ${data.domain_name} > ${data.sub_category_name || '专题'}]，Git: ${data.commit || 'ok'}`;
            showToast(`成功沉淀《${data.title.slice(0, 20)}...》至资产包！`);
          }
          urlInput.value = '';
          await loadTaxonomy();
          await loadPackages();
          selectPackage(data.package_id);
        } else {
          throw new Error(data.detail || '录入失败');
        }
      } catch (e) {
        statusDiv.className = 'mt-2 text-xs text-rose-400 block';
        statusDiv.innerText = '录入异常: ' + e.message;
        showToast('采集失败: ' + e.message, false);
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-download"></i> 抓取并增量归包';
      }
    }

    // 6. 删除资产包
    async function deletePackage(event, pkgId, pkgName) {
      if (event) event.stopPropagation();
      if (!confirm(`确定要彻底删除知识资产包「${pkgName}」及其全部离线文件吗？此操作无法撤销！`)) {
        return;
      }

      try {
        const res = await fetch(`/api/packages/${pkgId}`, {method: 'DELETE'});
        const data = await res.json();
        if (data.success) {
          showToast(`已彻底删除资产包: ${pkgName}`);
          if (activePackageId === pkgId) activePackageId = null;
          await loadTaxonomy();
          await loadPackages();
        } else {
          showToast('删除失败: ' + (data.detail || '未知错误'), false);
        }
      } catch (e) {
        showToast('删除异常: ' + e.message, false);
      }
    }

    // 7. 删除单篇源资料并重新增量合成
    async function deleteSource(pkgId, sourceFile) {
      if (!confirm(`确定要从此资产包中删除资料「${sourceFile}」吗？系统将自动重新合成对比矩阵！`)) {
        return;
      }

      try {
        const res = await fetch(`/api/packages/${pkgId}/sources?file=${encodeURIComponent(sourceFile)}`, {method: 'DELETE'});
        const data = await res.json();
        if (data.success) {
          showToast('资料已删除，知识图谱已重新增量合成！');
          selectPackage(pkgId);
          loadTaxonomy();
        } else {
          showToast('删除失败: ' + (data.detail || '未知错误'), false);
        }
      } catch (e) {
        showToast('删除异常: ' + e.message, false);
      }
    }

    // 判断是否为视频类资源
    function isVideoSource(s) {
      if (!s || !s.url) return false;
      const u = s.url.toLowerCase();
      const t = (s.type || '').toLowerCase();
      return t.includes('video') || t.includes('channel') || u.includes('bilibili.com') || u.includes('b23.tv') || u.includes('youtube.com') || u.includes('youtu.be') || u.includes('sph') || u.includes('weixin.qq.com/video');
    }

    // 播放视频 (免流内嵌播放器)
    async function playVideo(url, encodedTitle) {
      const modal = document.getElementById('videoModal');
      const titleEl = document.getElementById('videoModalTitle');
      const playerContainer = document.getElementById('videoPlayerContainer');
      const title = decodeURIComponent(encodedTitle || '');
      titleEl.innerText = title;
      modal.classList.remove('hidden');

      let resolvedUrl = url || '';
      if (resolvedUrl.includes('b23.tv') && !/BV[a-zA-Z0-9]+/i.test(resolvedUrl)) {
        playerContainer.innerHTML = '<div class="text-center py-12 text-gray-400 text-xs"><i class="fa-solid fa-spinner animate-spin text-xl mb-2 block"></i> 正在解析 B站 短链接...</div>';
        try {
          const r = await fetch(`/api/resolve_video_url?url=${encodeURIComponent(resolvedUrl)}`);
          const rd = await r.json();
          if (rd && rd.resolved_url) resolvedUrl = rd.resolved_url;
        } catch (e) {}
      }

      // B站原生 HTML5 代理直连播放器 (绕过外链 iframe 412 拦截 + 支持章节定位 + 零本地视频存储)
      if (resolvedUrl.includes('bilibili.com') || resolvedUrl.includes('b23.tv')) {
        const match = resolvedUrl.match(/(BV[a-zA-Z0-9]+)/i);
        const bvid = match ? match[1] : '';
        if (bvid) {
          let pageNum = '1';
          let tSec = 0;
          try {
            const uObj = new URL(resolvedUrl);
            pageNum = uObj.searchParams.get('p') || uObj.searchParams.get('page') || '1';
            const rawT = parseInt(uObj.searchParams.get('t') || '0', 10);
            if (!isNaN(rawT) && rawT > 0) tSec = rawT;
          } catch (e) {}
          const tBadge = tSec > 0 ? `<span class="text-[11px] text-amber-300 font-mono ml-2">⏱ 章节定位 ${Math.floor(tSec/60)}:${String(tSec%60).padStart(2,'0')}</span>` : '';
          const streamSrc = `/api/bilibili/stream?bvid=${encodeURIComponent(bvid)}&p=${encodeURIComponent(pageNum)}`;

          playerContainer.innerHTML = `
            <div class="w-full flex flex-col items-center">
              <div id="biliVideoWrapper" class="w-full aspect-video bg-black rounded-xl overflow-hidden border border-gray-800 shadow-2xl relative flex items-center justify-center">
                <video id="biliNativeVideo"
                  src="${streamSrc}"
                  controls
                  autoplay
                  playsinline
                  preload="metadata"
                  class="w-full h-full bg-black object-contain"></video>
              </div>
              <div class="w-full flex flex-wrap justify-between items-center gap-2 text-xs text-gray-400 mt-3 px-1">
                <span class="flex items-center gap-1.5">
                  <i class="fa-brands fa-bilibili text-pink-400"></i>
                  B站高清本地代理直连播放器 (零本地视频存储)${tBadge}
                </span>
                <a href="${resolvedUrl}" target="_blank" rel="noopener noreferrer" class="hover:text-white text-indigo-400 flex items-center gap-1">
                  在 B站 原站打开 <i class="fa-solid fa-arrow-up-right-from-square text-[10px]"></i>
                </a>
              </div>
            </div>
          `;

          const videoEl = document.getElementById('biliNativeVideo');
          if (videoEl) {
            if (tSec > 0) {
              videoEl.addEventListener('loadedmetadata', () => {
                try {
                  if (videoEl.duration && tSec < videoEl.duration) {
                    videoEl.currentTime = tSec;
                  }
                } catch (e) {}
              }, { once: true });
            }
            videoEl.addEventListener('error', () => {
              const wrapper = document.getElementById('biliVideoWrapper');
              if (wrapper) {
                wrapper.innerHTML = `
                  <div class="p-6 text-center space-y-3">
                    <div class="text-amber-400 text-sm font-semibold"><i class="fa-solid fa-triangle-exclamation mr-1"></i> B站视频流加载受限或暂不可用</div>
                    <p class="text-xs text-gray-400">该视频可能仅限原站登录观看，点击下方按钮可直接在 B站 原站播放：</p>
                    <a href="${resolvedUrl}" target="_blank" rel="noopener noreferrer" class="btn-gradient px-5 py-2 rounded-xl text-xs font-semibold text-white inline-flex items-center gap-1.5 shadow">
                      <i class="fa-solid fa-arrow-up-right-from-square"></i> 在 B站 原站打开播放
                    </a>
                  </div>
                `;
              }
            }, { once: true });
          }
          return;
        }
      }

      // YouTube 播放器
      if (url.includes('youtube.com') || url.includes('youtu.be')) {
        let ytid = '';
        const m = url.match(/(?:v=|\/embed\/|\/watch\?v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/);
        if (m) ytid = m[1];
        if (ytid) {
          playerContainer.innerHTML = `
            <div class="w-full h-full flex flex-col items-center">
              <div class="w-full aspect-video bg-black rounded-xl overflow-hidden border border-gray-800 shadow-2xl">
                <iframe src="https://www.youtube.com/embed/${ytid}?autoplay=1" 
                  allowfullscreen="allowfullscreen" width="100%" height="100%" frameborder="0"></iframe>
              </div>
              <div class="w-full flex justify-between items-center text-xs text-gray-400 mt-3 px-1">
                <span class="flex items-center gap-1.5"><i class="fa-brands fa-youtube text-red-500"></i> YouTube 高清播放器</span>
                <a href="${url}" target="_blank" class="hover:text-white text-indigo-400 flex items-center gap-1">在 YouTube 原站打开 <i class="fa-solid fa-arrow-up-right-from-square text-[10px]"></i></a>
              </div>
            </div>
          `;
          return;
        }
      }

      // 微信视频号或通用视频页面
      playerContainer.innerHTML = `
        <div class="p-8 text-center bg-gray-950/80 rounded-2xl border border-gray-800 max-w-lg w-full">
          <div class="w-16 h-16 rounded-full bg-rose-950 text-rose-400 border border-rose-800/60 flex items-center justify-center mx-auto mb-4 text-2xl shadow-lg">
            <i class="fa-solid fa-play"></i>
          </div>
          <h4 class="text-sm font-bold text-white mb-2">${title}</h4>
          <p class="text-xs text-gray-400 mb-6 leading-relaxed">该视频来自微信视频号或受保护视频流平台。点击下方按钮即可一键跳转至原视频页面进行全屏、原画质流畅播放：</p>
          <a href="${url}" target="_blank" class="btn-gradient px-6 py-2.5 rounded-xl text-xs font-bold text-white inline-flex items-center gap-2 shadow-lg hover:opacity-95 transition">
            <i class="fa-solid fa-arrow-up-right-from-square"></i> 打开原平台播放原画质完整视频
          </a>
        </div>
      `;
    }

    function closeVideoModal() {
      const container = document.getElementById('videoPlayerContainer');
      const vids = container ? container.querySelectorAll('video') : [];
      vids.forEach(v => {
        try {
          v.pause();
          v.removeAttribute('src');
          v.load();
        } catch (e) {}
      });
      document.getElementById('videoModal').classList.add('hidden');
      if (container) container.innerHTML = '';
    }

    // 关键帧放大检视
    function viewImageLightbox(src) {
      const modal = document.getElementById('lightboxModal');
      const img = document.getElementById('lightboxImg');
      const caption = document.getElementById('lightboxCaption');
      img.src = src;
      caption.innerText = src.split('/').pop();
      modal.classList.remove('hidden');
    }

    function closeLightboxModal() {
      document.getElementById('lightboxModal').classList.add('hidden');
    }

    // 8. 本地脱机阅读器
    async function openLocalReader(pkgId, file, encodedTitle, originalUrl = '') {
      const modal = document.getElementById('readerModal');
      const modalTitle = document.getElementById('modalTitle');
      const modalPath = document.getElementById('modalPath');
      const modalBody = document.getElementById('modalBody');

      modalTitle.innerText = decodeURIComponent(encodedTitle);
      modalPath.innerText = `${pkgId}/${file}`;
      modalBody.innerHTML = '<div class="text-center py-20 text-gray-400"><i class="fa-solid fa-spinner animate-spin text-2xl mb-2 block"></i> 正在从本地磁盘读取 100% 脱机存档文件...</div>';
      modal.classList.remove('hidden');

      try {
        const res = await fetch(`/api/source_content/${pkgId}?file=${encodeURIComponent(file)}`);
        const data = await res.json();
        let content = data.content;

        let topVideoHtml = '';
        if (originalUrl && isVideoSource({url: originalUrl})) {
          topVideoHtml = `
            <div class="bg-rose-950/40 border border-rose-800/60 p-3 rounded-xl flex justify-between items-center mb-4">
              <span class="text-xs text-rose-300 flex items-center gap-2">
                <i class="fa-solid fa-circle-play text-sm"></i> 关联在线视频源，支持原画质流畅播放
              </span>
              <button onclick="playVideo('${originalUrl}', '${encodedTitle}')" class="px-3 py-1 bg-rose-600 hover:bg-rose-500 text-white rounded-lg text-xs font-semibold flex items-center gap-1.5 shadow">
                <i class="fa-solid fa-play"></i> 立即内嵌播放视频
              </button>
            </div>
          `;
        }

        let fmHtml = '';
        if (content.startsWith('---')) {
          const parts = content.split('---', 3);
          if (parts.length >= 3) {
            content = parts[2];
            const escFm = parts[1].trim().replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            fmHtml = `
              <details class="mb-4 bg-black/50 border border-gray-800 rounded-xl px-4 py-2.5 text-xs">
                <summary class="cursor-pointer text-indigo-400 font-bold select-none">
                  <i class="fa-solid fa-fingerprint mr-1"></i> 查看本地脱机归档元数据 (YAML Frontmatter)
                </summary>
                <pre class="mt-2 text-emerald-400 whitespace-pre-wrap font-mono text-[11px] overflow-x-auto">${escFm}</pre>
              </details>
            `;
          }
        }

        // 统一本地离线配图路径转换
        content = content.replace(/\(assets\//g, `(/packages/${pkgId}/assets/`);
        content = content.replace(/\(keyframes\//g, `(/packages/${pkgId}/keyframes/`);

        let parsedHtml = marked.parse(content);
        // 为所有图片增加防盗链、懒加载与点击放大属性
        parsedHtml = parsedHtml.replace(
          /<img /g,
          '<img referrerpolicy="no-referrer" loading="lazy" onclick="viewImageLightbox(this.src)" class="rounded-xl max-h-[70vh] mx-auto my-4 cursor-zoom-in border border-gray-800/80 shadow-lg" '
        );

        modalBody.innerHTML = topVideoHtml + fmHtml + (content.trim() ? `<div class="prose-clean text-sm md:text-[15px] leading-7 space-y-4">${parsedHtml}</div>` : `<div class="p-6 text-center text-gray-400 bg-gray-950/60 rounded-xl border border-gray-800"><i class="fa-solid fa-file-circle-exclamation text-yellow-500 text-xl mb-2 block"></i>当前资料暂无正文内容，已保留上方元数据与来源链接。</div>`);
      } catch (e) {
        modalBody.innerHTML = `<div class="text-rose-400 p-4">加载本地脱机文件失败: ${e.message}</div>`;
      }
    }

    function closeReaderModal() {
      document.getElementById('readerModal').classList.add('hidden');
    }

    // 9. 一键派发给 Agent
    async function exportToAgent(pkgId, target) {
      const labelMap = {
        cursor: 'Cursor',
        codex: 'Codex',
        hermes: 'Hermes',
        antigravity: 'Antigravity',
        qoder: 'Qoder',
      };
      try {
        const res = await fetch(`/api/export/${pkgId}?target=${target}`);
        const data = await res.json();
        if (!res.ok || !data.content) {
          throw new Error(data.detail || '生成导出内容失败');
        }
        let copied = false;
        try {
          const cpRes = await fetch('/api/copy', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({text: data.content})
          });
          const cpData = await cpRes.json();
          copied = !!cpData.success;
        } catch (e) {}
        if (!copied && navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(data.content);
        }
        const label = labelMap[target] || target.toUpperCase();
        showToast(`已生成并复制专用于 ${label} 的知识上下文！直接在项目中粘贴即可。`);
      } catch (e) {
        showToast('导出失败: ' + e, false);
      }
    }

    // 10. 读取剪贴板
    async function readFromClip() {
      try {
        const res = await fetch('/api/clipboard');
        const data = await res.json();
        if (data.text) {
          document.getElementById('inputUrl').value = data.text;
          showToast('已从 macOS 剪贴板自动填入');
        } else {
          showToast('剪贴板中无内容', false);
        }
      } catch (e) {
        console.error(e);
      }
    }

    // --- 拖拽调整资产包从属板块 (HTML5 Drag & Drop) ---
    let draggedPkgId = null;
    let draggedPkgName = null;

    function handlePkgDragStart(e, pkgId, pkgName, domain, sub) {
      draggedPkgId = pkgId;
      draggedPkgName = pkgName;
      e.dataTransfer.setData('text/plain', pkgId);
      e.dataTransfer.effectAllowed = 'move';
      const card = document.getElementById(`pkg-card-${pkgId}`);
      if (card) {
        card.classList.add('opacity-40', 'border-indigo-400', 'border-dashed');
      }
    }

    function handlePkgDragEnd(e) {
      const cards = document.querySelectorAll('.active-pkg-card, .glass-card');
      cards.forEach(c => c.classList.remove('opacity-40', 'border-indigo-400', 'border-dashed'));
      document.querySelectorAll('[id^="drop-target-"]').forEach(el => {
        el.classList.remove('bg-indigo-900/60', 'ring-2', 'ring-indigo-400', 'text-white');
      });
    }

    function handleCategoryDragOver(e, el) {
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = 'move';
      el.classList.add('bg-indigo-900/60', 'ring-2', 'ring-indigo-400', 'text-white');
    }

    function handleCategoryDragLeave(e, el) {
      e.preventDefault();
      e.stopPropagation();
      el.classList.remove('bg-indigo-900/60', 'ring-2', 'ring-indigo-400', 'text-white');
    }

    async function handleCategoryDrop(e, domKey, subKey, domName, subName) {
      e.preventDefault();
      e.stopPropagation();
      const el = e.currentTarget;
      el.classList.remove('bg-indigo-900/60', 'ring-2', 'ring-indigo-400', 'text-white');
      const pkgId = e.dataTransfer.getData('text/plain') || draggedPkgId;
      if (!pkgId) return;

      try {
        const res = await fetch(`/api/packages/${pkgId}/move`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ domain: domKey, sub_category: subKey || null })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`已成功将【${draggedPkgName || pkgId}】拖拽移动至【${domName}${subName ? ' > ' + subName : ''}】！`);
          await loadTaxonomy();
          await loadPackages();
          if (activePackageId === pkgId) {
            selectPackage(pkgId);
          }
        } else {
          showToast('调整板块失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('调整板块出错: ' + err.message, false);
      }
    }

    // --- 11. 重命名资产包 ---
    function openRenamePackageModal(e, pkgId, name, desc = '') {
      if (e) e.stopPropagation();
      document.getElementById('renamePkgId').value = pkgId;
      document.getElementById('renamePkgNameInput').value = name;
      document.getElementById('renamePkgDescInput').value = desc;
      document.getElementById('renamePackageModal').classList.remove('hidden');
      document.getElementById('renamePkgNameInput').focus();
    }

    function closeRenamePackageModal() {
      document.getElementById('renamePackageModal').classList.add('hidden');
    }

    async function submitRenamePackage() {
      const pkgId = document.getElementById('renamePkgId').value;
      const name = document.getElementById('renamePkgNameInput').value.trim();
      const desc = document.getElementById('renamePkgDescInput').value.trim();
      if (!name) {
        alert('请输入资产包名称');
        return;
      }
      try {
        const res = await fetch(`/api/packages/${pkgId}/rename`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ name, description: desc })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`资产包已成功重命名为「${name}」！`);
          closeRenamePackageModal();
          await loadPackages();
          if (activePackageId === pkgId) {
            selectPackage(pkgId);
          }
        } else {
          showToast('重命名失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('重命名请求错误: ' + err.message, false);
      }
    }

    // --- 12. 调整资产包从属板块 (弹窗选择) ---
    function openMovePackageModal(e, pkgId, name, currentDom, currentSub) {
      if (e) e.stopPropagation();
      document.getElementById('movePkgId').value = pkgId;
      document.getElementById('movePkgNameLabel').innerText = name;
      
      const domSelect = document.getElementById('movePkgDomainSelect');
      domSelect.innerHTML = '';
      if (taxonomyData && taxonomyData.domains) {
        for (const [dk, dv] of Object.entries(taxonomyData.domains)) {
          const opt = document.createElement('option');
          opt.value = dk;
          opt.innerText = `${dv.icon || '📁'} ${dv.name}`;
          if (dk === currentDom) opt.selected = true;
          domSelect.appendChild(opt);
        }
      }
      handleMoveDomainChange(currentSub);
      document.getElementById('movePackageModal').classList.remove('hidden');
    }

    function handleMoveDomainChange(selectedSub = null) {
      const dom = document.getElementById('movePkgDomainSelect').value;
      const subSelect = document.getElementById('movePkgSubSelect');
      subSelect.innerHTML = '';
      if (!dom || !taxonomyData || !taxonomyData.domains[dom]) return;
      const subs = taxonomyData.domains[dom].sub_categories || {};
      for (const [sk, sv] of Object.entries(subs)) {
        const opt = document.createElement('option');
        opt.value = sk;
        opt.innerText = `${sv.icon || '📌'} ${sv.name}`;
        if (selectedSub && sk === selectedSub) opt.selected = true;
        subSelect.appendChild(opt);
      }
    }

    function closeMovePackageModal() {
      document.getElementById('movePackageModal').classList.add('hidden');
    }

    async function submitMovePackage() {
      const pkgId = document.getElementById('movePkgId').value;
      const domain = document.getElementById('movePkgDomainSelect').value;
      const sub = document.getElementById('movePkgSubSelect').value;
      try {
        const res = await fetch(`/api/packages/${pkgId}/move`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ domain, sub_category: sub })
        });
        const result = await res.json();
        if (res.ok) {
          showToast('资产包板块归属已成功更新！');
          closeMovePackageModal();
          await loadTaxonomy();
          await loadPackages();
          if (activePackageId === pkgId) {
            selectPackage(pkgId);
          }
        } else {
          showToast('调整归属失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('调整归属出错: ' + err.message, false);
      }
    }

    // --- 13. 重命名单篇文献资料 ---
    function openRenameSourceModal(pkgId, file, title) {
      document.getElementById('renameSourcePkgId').value = pkgId;
      document.getElementById('renameSourceFile').value = file;
      document.getElementById('renameSourceTitleInput').value = title;
      document.getElementById('renameSourceModal').classList.remove('hidden');
      document.getElementById('renameSourceTitleInput').focus();
    }

    function closeRenameSourceModal() {
      document.getElementById('renameSourceModal').classList.add('hidden');
    }

    async function submitRenameSource() {
      const pkgId = document.getElementById('renameSourcePkgId').value;
      const file = document.getElementById('renameSourceFile').value;
      const new_title = document.getElementById('renameSourceTitleInput').value.trim();
      if (!new_title) {
        alert('请输入资料标题');
        return;
      }
      try {
        const res = await fetch(`/api/packages/${pkgId}/sources/rename`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ file, new_title })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`文献标题已更新为「${new_title}」！`);
          closeRenameSourceModal();
          selectPackage(pkgId);
        } else {
          showToast('重命名失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('重命名出错: ' + err.message, false);
      }
    }

    // --- 14. 迁移单篇资料到其他资产包 ---
    async function openMoveSourceModal(pkgId, file, title) {
      document.getElementById('moveSourceFromPkgId').value = pkgId;
      document.getElementById('moveSourceFile').value = file;
      document.getElementById('moveSourceTitleLabel').innerText = title;

      const targetSelect = document.getElementById('moveSourceTargetPkgSelect');
      targetSelect.innerHTML = '<option value="">正在加载目标资产包...</option>';
      document.getElementById('moveSourceModal').classList.remove('hidden');

      try {
        const res = await fetch('/api/packages');
        const data = await res.json();
        targetSelect.innerHTML = '';
        (data.packages || []).forEach(p => {
          if (p.id !== pkgId) {
            const opt = document.createElement('option');
            opt.value = p.id;
            opt.innerText = `${p.domain_icon || '📁'} [${p.domain_name}] ${p.name}`;
            targetSelect.appendChild(opt);
          }
        });
        if (targetSelect.options.length === 0) {
          targetSelect.innerHTML = '<option value="">无其他资产包可选</option>';
        }
      } catch (e) {
        targetSelect.innerHTML = '<option value="">加载资产包列表失败</option>';
      }
    }

    function closeMoveSourceModal() {
      document.getElementById('moveSourceModal').classList.add('hidden');
    }

    async function submitMoveSource() {
      const fromPkgId = document.getElementById('moveSourceFromPkgId').value;
      const file = document.getElementById('moveSourceFile').value;
      const targetPkgId = document.getElementById('moveSourceTargetPkgSelect').value;
      if (!targetPkgId) {
        alert('请选择目标资产包');
        return;
      }
      try {
        const res = await fetch(`/api/packages/${fromPkgId}/sources/move`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ file, target_package_id: targetPkgId })
        });
        const result = await res.json();
        if (res.ok) {
          showToast('文献已成功迁移至目标资产包并完成知识矩阵重构！');
          closeMoveSourceModal();
          await loadTaxonomy();
          await loadPackages();
          selectPackage(fromPkgId);
        } else {
          showToast('迁移文献失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('迁移文献出错: ' + err.message, false);
      }
    }

    // --- 15. 重命名知识板块分类 ---
    function openRenameCategoryModal(e, domKey, subKey, currentName, currentIcon) {
      if (e) e.stopPropagation();
      document.getElementById('renameCatDomainKey').value = domKey;
      document.getElementById('renameCatSubKey').value = subKey || '';
      document.getElementById('renameCatNameInput').value = currentName;
      document.getElementById('renameCatIconInput').value = currentIcon || '📁';
      document.getElementById('renameCategoryModal').classList.remove('hidden');
      document.getElementById('renameCatNameInput').focus();
    }

    function closeRenameCategoryModal() {
      document.getElementById('renameCategoryModal').classList.add('hidden');
    }

    async function submitRenameCategory() {
      const domain_key = document.getElementById('renameCatDomainKey').value;
      const sub_key = document.getElementById('renameCatSubKey').value || null;
      const new_name = document.getElementById('renameCatNameInput').value.trim();
      const new_icon = document.getElementById('renameCatIconInput').value.trim();
      if (!new_name) {
        alert('请输入分类名称');
        return;
      }
      try {
        const res = await fetch('/api/taxonomy/rename', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ domain_key, sub_key, new_name, new_icon })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`板块已重命名为「${new_icon} ${new_name}」！`);
          closeRenameCategoryModal();
          await loadTaxonomy();
          await loadPackages();
        } else {
          showToast('重命名分类失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('重命名分类出错: ' + err.message, false);
      }
    }

    // --- 16. 新建独立子项目 / 资产包 ---
    function openCreatePackageModal() {
      const domSelect = document.getElementById('createPkgDomainSelect');
      domSelect.innerHTML = '';
      if (taxonomyData && taxonomyData.domains) {
        for (const [domKey, domInfo] of Object.entries(taxonomyData.domains)) {
          const opt = document.createElement('option');
          opt.value = domKey;
          opt.innerText = `${domInfo.icon || '📁'} ${domInfo.name}`;
          domSelect.appendChild(opt);
        }
      }
      if (currentDomain !== 'all') {
        domSelect.value = currentDomain;
      }
      handleCreatePkgDomainChange();
      if (currentSubCategory !== 'all') {
        document.getElementById('createPkgSubSelect').value = currentSubCategory;
      }
      document.getElementById('createPkgNameInput').value = '';
      document.getElementById('createPkgDescInput').value = '';
      document.getElementById('createPackageModal').classList.remove('hidden');
      document.getElementById('createPkgNameInput').focus();
    }

    function closeCreatePackageModal() {
      document.getElementById('createPackageModal').classList.add('hidden');
    }

    function handleCreatePkgDomainChange() {
      const domKey = document.getElementById('createPkgDomainSelect').value;
      const subSelect = document.getElementById('createPkgSubSelect');
      subSelect.innerHTML = '';
      if (!taxonomyData || !taxonomyData.domains[domKey]) return;
      const subCats = taxonomyData.domains[domKey].sub_categories || {};
      for (const [subKey, subInfo] of Object.entries(subCats)) {
        const opt = document.createElement('option');
        opt.value = subKey;
        opt.innerText = `${subInfo.icon || '📌'} ${subInfo.name}`;
        subSelect.appendChild(opt);
      }
    }

    async function submitCreatePackage() {
      const name = document.getElementById('createPkgNameInput').value.trim();
      const description = document.getElementById('createPkgDescInput').value.trim();
      const domain = document.getElementById('createPkgDomainSelect').value;
      const sub_category = document.getElementById('createPkgSubSelect').value;
      if (!name) {
        alert('请输入子项目/资产包名称');
        return;
      }
      try {
        const res = await fetch('/api/packages/create', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ name, description, domain, sub_category })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`独立资产包「${name}」已创建！`);
          closeCreatePackageModal();
          await loadTaxonomy();
          await loadPackages();
          if (result.package_id) selectPackage(result.package_id);
        } else {
          showToast('创建资产包失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('创建资产包出错: ' + err.message, false);
      }
    }

    // --- 17. 拆解单篇文献为独立子项目 ---
    function openSplitSourceModal(fromPkgId, file, title, currentDom, currentSub) {
      document.getElementById('splitSourceFromPkgId').value = fromPkgId;
      document.getElementById('splitSourceFile').value = file;
      document.getElementById('splitSourceCurrentTitleLabel').innerText = title;

      // 智能提取推荐的项目包名称
      let cleanTitle = title.replace(/^(用|把|基于|让)\s*/, '');
      const parts = cleanTitle.split(/[：:—\-|，,]/);
      let suggestedName = (parts[0] || title).trim();
      if (suggestedName.length > 25) suggestedName = suggestedName.slice(0, 20);

      document.getElementById('splitPkgNameInput').value = suggestedName;
      document.getElementById('splitPkgDescInput').value = `围绕「${suggestedName}」的独立深度知识资产沉淀与工程实践`;

      const domSelect = document.getElementById('splitDomainSelect');
      domSelect.innerHTML = '';
      if (taxonomyData && taxonomyData.domains) {
        for (const [domKey, domInfo] of Object.entries(taxonomyData.domains)) {
          const opt = document.createElement('option');
          opt.value = domKey;
          opt.innerText = `${domInfo.icon || '📁'} ${domInfo.name}`;
          domSelect.appendChild(opt);
        }
      }
      if (currentDom && taxonomyData.domains[currentDom]) {
        domSelect.value = currentDom;
      }
      handleSplitDomainChange();
      if (currentSub) {
        document.getElementById('splitSubSelect').value = currentSub;
      }

      document.getElementById('splitSourceModal').classList.remove('hidden');
      document.getElementById('splitPkgNameInput').focus();
    }

    function closeSplitSourceModal() {
      document.getElementById('splitSourceModal').classList.add('hidden');
    }

    function handleSplitDomainChange() {
      const domKey = document.getElementById('splitDomainSelect').value;
      const subSelect = document.getElementById('splitSubSelect');
      subSelect.innerHTML = '';
      if (!taxonomyData || !taxonomyData.domains[domKey]) return;
      const subCats = taxonomyData.domains[domKey].sub_categories || {};
      for (const [subKey, subInfo] of Object.entries(subCats)) {
        const opt = document.createElement('option');
        opt.value = subKey;
        opt.innerText = `${subInfo.icon || '📌'} ${subInfo.name}`;
        subSelect.appendChild(opt);
      }
    }

    async function submitSplitSource() {
      const package_id = document.getElementById('splitSourceFromPkgId').value;
      const file = document.getElementById('splitSourceFile').value;
      const new_name = document.getElementById('splitPkgNameInput').value.trim();
      const new_description = document.getElementById('splitPkgDescInput').value.trim();
      const domain = document.getElementById('splitDomainSelect').value;
      const sub_category = document.getElementById('splitSubSelect').value;

      if (!new_name) {
        alert('请输入新子项目名称');
        return;
      }

      try {
        const res = await fetch(`/api/packages/${package_id}/sources/split_to_new`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ file, new_name, new_description, domain, sub_category })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`已成功拆解并创建独立子项目「${new_name}」！`);
          closeSplitSourceModal();
          await loadTaxonomy();
          await loadPackages();
          if (result.new_package_id) selectPackage(result.new_package_id);
        } else {
          showToast('拆解失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('拆解出错: ' + err.message, false);
      }
    }

    // --- 18. 升级资产包为二级子板块 ---
    function openPromotePackageModal(e, pkgId, pkgName, domKey) {
      if (e) e.stopPropagation();
      document.getElementById('promotePkgId').value = pkgId;
      document.getElementById('promotePkgNameLabel').innerText = pkgName;
      document.getElementById('promotePkgDomainKey').value = domKey;

      const domName = (taxonomyData && taxonomyData.domains[domKey]) ? taxonomyData.domains[domKey].name : domKey;
      document.getElementById('promotePkgDomainLabel').innerText = domName;

      // 提取建议的新板块名称
      let clean = pkgName.split(/[（(]/)[0].trim();
      document.getElementById('promoteSubNameInput').value = clean;
      document.getElementById('promoteSubIconInput').value = '🎬';

      document.getElementById('promotePackageModal').classList.remove('hidden');
      document.getElementById('promoteSubNameInput').focus();
    }

    function closePromotePackageModal() {
      document.getElementById('promotePackageModal').classList.add('hidden');
    }

    async function submitPromotePackage() {
      const package_id = document.getElementById('promotePkgId').value;
      const domain_key = document.getElementById('promotePkgDomainKey').value;
      const new_sub_name = document.getElementById('promoteSubNameInput').value.trim();
      const new_sub_icon = document.getElementById('promoteSubIconInput').value.trim() || '📌';

      if (!new_sub_name) {
        alert('请输入新二级板块名称');
        return;
      }

      try {
        const res = await fetch(`/api/packages/${package_id}/promote_to_subcategory`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ new_sub_name, new_sub_icon, domain_key })
        });
        const result = await res.json();
        if (res.ok) {
          showToast(`资产包已成功升级为二级子板块「${new_sub_icon} ${new_sub_name}」！`);
          closePromotePackageModal();
          await loadTaxonomy();
          await loadPackages();
          selectPackage(package_id);
        } else {
          showToast('升级失败: ' + (result.detail || result.message), false);
        }
      } catch (err) {
        showToast('升级出错: ' + err.message, false);
      }
    }

    // --- 19. 微信收藏夹自动连接与智能结构化中枢 ---
    let wechatSyncState = null;
    let lastSyncedCount = null;
    let wechatPollTimer = null;

    function scheduleWechatPoll(isQueueActive) {
      if (wechatPollTimer) clearTimeout(wechatPollTimer);
      const modalOpen = !document.getElementById('wechatSyncModal').classList.contains('hidden');
      const delay = (isQueueActive || modalOpen) ? 3000 : 10000;
      wechatPollTimer = setTimeout(loadWechatSyncStatus, delay);
    }

    async function openWechatSyncModal() {
      document.getElementById('wechatSyncModal').classList.remove('hidden');
      await loadWechatSyncStatus();
    }

    function closeWechatSyncModal() {
      document.getElementById('wechatSyncModal').classList.add('hidden');
    }

    async function loadWechatSyncStatus() {
      let isQueueActive = false;
      try {
        const res = await fetch('/api/wechat/status');
        const data = await res.json();
        wechatSyncState = data;

        const queueSize = data.queue_size || 0;
        const hasCurrent = !!data.current_processing;
        isQueueActive = queueSize > 0 || hasCurrent;
        const remainTotal = queueSize + (hasCurrent ? 1 : 0);

        // 若总同步数增长，自动刷新分类与资产包列表
        const newTotal = data.total_synced || 0;
        if (lastSyncedCount !== null && newTotal > lastSyncedCount) {
          showToast('后台队列已自动结构化新知识，列表已刷新！');
          loadTaxonomy();
          loadPackages();
        }
        lastSyncedCount = newTotal;

        // 更新顶部导航胶囊
        const navBtn = document.getElementById('wechatSyncNavBtn');
        const dot = document.getElementById('wechatSyncStatusDot');
        const text = document.getElementById('wechatSyncStatusText');
        if (isQueueActive) {
          navBtn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-indigo-700/80 bg-indigo-950/70 text-indigo-200 hover:bg-indigo-900/70 transition shadow cursor-pointer';
          dot.className = 'w-2 h-2 rounded-full bg-indigo-400 animate-ping';
          text.innerText = `入库中 (剩余 ${remainTotal})`;
        } else if (data.is_running) {
          navBtn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-emerald-800/80 bg-emerald-950/60 text-emerald-300 hover:bg-emerald-900/70 transition shadow cursor-pointer';
          dot.className = 'w-2 h-2 rounded-full bg-emerald-400 animate-pulse';
          text.innerText = '微信收藏同步中';
        } else {
          navBtn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900 text-gray-400 hover:bg-gray-800 transition shadow cursor-pointer';
          dot.className = 'w-2 h-2 rounded-full bg-gray-500';
          text.innerText = '微信收藏已暂停';
        }

        // 更新弹窗内实时队列横幅
        const queueBanner = document.getElementById('wechatQueueBanner');
        if (isQueueActive) {
          queueBanner.classList.remove('hidden');
          document.getElementById('wechatQueueCurrentText').innerText = data.current_processing
            ? `正在结构化: ${data.current_processing}`
            : `等待处理下一条 (${(data.pending_urls || [])[0] || ''})`;
          document.getElementById('wechatQueueRemainBadge').innerText = `剩余 ${remainTotal}`;
        } else {
          queueBanner.classList.add('hidden');
        }

        // 更新弹窗内状态
        const modalBadge = document.getElementById('modalWechatStatusBadge');
        const btnDaemon = document.getElementById('btnToggleDaemon');
        if (data.is_running) {
          modalBadge.className = 'text-[10px] px-2 py-0.5 rounded-full font-mono bg-emerald-950 text-emerald-400 border border-emerald-800';
          modalBadge.innerText = isQueueActive ? `运行中 · 队列 ${remainTotal}` : '运行中';
          btnDaemon.className = 'px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-rose-900/80 hover:bg-rose-800 text-rose-200 border border-rose-700/80 shadow transition flex items-center gap-1.5';
          btnDaemon.innerHTML = '<i class="fa-solid fa-pause"></i> <span>暂停自动同步</span>';
        } else {
          modalBadge.className = 'text-[10px] px-2 py-0.5 rounded-full font-mono bg-gray-800 text-gray-400 border border-gray-700';
          modalBadge.innerText = '已暂停';
          btnDaemon.className = 'px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white shadow transition flex items-center gap-1.5';
          btnDaemon.innerHTML = '<i class="fa-solid fa-play"></i> <span>开启自动同步</span>';
        }

        document.getElementById('checkSyncClipboard').checked = !!data.watch_clipboard;
        document.getElementById('checkSyncInbox').checked = !!data.watch_inbox;
        document.getElementById('checkSyncSound').checked = data.sound_feedback !== false;
        document.getElementById('statTotalSynced').innerText = newTotal;
        document.getElementById('labelInboxPath').innerText = '📁 ' + (data.inbox_path || 'wechat_favorites_inbox');

        // 渲染失败/异常横幅
        const errorBanner = document.getElementById('wechatErrorBanner');
        const errorList = data.recent_errors || [];
        if (errorList.length > 0) {
          errorBanner.classList.remove('hidden');
          document.getElementById('wechatErrorCount').innerText = errorList.length;
          const esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
          document.getElementById('wechatErrorList').innerHTML = errorList.map(err => `
            <div class="bg-black/30 px-2.5 py-1.5 rounded border border-rose-900/60 flex flex-col gap-0.5">
              <div class="text-rose-200 truncate">${esc(err.url)}</div>
              <div class="text-rose-400/90 text-[10px] truncate">${esc(err.error)} · ${esc(err.failed_at)}</div>
            </div>
          `).join('');
        } else {
          errorBanner.classList.add('hidden');
        }

        // 渲染历史列表
        const histContainer = document.getElementById('wechatHistoryContainer');
        const historyList = data.recent_history || [];
        if (historyList.length === 0) {
          histContainer.innerHTML = '<div class="text-center py-8 text-gray-500 text-xs">暂无同步记录，在微信或浏览器连续「复制链接」即可自动响声入队</div>';
        } else {
          histContainer.innerHTML = historyList.map(h => `
            <div class="p-3 flex flex-col md:flex-row md:justify-between md:items-center gap-2 hover:bg-gray-900/60 transition text-xs">
              <div class="space-y-1">
                <div class="flex items-center gap-2">
                  <span class="text-emerald-400 font-bold leading-snug">${h.title}</span>
                  <span class="text-[10px] bg-indigo-950 text-indigo-300 px-1.5 py-0.2 rounded border border-indigo-800/80 font-mono">${h.channel}</span>
                </div>
                <div class="text-gray-500 text-[10px] flex items-center gap-3 font-mono">
                  <span><i class="fa-solid fa-user-pen mr-1"></i>${h.author || '公众号'}</span>
                  <span><i class="fa-regular fa-clock mr-1"></i>${h.synced_at}</span>
                  <span class="text-purple-400"><i class="fa-solid fa-code-commit mr-1"></i>${h.commit_hash}</span>
                  <span class="text-gray-400">[${h.domain_name} > ${h.sub_category_name}]</span>
                </div>
              </div>
              <div class="shrink-0 flex items-center gap-2">
                <button onclick="closeWechatSyncModal(); selectPackage('${h.package_id}')" class="px-2.5 py-1 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded text-[11px] transition">
                  检视资产包 <i class="fa-solid fa-arrow-right text-[10px]"></i>
                </button>
              </div>
            </div>
          `).join('');
        }
      } catch (e) {
        console.error('Failed to load wechat sync status:', e);
      } finally {
        scheduleWechatPoll(isQueueActive);
      }
    }

    async function toggleWechatDaemon() {
      if (!wechatSyncState) return;
      const targetState = !wechatSyncState.is_running;
      try {
        const res = await fetch('/api/wechat/toggle', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ enable: targetState })
        });
        await res.json();
        showToast(targetState ? '微信收藏自动同步服务已开启！' : '微信收藏自动同步已暂停');
        await loadWechatSyncStatus();
      } catch (e) {
        showToast('切换同步状态失败: ' + e.message, false);
      }
    }

    async function toggleWechatSetting(field, val) {
      const payload = {};
      if (field === 'clipboard') payload.watch_clipboard = val;
      if (field === 'inbox') payload.watch_inbox = val;
      if (field === 'sound') payload.sound_feedback = val;
      try {
        await fetch('/api/wechat/toggle', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
        showToast('同步通道配置已更新');
        await loadWechatSyncStatus();
      } catch (e) {
        showToast('更新通道设置失败: ' + e.message, false);
      }
    }

    async function triggerWechatScan() {
      try {
        showToast('正在即刻扫描剪贴板与微信投递箱...');
        const res = await fetch('/api/wechat/scan', { method: 'POST' });
        const data = await res.json();
        const added = data.scanned_added || 0;
        showToast(added > 0 ? `扫描发现 ${added} 条新链接并已加入后台队列！` : `扫描完成！当前已沉淀 ${data.total_synced} 篇知识资产`);
        await loadWechatSyncStatus();
      } catch (e) {
        showToast('扫描出错: ' + e.message, false);
      }
    }

    async function submitWechatBatch() {
      const input = document.getElementById('wechatBatchText');
      const feedbackEl = document.getElementById('wechatBatchFeedback');
      const text = input.value.trim();
      const btn = document.getElementById('btnSubmitBatch');
      if (!text) {
        feedbackEl.className = 'text-xs px-3 py-2 rounded-lg border border-amber-700/70 bg-amber-950/50 text-amber-200';
        feedbackEl.innerText = '请先粘贴一条或多条文章链接后再点击入库。';
        showToast('请输入或粘贴知识文章链接', false);
        return;
      }
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> 正在入队...';

      try {
        const res = await fetch('/api/wechat/batch', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ text })
        });
        const data = await res.json();
        if (res.ok) {
          const msg = data.message || `已将 ${data.queued ?? data.total} 条链接加入后台队列，正在自动抓取与结构化...`;
          feedbackEl.className = 'text-xs px-3 py-2 rounded-lg border border-emerald-700/70 bg-emerald-950/50 text-emerald-200';
          feedbackEl.innerText = msg;
          showToast(msg);
          input.value = '';
          await loadWechatSyncStatus();
        } else {
          const errMsg = '批量录入失败: ' + (data.detail || '未知错误');
          feedbackEl.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
          feedbackEl.innerText = errMsg;
          showToast(errMsg, false);
        }
      } catch (e) {
        const errMsg = '批量录入出错: ' + e.message;
        feedbackEl.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
        feedbackEl.innerText = errMsg;
        showToast(errMsg, false);
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-arrow-down-to-bracket"></i> 立即批量结构化入库';
      }
    }

    async function retryWechatErrors() {
      const errs = (wechatSyncState && wechatSyncState.recent_errors) || [];
      const urls = [...new Set(errs.map(e => e.url).filter(Boolean))];
      if (urls.length === 0) return;
      const feedbackEl = document.getElementById('wechatBatchFeedback');
      try {
        const res = await fetch('/api/wechat/batch', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ urls })
        });
        const data = await res.json();
        if (res.ok) {
          const msg = '已重新入队重试：' + (data.message || `${urls.length} 条`);
          feedbackEl.className = 'text-xs px-3 py-2 rounded-lg border border-indigo-700/70 bg-indigo-950/50 text-indigo-200';
          feedbackEl.innerText = msg;
          showToast(msg);
          await loadWechatSyncStatus();
        } else {
          showToast('重试失败: ' + (data.detail || '未知错误'), false);
        }
      } catch (e) {
        showToast('重试出错: ' + e.message, false);
      }
    }

    function copyWebhookUrl() {
      const url = window.location.origin + '/api/wechat/favorite';
      navigator.clipboard.writeText(url).then(() => {
        showToast('已复制移动端 Webhook 接口地址，可直接填入 iOS 快捷指令！');
      }).catch(() => {
        alert(url);
      });
    }

    // --- 20. 多大模型 API 配置中心 ---
    let llmConfigState = null;

    function handleLlmModelSelectChange() {
      const modelSel = document.getElementById('llmModelSelect');
      const customInp = document.getElementById('llmCustomModelInput');
      if (!modelSel || !customInp) return;
      if (modelSel.value === '__custom__') {
        customInp.classList.remove('hidden');
      } else {
        customInp.classList.add('hidden');
      }
      updateLlmPrefillSummary();
    }

    function getSelectedLlmModel() {
      const modelSel = document.getElementById('llmModelSelect');
      const customInp = document.getElementById('llmCustomModelInput');
      if (!modelSel) return '';
      if (modelSel.value === '__custom__') {
        return (customInp && customInp.value.trim()) || '';
      }
      return modelSel.value || '';
    }

    function updateLlmPrefillSummary() {
      const prefill = document.getElementById('llmPrefillSummary');
      const baseUrlInput = document.getElementById('llmBaseUrlInput');
      const provSel = document.getElementById('llmProviderSelect');
      if (!prefill || !provSel) return;
      const baseUrl = (baseUrlInput && baseUrlInput.value.trim()) || '(需自定义 URL)';
      const model = getSelectedLlmModel() || '(需输入模型名)';
      prefill.innerText = `接口: ${baseUrl} · 模型: ${model}`;
    }

    function renderProviderFields(provKey, savedBaseUrl = null, savedModel = null) {
      const presets = (llmConfigState && llmConfigState.presets) || {};
      const preset = presets[provKey];
      if (!preset) return;

      const baseUrlInput = document.getElementById('llmBaseUrlInput');
      const modelSel = document.getElementById('llmModelSelect');
      const customInp = document.getElementById('llmCustomModelInput');
      const keyInput = document.getElementById('llmApiKeyInput');
      const keyLabel = document.getElementById('llmApiKeyLabel');
      const hint = document.getElementById('llmMaskedHint');
      const badge = document.getElementById('llmModalKeyBadge');
      const advDetails = document.getElementById('llmAdvancedDetails');

      if (baseUrlInput) {
        baseUrlInput.value = savedBaseUrl !== null ? savedBaseUrl : (preset.base_url || '');
      }

      if (modelSel) {
        const models = preset.models || [];
        modelSel.innerHTML = '';
        models.forEach((m, idx) => {
          const opt = document.createElement('option');
          opt.value = m;
          opt.innerText = idx === 0 ? `${m}（默认推荐）` : m;
          modelSel.appendChild(opt);
        });
        const customOpt = document.createElement('option');
        customOpt.value = '__custom__';
        customOpt.innerText = '自定义模型名称...';
        modelSel.appendChild(customOpt);

        const targetModel = savedModel || preset.default_model || '';
        if (targetModel && models.includes(targetModel)) {
          modelSel.value = targetModel;
          if (customInp) customInp.classList.add('hidden');
        } else if (targetModel) {
          modelSel.value = '__custom__';
          if (customInp) {
            customInp.value = targetModel;
            customInp.classList.remove('hidden');
          }
        } else if (models.length === 0) {
          modelSel.value = '__custom__';
          if (customInp) {
            customInp.value = '';
            customInp.classList.remove('hidden');
          }
        }
      }

      if (advDetails && provKey === 'custom') {
        advDetails.open = true;
      }

      const masks = (llmConfigState && llmConfigState.provider_masks) || {};
      const provMask = masks[provKey] || '';
      const requiresKey = preset.requires_key !== false;

      if (keyLabel) {
        keyLabel.innerHTML = requiresKey
          ? `${preset.short_name} API Key <span class="text-rose-400">*</span>:`
          : `${preset.short_name} 校验密钥 <span class="text-gray-500 font-normal">(本地运行可留空)</span>:`;
      }
      if (keyInput) {
        keyInput.value = '';
        keyInput.placeholder = provMask
          ? `已保存 (${provMask})，留空则保持原密钥不变`
          : (preset.key_placeholder || '填写您的 API Key');
      }
      if (hint) {
        if (provMask) {
          hint.classList.remove('hidden');
          hint.innerText = `已为 ${preset.short_name} 保存密钥: ${provMask}（如需更换请直接输入新 Key）`;
        } else if (!requiresKey) {
          hint.classList.remove('hidden');
          hint.innerText = '本地 Ollama 免密钥即可直接使用，请确保本地已启动 ollama serve。';
        } else {
          hint.classList.add('hidden');
        }
      }
      if (badge) {
        if (provMask || !requiresKey) {
          badge.className = 'text-[10px] px-2 py-0.5 rounded-full bg-emerald-950 text-emerald-400 border border-emerald-800 shrink-0';
          badge.innerText = !requiresKey ? '本地免密钥' : '已配置 Key';
        } else {
          badge.className = 'text-[10px] px-2 py-0.5 rounded-full bg-gray-800 text-gray-400 border border-gray-700 shrink-0';
          badge.innerText = '未配置 Key';
        }
      }
      updateLlmPrefillSummary();
    }

    function handleLlmProviderChange() {
      const provSel = document.getElementById('llmProviderSelect');
      if (!provSel) return;
      document.getElementById('llmTestFeedback').classList.add('hidden');
      renderProviderFields(provSel.value);
    }

    async function loadLlmConfigStatus() {
      try {
        const res = await fetch('/api/llm/config');
        const cfg = await res.json();
        llmConfigState = cfg;

        const dot = document.getElementById('llmConfigStatusDot');
        const navLabel = document.getElementById('llmConfigNavLabel');
        const btn = document.getElementById('llmConfigNavBtn');
        const isReady = cfg.has_api_key && cfg.enabled;

        if (dot) {
          dot.className = isReady
            ? 'w-2 h-2 rounded-full bg-emerald-400'
            : 'w-2 h-2 rounded-full bg-gray-500';
        }
        if (navLabel) {
          navLabel.innerText = cfg.short_name ? `${cfg.short_name} API` : '大模型 API';
        }
        if (btn) {
          btn.className = isReady
            ? 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-indigo-700/80 bg-indigo-950/60 text-indigo-200 hover:bg-indigo-900/70 transition shadow'
            : 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900/90 text-gray-300 hover:bg-gray-800 transition shadow';
        }

        const provSel = document.getElementById('llmProviderSelect');
        if (provSel && cfg.presets) {
          const masks = cfg.provider_masks || {};
          provSel.innerHTML = '';
          for (const [k, p] of Object.entries(cfg.presets)) {
            const opt = document.createElement('option');
            opt.value = k;
            const mark = masks[k] ? ' · ✅已配Key' : (p.requires_key === false ? ' · 免Key' : '');
            opt.innerText = `${p.name}${mark}`;
            provSel.appendChild(opt);
          }
          provSel.value = cfg.provider || 'siliconflow';
        }

        const enabledCheck = document.getElementById('llmEnabledCheck');
        if (enabledCheck) enabledCheck.checked = cfg.enabled !== false;

        renderProviderFields(cfg.provider || 'siliconflow', cfg.base_url, cfg.model);
      } catch (e) {
        console.error('Failed to load LLM config:', e);
      }
    }

    async function openLlmConfigModal() {
      document.getElementById('llmTestFeedback').classList.add('hidden');
      document.getElementById('llmApiKeyInput').value = '';
      document.getElementById('llmConfigModal').classList.remove('hidden');
      await loadLlmConfigStatus();
    }

    function closeLlmConfigModal() {
      document.getElementById('llmConfigModal').classList.add('hidden');
    }

    function toggleLlmKeyVisibility() {
      const inp = document.getElementById('llmApiKeyInput');
      const btn = document.getElementById('btnToggleLlmKey');
      if (!inp) return;
      const isPwd = inp.type === 'password';
      inp.type = isPwd ? 'text' : 'password';
      if (btn) btn.innerHTML = isPwd ? '<i class="fa-regular fa-eye-slash"></i>' : '<i class="fa-regular fa-eye"></i>';
    }

    async function saveLlmConfig() {
      const provider = document.getElementById('llmProviderSelect').value;
      const api_key = document.getElementById('llmApiKeyInput').value.trim();
      const enabled = document.getElementById('llmEnabledCheck').checked;
      const base_url = document.getElementById('llmBaseUrlInput').value.trim();
      const model = getSelectedLlmModel();
      const feedback = document.getElementById('llmTestFeedback');
      const btn = document.getElementById('btnSaveLlm');

      btn.disabled = true;
      btn.innerText = '保存中...';
      try {
        const res = await fetch('/api/llm/config', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ provider, api_key: api_key || null, enabled, base_url, model })
        });
        const data = await res.json();
        if (res.ok && data.success) {
          feedback.className = 'text-xs px-3 py-2 rounded-lg border border-emerald-700/70 bg-emerald-950/50 text-emerald-200';
          feedback.innerText = data.message || '配置已保存！';
          showToast(data.message || 'API 配置已保存！');
          document.getElementById('llmApiKeyInput').value = '';
          await loadLlmConfigStatus();
        } else {
          feedback.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
          feedback.innerText = data.detail || '保存失败';
        }
      } catch (e) {
        feedback.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
        feedback.innerText = '保存出错: ' + e.message;
      } finally {
        btn.disabled = false;
        btn.innerText = '保存配置';
      }
    }

    async function testLlmConfig() {
      const provider = document.getElementById('llmProviderSelect').value;
      const api_key = document.getElementById('llmApiKeyInput').value.trim();
      const base_url = document.getElementById('llmBaseUrlInput').value.trim();
      const model = getSelectedLlmModel();
      const feedback = document.getElementById('llmTestFeedback');
      const btn = document.getElementById('btnTestLlm');

      btn.disabled = true;
      btn.innerText = '测试中...';
      feedback.className = 'text-xs px-3 py-2 rounded-lg border border-indigo-700/70 bg-indigo-950/40 text-indigo-200';
      feedback.innerText = '正在请求大模型接口验证连通性...';
      try {
        const res = await fetch('/api/llm/test', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ provider, api_key: api_key || null, base_url, model })
        });
        const data = await res.json();
        if (data.success) {
          feedback.className = 'text-xs px-3 py-2 rounded-lg border border-emerald-700/70 bg-emerald-950/50 text-emerald-200';
          feedback.innerText = data.message;
          showToast(data.message);
        } else {
          feedback.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
          feedback.innerText = data.message || '测试失败';
          showToast(data.message || '测试失败', false);
        }
      } catch (e) {
        feedback.className = 'text-xs px-3 py-2 rounded-lg border border-rose-700/70 bg-rose-950/50 text-rose-200';
        feedback.innerText = '测试出错: ' + e.message;
      } finally {
        btn.disabled = false;
        btn.innerText = '测试连通性';
      }
    }

    // 快捷键支持
    window.addEventListener('keydown', (e) => {
      if (e.key === '/' && document.activeElement.tagName !== 'INPUT') {
        e.preventDefault();
        document.getElementById('globalSearchInput').focus();
      }
      if (e.key === 'Escape') {
        closeReaderModal();
        closeVideoModal();
        closeLightboxModal();
        closeRenamePackageModal();
        closeMovePackageModal();
        closeRenameSourceModal();
        closeMoveSourceModal();
        closeRenameCategoryModal();
        closeCreatePackageModal();
        closeSplitSourceModal();
        closePromotePackageModal();
        closeWechatSyncModal();
        closeLlmConfigModal();
        closeClawbotModal();
      }
    });

    // --- 21. 微信 ClawBot 内置直连管理 ---
    let clawbotState = null;
    let clawbotQrPollActive = false;
    let clawbotQrAbortCtrl = null;

    async function loadClawbotStatus() {
      try {
        const res = await fetch('/api/clawbot/status');
        const st = await res.json();
        clawbotState = st;

        const dot = document.getElementById('clawbotNavDot');
        const label = document.getElementById('clawbotNavLabel');
        const btn = document.getElementById('clawbotNavBtn');

        if (st.state === 'running') {
          dot.className = 'w-2 h-2 rounded-full bg-emerald-400 animate-pulse';
          label.innerText = '微信 Bot 在线';
          btn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-emerald-700/70 bg-emerald-950/60 text-emerald-200 hover:bg-emerald-900/60 transition shadow';
        } else if (st.state === 'expired') {
          dot.className = 'w-2 h-2 rounded-full bg-amber-400';
          label.innerText = '微信 Bot 需重连';
          btn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-amber-700/70 bg-amber-950/50 text-amber-200 hover:bg-amber-900/50 transition shadow';
        } else if (st.bound && st.state === 'paused') {
          dot.className = 'w-2 h-2 rounded-full bg-gray-400';
          label.innerText = '微信 Bot 已暂停';
          btn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900/90 text-gray-300 hover:bg-gray-800 transition shadow';
        } else {
          dot.className = 'w-2 h-2 rounded-full bg-gray-500';
          label.innerText = '微信 Bot 未绑定';
          btn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border border-gray-700 bg-gray-900/90 text-gray-300 hover:bg-gray-800 transition shadow';
        }

        if (!document.getElementById('clawbotModal').classList.contains('hidden')) {
          renderClawbotModal();
        }
      } catch (e) {
        console.warn('loadClawbotStatus failed:', e);
      }
    }

    function renderClawbotModal(forceQrMode = false) {
      const st = clawbotState || {};
      const qrSec = document.getElementById('clawbotQrSection');
      const boundSec = document.getElementById('clawbotBoundSection');

      if (!forceQrMode && st.bound && st.state !== 'expired') {
        qrSec.classList.add('hidden');
        boundSec.classList.remove('hidden');

        const badge = document.getElementById('clawbotStateBadge');
        if (st.state === 'running') {
          badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-950 text-emerald-300 border border-emerald-700/60';
          badge.innerText = '● 长轮询在线';
        } else {
          badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-semibold bg-gray-800 text-gray-300 border border-gray-700';
          badge.innerText = '已暂停';
        }

        document.getElementById('clawbotIdText').innerText = st.bot_id_masked || '-';
        document.getElementById('clawbotBoundAtText').innerText = st.bound_at || '-';
        document.getElementById('clawbotHeartbeatText').innerText = `${st.last_poll_ok_at || '等待首次心跳'} · 已处理 ${st.handled_count || 0} 条`;

        const errBox = document.getElementById('clawbotLastErrorBox');
        if (st.last_error) {
          errBox.innerText = '最近提示: ' + st.last_error;
          errBox.classList.remove('hidden');
        } else {
          errBox.classList.add('hidden');
        }

        const toggleBtn = document.getElementById('btnToggleClawbot');
        if (st.enabled) {
          toggleBtn.className = 'flex-1 py-2 rounded-xl text-xs font-semibold border border-amber-700/70 bg-amber-950/40 hover:bg-amber-900/50 text-amber-200 transition';
          toggleBtn.innerText = '暂停后台接收';
        } else {
          toggleBtn.className = 'flex-1 py-2 rounded-xl text-xs font-semibold border border-emerald-700/70 bg-emerald-950/60 hover:bg-emerald-900/60 text-emerald-200 transition';
          toggleBtn.innerText = '开启后台接收';
        }

        const evList = document.getElementById('clawbotEventsList');
        const events = st.recent_events || [];
        if (events.length === 0) {
          evList.innerHTML = '<div class="text-gray-500 text-center py-2">暂无处理记录</div>';
        } else {
          evList.innerHTML = events.map(ev => `
            <div class="flex items-start justify-between gap-2 border-b border-gray-800/70 pb-1 last:border-0">
              <span class="truncate text-gray-200">${ev.summary}</span>
              <span class="text-[10px] font-mono text-gray-500 shrink-0">${ev.time}</span>
            </div>
          `).join('');
        }
      } else {
        boundSec.classList.add('hidden');
        qrSec.classList.remove('hidden');
      }
    }

    async function openClawbotModal() {
      document.getElementById('clawbotModal').classList.remove('hidden');
      await loadClawbotStatus();
      renderClawbotModal();
    }

    function stopClawbotQrPoll() {
      clawbotQrPollActive = false;
      if (clawbotQrAbortCtrl) {
        try { clawbotQrAbortCtrl.abort(); } catch (e) {}
        clawbotQrAbortCtrl = null;
      }
    }

    function closeClawbotModal() {
      stopClawbotQrPoll();
      document.getElementById('clawbotModal').classList.add('hidden');
    }

    async function runClawbotQrPollLoop(qrId, statusText) {
      clawbotQrPollActive = true;
      while (clawbotQrPollActive) {
        try {
          clawbotQrAbortCtrl = new AbortController();
          const pr = await fetch(`/api/clawbot/qr/status?qrcode=${encodeURIComponent(qrId)}`, {
            signal: clawbotQrAbortCtrl.signal
          });
          if (!clawbotQrPollActive) break;
          const ps = await pr.json();
          if (ps.status === 'scaned') {
            statusText.className = 'text-[11px] text-amber-300 mt-2 font-semibold';
            statusText.innerText = '✅ 已扫码！请在手机微信点击「确认登录」...';
          } else if (ps.status === 'confirmed') {
            stopClawbotQrPoll();
            statusText.className = 'text-[11px] text-emerald-300 mt-2 font-semibold';
            statusText.innerText = '🎉 绑定成功！后台长轮询已自动启动';
            showToast('微信 ClawBot 绑定成功！');
            await loadClawbotStatus();
            renderClawbotModal(false);
            break;
          } else if (ps.status === 'expired') {
            stopClawbotQrPoll();
            statusText.className = 'text-[11px] text-rose-300 mt-2';
            statusText.innerText = '二维码已过期，请点击上方按钮重新生成';
            break;
          }
        } catch (err) {
          if (!clawbotQrPollActive || (err && err.name === 'AbortError')) break;
          await new Promise(r => setTimeout(r, 1500));
        }
      }
    }

    async function startClawbotQr(forceQrView = false) {
      stopClawbotQrPoll();
      if (forceQrView) renderClawbotModal(true);

      const btn = document.getElementById('btnStartClawbotQr');
      const img = document.getElementById('clawbotQrImg');
      const statusText = document.getElementById('clawbotQrStatusText');

      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner animate-spin"></i> 正在向微信申请二维码...';
      statusText.classList.remove('hidden');
      statusText.innerText = '正在请求腾讯 iLink 登录二维码...';

      try {
        const res = await fetch('/api/clawbot/qr/start', { method: 'POST' });
        const data = await res.json();
        if (!data.success || !data.qr_data_url) {
          throw new Error(data.message || '获取二维码失败');
        }
        img.src = data.qr_data_url;
        img.classList.remove('hidden');
        statusText.className = 'text-[11px] text-indigo-300 mt-2';
        statusText.innerText = '请使用手机微信扫描上方二维码并确认登录（等待扫码...）';
        btn.innerHTML = '<i class="fa-solid fa-rotate"></i> 刷新二维码';

        runClawbotQrPollLoop(data.qrcode, statusText);
      } catch (e) {
        statusText.className = 'text-[11px] text-rose-300 mt-2';
        statusText.innerText = '申请二维码失败: ' + e.message;
        btn.innerHTML = '<i class="fa-solid fa-qrcode"></i> 重试生成二维码';
      } finally {
        btn.disabled = false;
      }
    }

    async function toggleClawbot() {
      const nextEnable = !(clawbotState && clawbotState.enabled);
      await fetch('/api/clawbot/toggle', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ enable: nextEnable })
      });
      await loadClawbotStatus();
      renderClawbotModal();
      showToast(nextEnable ? '微信 Bot 已开启后台接收' : '微信 Bot 已暂停接收');
    }

    async function unbindClawbot() {
      if (!confirm('确定要解绑当前微信 ClawBot 吗？解绑后可重新扫码绑定或切换回其他端。')) return;
      stopClawbotQrPoll();
      await fetch('/api/clawbot/unbind', { method: 'POST' });
      document.getElementById('clawbotQrImg').classList.add('hidden');
      document.getElementById('clawbotQrStatusText').classList.add('hidden');
      await loadClawbotStatus();
      renderClawbotModal(true);
      showToast('已解绑微信 ClawBot');
    }

    window.onload = async () => {
      await loadTaxonomy();
      await loadPackages();
      await loadWechatSyncStatus();
      await loadLlmConfigStatus();
      await loadClawbotStatus();
    };
  </script>
</body>
</html>
"""
