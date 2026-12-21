"""LexForge 中文法律插件市场 v0.6 MCP App 服务端（官方 MCPServer 协议栈，兼容 Antigravity + Codex，日常 0 Token）。"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

HERE = Path(__file__).resolve().parent
SERVER_DIR = HERE / "server"
for p in (str(HERE), str(SERVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import engine
import lexprefs

APP_URI = "ui://lexforge-market-beta/app-v06.html"
TITLE = "LexForge · 中文法律插件市场〔测试版〕"
VERSION = "0.6.0-beta.1"
HOST_SIDE = os.environ.get("LEXFORGE_HOST", "Antigravity")

LOGO_PATH = HERE / "assets" / "logo.svg"
ICON = "data:image/svg+xml;base64," + base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")

SKILL_SOURCES = ["tencent", "skillsmp", "skills_sh"]
MCP_SOURCES = ["modelscope", "github", "cline", "official"]
ALL_SOURCES = SKILL_SOURCES + MCP_SOURCES

_search_cache: dict[tuple, tuple[float, list[dict]]] = {}

mcp = MCPServer("lexforge-market-beta")


def _normalize_row(x: dict, kind: str, source_label: str = "本地精选") -> dict:
    link = next(
        (
            x[k]
            for k in ("github_url", "modelscope_url", "website_url", "apply_url", "url")
            if isinstance(x.get(k), str) and x[k].startswith("https://")
        ),
        "",
    )
    if link:
        parsed = urlsplit(link)
        if not parsed.hostname or "@" in parsed.netloc:
            link = ""
    item_id = str(x.get("skill_dir") or x.get("slug") or x.get("id") or "")[:140]
    row: dict[str, Any] = {
        "id": item_id,
        "rawId": str(x.get("id") or item_id)[:160],
        "name": str(x.get("name") or x.get("slug") or item_id)[:120],
        "type": kind,
        "sourceLabel": source_label,
        "categories": x.get("categories") if isinstance(x.get("categories"), list) else [],
        "author": str(x.get("author") or x.get("ownerName") or "")[:60],
        "execution": str(x.get("execution") or ("cloud" if str(x.get("transport_hint", "")).lower() == "http" else "local")),
        "auth": str(x.get("auth") or "check"),
        "dataFlow": str(x.get("data_flow") or "unknown"),
        "tags": [str(v)[:24] for v in (x.get("tags") or [])[:4]] if isinstance(x.get("tags"), list) else [],
        "desc": str(x.get("description_zh") or x.get("description") or x.get("subtitle") or "")[:500],
        "useCases": x.get("use_cases") if isinstance(x.get("use_cases"), list) else [],
        "url": link[:500],
        "transport": str(x.get("transport_hint") or x.get("transport") or "")[:24],
        "runtime": str(x.get("runtime_need") or "")[:24],
        "authHint": str(x.get("auth_hint") or "")[:200],
        "repo": str(x.get("repo") or ""),
        "fallbackConfig": x.get("fallback_config") if isinstance(x.get("fallback_config"), dict) else None,
    }
    for k in ("downloads", "stars", "installs"):
        v = str(x.get(k, "")).replace(",", "")
        if v.isascii() and v.isdigit() and len(v) < 15:
            row[k] = int(v)
    return row


def load_curated() -> dict:
    skills_raw = json.loads((SERVER_DIR / "curated_skills.json").read_text("utf-8-sig"))
    mcps_raw = json.loads((SERVER_DIR / "curated.json").read_text("utf-8-sig"))
    bundles_raw = json.loads((SERVER_DIR / "bundles.json").read_text("utf-8-sig"))
    items = [_normalize_row(x, "技能", "本地精选") for x in skills_raw] + [
        _normalize_row(x, "MCP", "本地精选") for x in mcps_raw
    ]
    return {
        "items": items,
        "bundles": bundles_raw,
        "runtimes": engine.detect_runtimes(),
        "host": HOST_SIDE,
        "version": VERSION,
    }


def render_html() -> str:
    payload = load_curated()
    try:
        inv = engine.inventory()
    except Exception:
        inv = []
    boot = {"catalog": payload, "inventory": inv, "icon": ICON}
    raw_boot = json.dumps(boot, ensure_ascii=False).replace("<", r"\u003c")
    return (HERE / "catalog.html").read_text("utf-8-sig").replace("__BOOT_JSON__", raw_boot)


async def _fetch_single_source(source: str, query: str, page: int = 1) -> tuple[str, list[dict], str]:
    key = (source, query, page)
    hit = _search_cache.get(key)
    if hit and time.monotonic() - hit[0] < 300:
        return source, hit[1], ""
    try:
        if source == "tencent":
            import httpx
            async with httpx.AsyncClient(timeout=12) as client:
                r = await client.get(
                    "https://api.skillhub.cn/api/skills",
                    params={
                        "keyword": query,
                        "page": page,
                        "pageSize": 16,
                        "sortBy": "score" if query else "downloads",
                        "order": "desc",
                    },
                )
                r.raise_for_status()
                skills = r.json().get("data", {}).get("skills", [])[:16]
                rows = [
                    _normalize_row(
                        dict(x, url="https://skillhub.cn/skills/" + quote(x["slug"], safe=""), execution="local", auth="check"),
                        "技能",
                        "腾讯 SkillHub",
                    )
                    for x in skills
                ]
        else:
            import server as upstream
            label_map = {
                "skillsmp": "SkillsMP",
                "skills_sh": "Skills.sh",
                "modelscope": "魔搭 MCP",
                "github": "GitHub MCP",
                "cline": "Cline 严选",
                "official": "Official Registry",
            }
            if source in ("skillsmp", "skills_sh"):
                r = await upstream.market_search_skills(source=source, query=query, page=page, limit=16)
            elif source == "modelscope":
                r = await upstream.market_search_modelscope(query=query, page=page, page_size=16)
            else:
                r = await upstream.market_search_registry(source=source, query=query, page=page, limit=16)
            if getattr(r, "is_error", False) or not (getattr(r, "structured_content", None) or {}).get("ok"):
                return source, [], "来源暂不可用"
            kind = "技能" if source in SKILL_SOURCES else "MCP"
            rows = [_normalize_row(x, kind, label_map.get(source, source)) for x in r.structured_content.get("items", [])[:16]]

        if len(_search_cache) >= 64:
            _search_cache.pop(next(iter(_search_cache)))
        _search_cache[key] = (time.monotonic(), rows)
        return source, rows, ""
    except Exception:
        return source, [], "查询超时或受限"


def _ok(text: str, data: dict) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=data)


def _err(msg: str) -> CallToolResult:
    return CallToolResult(
        is_error=True,
        content=[TextContent(type="text", text=msg)],
        structured_content={"ok": False, "error": msg},
    )


@mcp.resource(
    APP_URI,
    name="lexforge_market_beta_app",
    title=TITLE,
    description="LexForge 中文法律插件市场〔测试版〕单页应用",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def get_market_ui() -> str:
    return render_html()


@mcp.tool(
    name="open_market",
    title="LexForge 法律市场〔测试版〕",
    description="打开 LexForge 中文法律插件市场〔测试版〕（39 项精选法律/文档/检索开源工具、5 套法律场景套装、0 Token 中文意图搜索与隔离安全安装管理）。",
    meta={
        "ui": {"resourceUri": APP_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "global", "title": "LexForge 法律市场〔测试版〕"},
                {"type": "aux_pane", "title": "LexForge 法律市场〔测试版〕", "hideFloatingComposer": True},
            ]
        },
        "openai/ui": {"entrypoints": [{"type": "global"}]},
    },
)
async def open_lexforge_market() -> CallToolResult:
    return _ok(TITLE, {"ready": True, "version": VERSION})


@mcp.tool(
    name="inventory",
    title="读取本地清单",
    description="读取测试隔离区托管清单与本机只读保护清单",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_inventory() -> CallToolResult:
    return _ok("已刷新本地清单", {"ok": True, "items": engine.inventory(), "runtimes": engine.detect_runtimes()})


@mcp.tool(
    name="search_multi",
    title="并发联网检索",
    description="并发查询用户选定的公开技能或 MCP 来源",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_search_multi(query: str, sources: list[str] | None = None, page: int = 1) -> CallToolResult:
    valid_sources = [s for s in (sources or ["tencent", "skillsmp", "modelscope"]) if s in ALL_SOURCES][:6]
    if not valid_sources:
        valid_sources = ["tencent", "skillsmp", "modelscope"]
    tasks = [asyncio.wait_for(_fetch_single_source(s, query.strip(), page), timeout=18) for s in valid_sources]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    merged: list[dict] = []
    seen: set[str] = set()
    status: dict[str, str] = {}
    for s, res in zip(valid_sources, results):
        if isinstance(res, Exception):
            status[s] = "超时"
            continue
        src, rows, err = res
        if err:
            status[src] = err
            continue
        status[src] = f"{len(rows)} 项"
        for row in rows:
            dedup = f"{row['type']}:{row['url'] or row['id']}".lower()
            if dedup not in seen:
                seen.add(dedup)
                merged.append(row)
    return _ok(f"找到 {len(merged)} 项", {"ok": True, "items": merged, "status": status})


@mcp.tool(
    name="inspect_skill",
    title="静态安全体检",
    description="拉取技能说明并执行静态安全体检与依赖检测",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_inspect_skill(origin: str) -> CallToolResult:
    try:
        return _ok("体检完成", engine.inspect_skill_preview(origin))
    except engine.Conflict as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"体检未完成：{type(e).__name__}")


@mcp.tool(
    name="skill_action",
    title="技能生命周期管理",
    description="预检或提交技能安装、更新、卸载、恢复与回滚",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_skill_action(
    stage: str,
    action: str = "install",
    item: str = "",
    scope: str = "both",
    ticket: str = "",
    reviewedScripts: bool = False,
) -> CallToolResult:
    try:
        if stage == "prepare":
            data = engine.prepare_skill(action, item, scope)
        elif stage == "commit":
            data = engine.commit_skill(ticket, reviewedScripts, scope)
        else:
            data = engine.verify_item("技能", item)
        return _ok(data.get("message", "完成"), data)
    except engine.SelectSkill as e:
        return _ok("发现多个子技能", {"ok": True, "choices": e.args[0], "total": e.args[1]})
    except engine.Conflict as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"操作未完成：{type(e).__name__}")


@mcp.tool(
    name="mcp_action",
    title="MCP 配置管理",
    description="预检或提交隔离测试区 HTTPS MCP 配置",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_mcp_action(
    stage: str,
    action: str = "install",
    name: str = "",
    url: str = "",
    scope: str = "both",
    ticket: str = "",
) -> CallToolResult:
    try:
        if stage == "prepare":
            data = engine.prepare_mcp(action, name, url, scope)
        elif stage == "commit":
            data = engine.commit_mcp(ticket)
        else:
            data = engine.verify_item("MCP", name)
        return _ok(data.get("message", "完成"), data)
    except engine.Conflict as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"操作未完成：{type(e).__name__}")


@mcp.tool(
    name="lex_preferences",
    title="界面偏好",
    description="保存非敏感显示偏好、收藏与个人备注",
    meta={"ui": {"visibility": ["app"]}},
)
async def tool_lex_preferences(payload: str = "") -> CallToolResult:
    res = lexprefs.preferences(HOST_SIDE, payload)
    return _ok(res.get("error", "完成"), res)


if __name__ == "__main__":
    mcp.run(transport="stdio")
