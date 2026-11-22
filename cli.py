"""
知识资产中心 Command Line Interface (CLI)
命令行交互终端：知识极速采集、资产包检索、一键向 Cursor / Codex / Hermes 派发
"""
import sys
from pathlib import Path
from typing import Optional

import typer
from rich import box
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

# 将项目根目录置入 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import PACKAGES_DIR, PRIMARY_DOMAINS, resolve_domain
from core.agent_exporter import AgentExporter
from core.git_manager import GitManager
from core.package_manager import KnowledgePackageManager
from crawlers.dispatcher import CrawlerDispatcher

app = typer.Typer(
    name="kb",
    help="📦 知识资产中心 (K-Assets)：多模态采集（微信/视频号/B站/网页/图片），结构化资产包拆分与多 Agent 参考派发",
    add_completion=False
)
console = Console()

pm = KnowledgePackageManager()
exporter = AgentExporter(pm)
git_mgr = GitManager()
dispatcher = CrawlerDispatcher()

@app.command("ingest")
def ingest_cmd(
    target: str = typer.Argument(..., help="待采集目标：微信公众号URL、视频号分享文本/链接、B站视频URL、通用网页URL或本地图片路径"),
    package: Optional[str] = typer.Option(None, "--package", "-p", help="指定归属的知识资产包ID (如未指定将自动智能聚类)"),
    domain: Optional[str] = typer.Option(None, "--domain", "-d", help="指定一级领域分类 (如: 商业, AI科技, 建筑, 3D视觉, 产品, 全栈工程)"),
    sub: Optional[str] = typer.Option(None, "--sub", "-s", help="指定二级子方向 (如: ai_reverse, ai_video, saas_growth 等)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="非交互模式：自动采用推荐分类")
):
    """
    📥 极速采集并归档至知识资产包
    """
    domain_label = f" (领域: [bold yellow]{domain}[/bold yellow])" if domain else ""
    sub_label = f" (子方向: [bold yellow]{sub}[/bold yellow])" if sub else ""
    console.print(f"[bold cyan]🔍 正在解析输入目标:[/bold cyan] {target}{domain_label}{sub_label}")
    with console.status("[bold green]正在抓取数据、清洗正文并提取关键帧与代码片段...", spinner="dots"):
        try:
            item = dispatcher.dispatch(target)
        except Exception as e:
            console.print(f"[bold red]❌ 抓取失败:[/bold red] {e}")
            raise typer.Exit(code=1)

    # 检查是否能够被现有分类表结构化
    has_sub_items = getattr(item, "sub_items", None) and len(item.sub_items) >= 2
    if not has_sub_items and not package and not domain and not yes:
        clf = pm.classify_content(item)
        if not clf["is_matched"]:
            console.print("\n[bold yellow]⚠️ 该内容未能精准匹配现有知识分类表！[/bold yellow]")
            sug = clf["suggested"]
            console.print(f"📄 [bold white]资料标题:[/bold white] 《{item.title}》")
            console.print(f"💡 [bold green]智能推荐新类别:[/bold green] {sug['domain_icon']} {sug['domain_name']} > {sug['sub_icon']} {sug['sub_name']}")
            console.print("\n[bold cyan]请决策知识分类归属方式:[/bold cyan]")
            console.print("  [1] [bold green]允许创建新类别[/bold green] (以推荐名称扩展分类并入库)")
            console.print("  [2] [bold blue]我不允许[/bold blue]，由我指定某一现有类别")
            console.print("  [3] 放入待整理临时收件箱")
            console.print("  [4] 取消本次操作")

            choice = typer.prompt("请选择 (1/2/3/4)", default="1")
            if choice == "1":
                dom_name_input = typer.prompt("确认一级领域名称", default=sug["domain_name"])
                sub_name_input = typer.prompt("确认二级子方向名称", default=sug["sub_name"])
                new_pkg_id = pm.create_custom_domain_and_package(
                    domain_key=sug["domain_key"],
                    domain_name=dom_name_input,
                    domain_icon=sug["domain_icon"],
                    sub_key=sug["sub_key"],
                    sub_name=sub_name_input,
                    sub_icon=sug["sub_icon"]
                )
                package = new_pkg_id
                domain = sug["domain_key"]
                sub = sug["sub_key"]
            elif choice == "2":
                console.print("\n[bold white]可选的现有分类列表:[/bold white]")
                idx_map = []
                idx = 1
                for dk, dv in PRIMARY_DOMAINS.items():
                    for sk, sv in dv.get("sub_categories", {}).items():
                        console.print(f"  [{idx}] {dv.get('icon', '📁')} {dv.get('name', dk)} > {sv.get('icon', '📌')} {sv.get('name', sk)}")
                        idx_map.append((dk, sk))
                        idx += 1
                sel_idx = typer.prompt(f"请输入分类序号 (1-{len(idx_map)})", type=int, default=1)
                if 1 <= sel_idx <= len(idx_map):
                    domain, sub = idx_map[sel_idx - 1]
            elif choice == "3":
                domain = "inbox"
                sub = "quick_capture"
            else:
                console.print("[dim]操作已取消。[/dim]")
                return

    with console.status("[bold green]正在入库、提炼知识矩阵并提交 Git...", spinner="dots"):
        try:
            pkg_id, source_path = pm.ingest_item(item, preferred_package=package, preferred_domain=domain, preferred_sub_category=sub)
            commit_msg = f"feat(kb): ingest [{item.source_type}] {item.title[:40]} into '{pkg_id}'"
            commit_hash = git_mgr.commit(commit_msg)
        except Exception as e:
            console.print(f"[bold red]❌ 归包入库失败:[/bold red] {e}")
            raise typer.Exit(code=1)

    # 获取该资产包元数据
    pkg_meta = pm.get_package(pkg_id) or {}
    dom_name = pkg_meta.get("domain_name") or pkg_meta.get("domain") or "未分类"
    dom_icon = pkg_meta.get("domain_icon") or "📁"
    sub_name = pkg_meta.get("sub_category_name") or pkg_meta.get("sub_category") or "默认子方向"

    # 成果报告卡片
    summary_text = f"""
**标题**: {item.title}
**数据类型**: `{item.source_type}` | **作者**: {item.author or '未知'}
**知识层级**: {dom_icon} **{dom_name}** > **{sub_name}**
**归属资产包**: `[bold green]{pkg_id}[/bold green]` ({pkg_meta.get('name')})
**提取成果**:
- 关键帧截图: [bold yellow]{len(item.keyframes)}[/bold yellow] 张 (零原视频存储)
- 代码片段: [bold yellow]{len(item.code_snippets)}[/bold yellow] 段
- 保存文件: `{source_path.relative_to(PACKAGES_DIR)}`
- Git 版本提交: `{commit_hash or '已同步'}`
    """
    console.print(Panel(Markdown(summary_text.strip()), title="🎉 知识资产沉淀成功", border_style="green", box=box.ROUNDED))
    console.print(f"[dim]提示: 可运行 [bold cyan]hermes-kb export {pkg_id} --target cursor --copy[/bold cyan] 一键向 Cursor 派发！[/dim]")

@app.command("delete")
def delete_cmd(
    package_id: str = typer.Argument(..., help="待清理删除的资产包 ID"),
    source: Optional[str] = typer.Option(None, "--source", "-s", help="如仅删除单篇文章，指定文件名"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认直接删除")
):
    """
    🗑️ 清理与删除资产包或单篇资料 (彻底清除一切污染或废弃数据)
    """
    if source:
        ok = pm.delete_source(package_id, source)
        if ok:
            git_mgr.commit(f"feat(kb): delete source '{source}' from '{package_id}'")
            console.print(f"[bold green]✅ 已成功从资产包 [{package_id}] 中彻底移除资料: {source}[/bold green]")
        else:
            console.print(f"[bold red]❌ 未找到资料文件: {source}[/bold red]")
    else:
        if not yes:
            confirm = typer.confirm(f"⚠️ 确定彻底删除资产包 [{package_id}] 及其所有本地脱机存档文件吗？")
            if not confirm:
                console.print("[dim]操作已取消。[/dim]")
                return
        ok = pm.delete_package(package_id)
        if ok:
            git_mgr.commit(f"feat(kb): delete package '{package_id}'")
            console.print(f"[bold green]✅ 已彻底删除资产包 [{package_id}]！[/bold green]")
        else:
            console.print(f"[bold red]❌ 未找到资产包: {package_id}[/bold red]")

@app.command("list")
def list_cmd(
    domain: Optional[str] = typer.Option(None, "--domain", "-d", help="按领域筛选 (如: ai_tech, business, architecture)")
):
    """
    📚 查看知识资产包清单 (清晰展示 一级领域 > 二级子方向 > 资产包)
    """
    packages = pm.list_packages()
    if domain:
        dom_key = resolve_domain(domain)
        packages = [p for p in packages if p.get("domain") == dom_key or p.get("domain_name") == domain]

    if not packages:
        console.print("[yellow]当前资产库为空或无匹配项。使用 [bold cyan]hermes-kb ingest <url>[/bold cyan] 开始构建！[/yellow]")
        return

    table = Table(title="🗂️ 知识资产中心全景 (Knowledge Hierarchy)", box=box.ROUNDED)
    table.add_column("一级领域", style="magenta")
    table.add_column("二级子方向", style="blue")
    table.add_column("资产包 ID", style="cyan", no_wrap=True)
    table.add_column("资产包名称", style="bold white")
    table.add_column("实体数", justify="right", style="yellow")
    table.add_column("收录篇数", justify="right", style="green")
    table.add_column("最后更新", style="dim")

    for p in packages:
        dom_display = f"{p.get('domain_icon', '📁')} {p.get('domain_name') or p.get('domain', '通用')}"
        sub_display = f"{p.get('sub_category_icon', '📌')} {p.get('sub_category_name') or p.get('sub_category', '默认')}"
        matrix_count = len(p.get("knowledge_matrix", []))
        table.add_row(
            dom_display,
            sub_display,
            p.get("id"),
            p.get("name"),
            str(matrix_count),
            str(p.get("item_count", 0)),
            p.get("updated_at", "")[:16]
        )

    console.print(table)

@app.command("show")
def show_cmd(
    package_id: str = typer.Argument(..., help="资产包 ID")
):
    """
    🔍 深度查看资产包详情、关键帧画廊与收录明细
    """
    pkg = pm.get_package(package_id)
    if not pkg:
        console.print(f"[bold red]❌ 找不到资产包:[/bold red] {package_id}")
        return

    console.print(f"\n[bold green]📦 资产包:[/bold green] [bold white]{pkg.get('name')}[/bold white] ({package_id})")
    console.print(f"[dim]{pkg.get('description')}[/dim]")
    console.print(f"[dim]领域: {pkg.get('domain')} | 标签: {', '.join(pkg.get('tags', []))}[/dim]\n")

    # 来源列表
    sources = pkg.get("sources", [])
    if sources:
        s_table = Table(title=f"📑 收录知识源 ({len(sources)} 条)", box=box.SIMPLE)
        s_table.add_column("类型", style="cyan")
        s_table.add_column("标题", style="bold")
        s_table.add_column("作者", style="magenta")
        s_table.add_column("关键帧", justify="right")
        s_table.add_column("原始链接", style="dim")

        for s in sources:
            s_table.add_row(
                s.get("type"),
                s.get("title")[:35],
                s.get("author") or "-",
                str(s.get("keyframes_count", 0)),
                s.get("url")[:40] + ("..." if len(s.get("url", "")) > 40 else "")
            )
        console.print(s_table)

    # 关键帧画廊
    pkg_dir = Path(pkg.get("path"))
    kf_dir = pkg_dir / "keyframes"
    if kf_dir.exists():
        kfs = [f.name for f in kf_dir.glob("*.jpg")]
        if kfs:
            console.print(f"[bold cyan]🖼️ 已沉淀关键帧 ({len(kfs)} 张):[/bold cyan] {', '.join(kfs[:6])}")

    console.print(f"\n[dim]提示: 运行 [bold cyan]hermes-kb export {package_id} --target cursor --copy[/bold cyan] 导出为 Agent 规则[/dim]")

@app.command("search")
def search_cmd(
    query: str = typer.Argument(..., help="检索关键词（支持搜资产包、正文技术点、代码片段）")
):
    """
    🔎 全库语义与关键词检索
    """
    results = exporter.search(query)
    pkgs = results.get("packages", [])
    sources = results.get("sources", [])
    snippets = results.get("snippets", [])

    console.print(f"\n[bold cyan]🔎 检索关键词:[/bold cyan] '{query}'\n")

    if pkgs:
        table = Table(title="📦 匹配的知识资产包", box=box.ROUNDED)
        table.add_column("ID", style="cyan")
        table.add_column("名称", style="bold white")
        table.add_column("相关标签", style="yellow")
        for p in pkgs:
            table.add_row(p["id"], p["name"], ", ".join(p.get("tags", [])))
        console.print(table)

    if sources:
        console.print(f"[bold green]📄 命中来源文档 ({len(sources)} 个):[/bold green]")
        for s in sources[:8]:
            console.print(f"- [cyan]{s['package_name']}[/cyan] > [bold]{s['filename']}[/bold]")
            console.print(f"  [dim]{s['snippet']}[/dim]")

    if snippets:
        console.print(f"\n[bold yellow]💻 命中提取代码段 ({len(snippets)} 个):[/bold yellow]")
        for sn in snippets[:5]:
            console.print(f"- [cyan]{sn['package_name']}[/cyan] > `{sn['filename']}`")

    if not pkgs and not sources and not snippets:
        console.print("[dim]未找到匹配的内容，可尝试更短的通用关键词。[/dim]")

@app.command("export")
def export_cmd(
    package_id: str = typer.Argument(..., help="待导出的知识资产包 ID"),
    target: str = typer.Option("cursor", "--target", "-t", help="目标 Agent 平台: cursor | codex | hermes"),
    copy: bool = typer.Option(False, "--copy", "-c", help="是否自动复制到系统剪贴板 (macOS pbcopy)"),
    out: Optional[str] = typer.Option(None, "--out", "-o", help="输出到指定文件路径 (例如 .cursorrules 或 prompt.md)")
):
    """
    🚀 将资产包转化为 Cursor Rule、Codex Prompt 或 Hermes Agent 参考上下文
    """
    try:
        if target.lower() == "cursor":
            content = exporter.export_for_cursor(package_id, format_type="mdc")
        elif target.lower() == "codex":
            content = exporter.export_for_codex(package_id)
        elif target.lower() == "hermes":
            content = exporter.export_for_hermes(package_id)
        else:
            console.print(f"[bold red]不支持的 target: {target}[/bold red], 仅支持 cursor / codex / hermes")
            raise typer.Exit(1)
    except Exception as e:
        console.print(f"[bold red]导出失败: {e}[/bold red]")
        raise typer.Exit(1)

    if out:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        console.print(f"[bold green]✅ 已成功导出至文件:[/bold green] {out_path.resolve()}")

    if copy:
        exporter.copy_to_clipboard(content)
        console.print(f"[bold green]📋 已成功将专用于 {target.upper()} 的知识上下文复制到系统剪贴板！可以直接粘贴给 Agent 使用。[/bold green]")
    elif not out:
        # 终端预览
        console.print(Panel(content[:1500] + ("\n...(已截断，使用 --copy 复制完整内容)" if len(content) > 1500 else ""),
                            title=f"🚀 {target.upper()} 适配上下文预览", border_style="blue"))

@app.command("serve")
def serve_cmd(
    host: str = typer.Option("127.0.0.1", "--host", "-h", help="监听主机地址"),
    port: int = typer.Option(8765, "--port", "-p", help="监听端口号")
):
    """
    🌐 启动本地可视化操作台 (Web Dashboard)
    """
    import uvicorn
    console.print(f"[bold green]🚀 正在启动 知识资产中心 可视化控制台...[/bold green]")
    console.print(f"👉 访问地址: [bold cyan]http://{host}:{port}[/bold cyan]")
    uvicorn.run("core.web_server:app", host=host, port=port, reload=False)

@app.command("git-log")
def git_log_cmd(
    limit: int = typer.Option(8, "--limit", "-n", help="展示最近提交条数")
):
    """
    📜 查看知识资产库的 Git 版本演进历史
    """
    commits = git_mgr.get_recent_commits(limit)
    if not commits:
        console.print("[dim]暂无 Git 提交记录。[/dim]")
        return

    table = Table(title="📜 Git 知识资产版本记录", box=box.ROUNDED)
    table.add_column("Commit", style="yellow")
    table.add_column("日期", style="dim")
    table.add_column("作者", style="cyan")
    table.add_column("提交信息", style="bold white")

    for c in commits:
        table.add_row(c["hash"], c["date"], c["author"], c["message"])
    console.print(table)

@app.command("wechat-sync")
def wechat_sync_cmd(
    action: str = typer.Argument("status", help="操作类型: status (状态), scan (立即扫描), start (启动前台监听)"),
    inbox: Optional[str] = typer.Option(None, "--inbox", help="手动投递文件路径 (.webloc, .url, .txt, .html)")
):
    """
    💬 微信收藏夹自动连接与智能结构化入库
    """
    from core.wechat_sync import WeChatSyncManager
    sync_mgr = WeChatSyncManager(pm, dispatcher, git_mgr)

    if action == "status":
        st = sync_mgr.get_status()
        console.print(Panel(
            f"[bold green]微信收藏夹自动同步中枢[/bold green]\n"
            f"• 剪贴板监听: [cyan]{'已开启' if st['watch_clipboard'] else '已关闭'}[/cyan]\n"
            f"• 投递箱监听: [cyan]{'已开启' if st['watch_inbox'] else '已关闭'}[/cyan]\n"
            f"• 本地投递箱: [yellow]{st['inbox_path']}[/yellow]\n"
            f"• 历史已同步: [bold magenta]{st['total_synced']}[/bold magenta] 篇微信文章",
            title="💬 WeChat Sync Status", border_style="green"
        ))
        if st["recent_history"]:
            t = Table(title="最近微信同步文章", box=box.ROUNDED)
            t.add_column("标题", style="bold white")
            t.add_column("渠道", style="cyan")
            t.add_column("归属资产包", style="yellow")
            t.add_column("时间", style="dim")
            for h in st["recent_history"][:5]:
                t.add_row(h["title"][:25], h["channel"], h["package_name"][:20], h["synced_at"])
            console.print(t)
    elif action == "scan":
        console.print("[bold cyan]🔍 正在扫描剪贴板与微信收藏投递箱...[/bold cyan]")
        sync_mgr._check_clipboard()
        sync_mgr._check_inbox_folders()
        console.print(f"[bold green]✅ 扫描完成！当前已累计同步 {len(sync_mgr.history)} 篇微信收藏。[/bold green]")
    elif action == "start":
        console.print("[bold green]🚀 正在启动微信收藏夹前台监听模式 (按 Ctrl+C 退出)...[/bold green]")
        console.print("📱 在手机或Mac微信中点击「复制链接」或将文章拖入投递箱，即可秒级自动入库。")
        sync_mgr.start()
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            sync_mgr.stop()
            console.print("\n[yellow]已停止监听。[/yellow]")
    else:
        console.print(f"[bold red]未知操作: {action}[/bold red]。可选操作: status, scan, start")

if __name__ == "__main__":
    app()
