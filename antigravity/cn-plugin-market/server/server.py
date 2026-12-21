"""LexForge · 中文法律插件市场（Antigravity MCP App）后端服务。

提供：
1. 挂载于左侧边栏（global）与右侧辅助面板（aux_pane）的「LexForge · 中文法律插件市场」交互界面；
2. 精选国内法律、企业尽调、文本处理与办公协同 MCP 目录；
3. 实时在线检索魔搭（ModelScope）MCP 广场与全球官方 MCP Registry；
4. 智能解析配置模板（支持将 mcp-remote 转为免 Node 云端直连 Streamable HTTP）；
5. 一键在 ~/.gemini/config/plugins/ 生成、编辑与卸载标准 Antigravity 本地插件。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

import inspector
import skills_hub

PAIR_DIR=Path.home()/'.zh-assist/market'
def pair_run(action,item):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import market_pair
    market_pair.SIDE='Gemini'
    return market_pair.run(action,item)

APP_URI = "ui://cn-plugin-market/app.html"
SELF_PLUGIN_DIR = "cn-plugin-market"
PROTECTED_DIRS = {"cn-plugin-market", "gemini-api", "swarm"}

SERVER_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SERVER_DIR.parent
UI_DIR = SERVER_DIR / "ui"
CURATED_PATH = SERVER_DIR / "curated.json"
PLUGINS_ROOT = Path.home() / ".gemini" / "config" / "plugins"

MODELSCOPE_BASE = "https://www.modelscope.cn"
OFFICIAL_REGISTRY_BASE = "https://registry.modelcontextprotocol.io/v0.1"
GITHUB_MCP_REGISTRY_BASE = "https://api.mcp.github.com/v0.1"
CLINE_MARKET_URL = "https://api.cline.bot/v1/mcp/marketplace"

HTTP_HEADERS = {
    "User-Agent": "Antigravity-CN-Plugin-Market/1.3",
    "Accept": "application/json",
}

# 用于缓存拼装后的基础 HTML 模板、运行时、精选清单、Cline 严选目录与高频搜索结果
_html_cache: dict[str, Any] = {"mtime": 0.0, "tpl": ""}
_runtime_cache: dict[str, Any] = {"data": None}
_curated_cache: dict[str, Any] = {"mtime": 0.0, "items": None}
_cline_cache: dict[str, Any] = {"ts": 0.0, "items": []}
_search_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_shared_http_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    """复用长连接 HTTP 客户端池，避免重复建立 TLS 连接。"""
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        _shared_http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(16.0, connect=8.0),
            headers=HTTP_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=16, max_connections=32),
        )
    return _shared_http_client


async def _http_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    """带 1 次瞬断自动重试的 HTTP 请求，显著提升国际市场接口稳定性。"""
    client = _get_http_client()
    for attempt in range(2):
        try:
            resp = await client.request(method, url, **kwargs)
            resp.raise_for_status()
            return resp
        except (httpx.TransportError, httpx.TimeoutException):
            if attempt == 0:
                await asyncio.sleep(0.35)
                continue
            raise
    raise RuntimeError("HTTP request exhausted retries")


def _search_cache_get(key: str, ttl: float = 120.0) -> dict[str, Any] | None:
    hit = _search_cache.get(key)
    if hit and (time.monotonic() - hit[0]) < ttl:
        return hit[1]
    return None


def _search_cache_set(key: str, val: dict[str, Any]) -> None:
    if len(_search_cache) >= 64:
        oldest = min(_search_cache.items(), key=lambda kv: kv[1][0])[0]
        _search_cache.pop(oldest, None)
    _search_cache[key] = (time.monotonic(), val)

# 当前市场数据目录（通过 --data-dir 传入）
_DATA_DIR: Path = PLUGIN_ROOT / "data"

mcp = MCPServer("cn-plugin-market")


# ---------------------------------------------------------------------------
# 工具函数：运行时检测、命名规范、SVG 图标生成、配置智能解析
# ---------------------------------------------------------------------------


def _detect_runtime(force: bool = False) -> dict[str, Any]:
    """检测本机可用的 MCP 运行时环境（带进程级缓存）。"""
    if not force and _runtime_cache["data"] is not None:
        return _runtime_cache["data"]
    bins = {}
    for cmd in ("uv", "uvx", "python", "node", "npx"):
        path = shutil.which(cmd)
        # 过滤 Windows Store 占位别名（不存在真实 Python 时常指向 WindowsApps）
        if path and "WindowsApps" in path and cmd in ("python", "python3"):
            path = None
        bins[cmd] = {"available": bool(path), "path": path or ""}
    res = {
        "platform": sys.platform,
        "plugins_root": str(PLUGINS_ROOT),
        "skills_root": str(skills_hub.SKILLS_ROOT),
        "runtimes": bins,
    }
    _runtime_cache["data"] = res
    return res


def _slugify_dir_name(raw: str, prefix: str = "cn-") -> str:
    """将来源 ID 或名称转换为符合 Antigravity 规范的小写 kebab-case 目录名。"""
    text = (raw or "").strip().lower()
    text = text.replace("@", "").replace("/", "-").replace("_", "-")
    text = re.sub(r"[^a-z0-9-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    if not text:
        digest = hashlib.sha1((raw or str(time.time())).encode("utf-8")).hexdigest()[:8]
        text = f"plugin-{digest}"
    if prefix and not text.startswith(prefix):
        text = f"{prefix}{text}"
    text = text[:48].rstrip("-")
    if text in PROTECTED_DIRS:
        text = f"user-{text}"
    return text


def _safe_server_key(raw: str) -> str:
    """生成合法的 MCP Server 键名（仅保留字母、数字、连字符和下划线）。"""
    text = (raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9_-]+", "-", text).strip("-_")
    return text[:32] or "server"


def _generate_plugin_svg(display_name: str, seed: str) -> str:
    """为安装的插件生成高对比度、深浅色主题均清晰可读的 SVG 徽章图标。"""
    palettes = [
        ("#2563EB", "#4F46E5"),
        ("#0D9488", "#0284C7"),
        ("#7C3AED", "#DB2777"),
        ("#D97706", "#DC2626"),
        ("#059669", "#0891B2"),
        ("#4F46E5", "#0EA5E9"),
    ]
    idx = int(hashlib.md5(seed.encode("utf-8")).hexdigest(), 16) % len(palettes)
    c1, c2 = palettes[idx]
    label = (display_name or "M").strip()
    ch = label[0].upper() if label else "M"
    # XML 转义
    ch = ch.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128" fill="none">\n'
        "  <defs>\n"
        '    <linearGradient id="g" x1="12" y1="12" x2="116" y2="116" gradientUnits="userSpaceOnUse">\n'
        f'      <stop offset="0%" stop-color="{c1}"/>\n'
        f'      <stop offset="100%" stop-color="{c2}"/>\n'
        "    </linearGradient>\n"
        "  </defs>\n"
        '  <rect x="12" y="12" width="104" height="104" rx="26" fill="url(#g)"/>\n'
        '  <rect x="13" y="13" width="102" height="102" rx="25" stroke="rgba(255,255,255,0.22)" stroke-width="2"/>\n'
        f'  <text x="64" y="80" text-anchor="middle" fill="#FFFFFF" font-size="52" font-weight="700" '
        'font-family="system-ui, -apple-system, Microsoft YaHei, sans-serif">'
        f"{ch}</text>\n"
        "</svg>\n"
    )


def _load_curated() -> list[dict[str, Any]]:
    """读取精选国内插件清单（带 mtime 缓存）。"""
    if not CURATED_PATH.exists():
        return []
    try:
        mt = CURATED_PATH.stat().st_mtime
        if _curated_cache["items"] is not None and _curated_cache["mtime"] == mt:
            return [dict(x) for x in _curated_cache["items"]]
        items = json.loads(CURATED_PATH.read_text(encoding="utf-8"))
        _curated_cache["mtime"] = mt
        _curated_cache["items"] = items
        return [dict(x) for x in items]
    except Exception:
        return []


def _scan_installed_plugins() -> list[dict[str, Any]]:
    """扫描 ~/.gemini/config/plugins/ 下的所有本地插件。"""
    if not PLUGINS_ROOT.exists():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(PLUGINS_ROOT.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        manifest_path = entry / "plugin.json"
        if not manifest_path.exists():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {"name": entry.name}

        mcp_path = entry / "mcp_config.json"
        mcp_servers: dict[str, Any] = {}
        if mcp_path.exists():
            try:
                mcp_raw = json.loads(mcp_path.read_text(encoding="utf-8"))
                mcp_servers = mcp_raw.get("mcpServers", {}) if isinstance(mcp_raw, dict) else {}
            except Exception:
                mcp_servers = {}

        meta_path = entry / ".cn_market_meta.json"
        market_meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                market_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                market_meta = {}

        skills_dir = entry / "skills"
        skill_names = []
        if skills_dir.exists():
            for s in skills_dir.iterdir():
                if s.is_dir() and (s / "SKILL.md").exists():
                    skill_names.append(s.name)

        sidecars_dir = entry / "sidecars"
        has_sidecar = sidecars_dir.exists() and any(sidecars_dir.iterdir())

        items.append(
            {
                "dir": entry.name,
                "path": str(entry),
                "name": manifest.get("name") or entry.name,
                "display_name": manifest.get("displayName") or manifest.get("name") or entry.name,
                "description": manifest.get("description") or "",
                "version": manifest.get("version") or "",
                "homepage": manifest.get("homepage") or market_meta.get("homepage") or "",
                "managed_by_market": bool(market_meta.get("managed_by_market")),
                "protected": entry.name in PROTECTED_DIRS,
                "source": market_meta.get("source") or ("builtin_or_manual" if not market_meta else ""),
                "source_id": market_meta.get("source_id") or "",
                "installed_at": market_meta.get("installed_at") or "",
                "mcp_servers": mcp_servers,
                "mcp_count": len(mcp_servers),
                "skills": skill_names,
                "has_sidecar": has_sidecar,
            }
        )
    return items


def _installed_source_map(installed: list[dict[str, Any]]) -> dict[str, str]:
    """构建 source_id -> plugin_dir 映射，便于前端卡片展示「已安装」状态。"""
    mapping: dict[str, str] = {}
    for item in installed:
        sid = item.get("source_id")
        if sid:
            mapping[sid] = item["dir"]
        mapping[item["dir"]] = item["dir"]
    return mapping


def _extract_mcp_remote_http(command: str, args: list[Any]) -> dict[str, Any] | None:
    """识别 `npx -y mcp-remote <url> --header Key:Value` 模式并转为原生 Streamable HTTP。"""
    str_args = [str(a) for a in (args or [])]
    if "mcp-remote" not in str_args and "mcp-remote" not in (command or ""):
        return None
    url = ""
    headers: dict[str, str] = {}
    i = 0
    while i < len(str_args):
        token = str_args[i]
        if token.startswith("http://") or token.startswith("https://"):
            url = token
        elif token in ("--header", "-H") and i + 1 < len(str_args):
            hdr = str_args[i + 1]
            if ":" in hdr:
                k, v = hdr.split(":", 1)
                headers[k.strip()] = v.strip()
            i += 1
        i += 1
    if not url:
        return None
    return {"server_url": url, "headers": headers}


def _parse_modelscope_server_config(detail: dict[str, Any]) -> dict[str, Any]:
    """将魔搭服务器详情中的 server_config 与 env_schema 解析为前端可直接渲染的安装草稿。"""
    raw_cfg = detail.get("server_config")
    configs: list[dict[str, Any]] = []
    if isinstance(raw_cfg, list):
        configs = [c for c in raw_cfg if isinstance(c, dict)]
    elif isinstance(raw_cfg, dict) and raw_cfg:
        configs = [raw_cfg]

    env_schema = detail.get("env_schema") if isinstance(detail.get("env_schema"), dict) else {}
    schema_props = env_schema.get("properties") if isinstance(env_schema.get("properties"), dict) else {}
    schema_required = set(env_schema.get("required") or [])

    fields: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for key, spec in schema_props.items():
        if not isinstance(spec, dict):
            continue
        seen_keys.add(key)
        fields.append(
            {
                "key": key,
                "label": key,
                "description": spec.get("description") or "",
                "default": str(spec.get("default") or ""),
                "required": key in schema_required,
                "target": "env",
            }
        )

    # 优先选择 Streamable HTTP 配置，其次选可转换为 HTTP 的 mcp-remote，再次选第一个 stdio
    chosen_entry: tuple[str, dict[str, Any], str] | None = None
    all_entries: list[tuple[str, dict[str, Any], str]] = []
    for block in configs:
        transport = str(block.get("transport") or "").lower()
        mcp_map = block.get("mcpServers") if isinstance(block.get("mcpServers"), dict) else {}
        for skey, sval in mcp_map.items():
            if isinstance(sval, dict):
                all_entries.append((skey, sval, transport))

    for entry in all_entries:
        _, sval, tr = entry
        if sval.get("url") or sval.get("serverUrl") or "http" in tr:
            chosen_entry = entry
            break
    if chosen_entry is None and all_entries:
        chosen_entry = all_entries[0]

    result: dict[str, Any] = {
        "transport": "http",
        "server_key": _safe_server_key(detail.get("id") or detail.get("name") or "mcp-server"),
        "server_url": "",
        "headers": {},
        "command": "",
        "args": [],
        "env": {},
        "fields": fields,
        "converted_from_mcp_remote": False,
        "runtime_warning": "",
        "raw_configs": configs,
    }

    if chosen_entry is None:
        return result

    skey, sval, tr = chosen_entry
    result["server_key"] = _safe_server_key(skey or detail.get("id") or "server")

    # 情况 1：原生远程 URL
    url = sval.get("serverUrl") or sval.get("url") or ""
    if url:
        result["transport"] = "http"
        result["server_url"] = str(url)
        hdrs = sval.get("headers") if isinstance(sval.get("headers"), dict) else {}
        result["headers"] = {str(k): str(v) for k, v in hdrs.items()}
        if "sse" in tr and "http" not in tr:
            result["runtime_warning"] = (
                "该服务标注为旧版 SSE 协议，Antigravity 原生支持 Streamable HTTP（通常端点为 /mcp）；"
                "如果直连失败，可在魔搭详情页确认是否有 Streamable HTTP 端点，或使用 npx mcp-remote 桥接。"
            )
        return result

    # 情况 2：Stdio 命令（先检查是否可以智能转为免 Node 云端直连）
    cmd = str(sval.get("command") or "")
    args = [str(a) for a in (sval.get("args") or [])]
    env_map = sval.get("env") if isinstance(sval.get("env"), dict) else {}

    remote_conv = _extract_mcp_remote_http(cmd, args)
    if remote_conv:
        result["transport"] = "http"
        result["server_url"] = remote_conv["server_url"]
        result["headers"] = remote_conv["headers"]
        result["converted_from_mcp_remote"] = True
        # 将引用了 ${VAR} 的 header 变量映射到表单字段
        for h_key, h_val in remote_conv["headers"].items():
            m = re.findall(r"\$\{([^}]+)\}", h_val)
            for var_name in m:
                matched = next((f for f in fields if f["key"] == var_name), None)
                if matched:
                    matched["target"] = "header_var"
                    matched["header_name"] = h_key
                    matched["header_template"] = h_val
                else:
                    fields.append(
                        {
                            "key": var_name,
                            "label": f"{h_key}（{var_name}）",
                            "description": f"将填入请求头 {h_key}",
                            "default": "",
                            "required": True,
                            "target": "header_var",
                            "header_name": h_key,
                            "header_template": h_val,
                        }
                    )
        return result

    # 普通 Stdio 配置
    result["transport"] = "stdio"
    result["command"] = cmd
    result["args"] = args
    result["env"] = {str(k): str(v) for k, v in env_map.items()}
    for k, v in env_map.items():
        if k not in seen_keys:
            fields.append(
                {
                    "key": str(k),
                    "label": str(k),
                    "description": "",
                    "default": str(v),
                    "required": False,
                    "target": "env",
                }
            )
    if cmd in ("npx", "node") and not shutil.which(cmd):
        result["runtime_warning"] = (
            f"该插件依赖本地 {cmd}（Node.js），当前系统未检测到 {cmd}。"
            "如需使用此类本地插件，请先安装 Node.js LTS（nodejs.org），或优先选择「云端直连」类插件。"
        )
    elif cmd in ("python", "python3") and not shutil.which("python"):
        result["runtime_warning"] = (
            "该插件依赖本地 Python 源码仓库，安装前需确认本地脚本路径，并可改用本机 uv run 方式启动。"
        )
    return result


# ---------------------------------------------------------------------------
# UI 资源：离线拼装单文件 HTML（内联 @modelcontextprotocol/ext-apps SDK）
# ---------------------------------------------------------------------------


def _build_initial_payload(tab: str = "skills", query: str = "", force_runtime: bool = False) -> dict[str, Any]:
    installed = _scan_installed_plugins()
    curated = _load_curated()
    runtime = _detect_runtime(force=force_runtime)
    installed_map = _installed_source_map(installed)
    for c in curated:
        c["installed_dir"] = installed_map.get(c["id"], "")

    installed_skills = skills_hub.scan_installed_skills()
    curated_skills = skills_hub.load_curated_skills()
    sk_map = skills_hub.installed_skill_map(installed_skills)
    for cs in curated_skills:
        cs["installed_dir"] = (
            sk_map.get(cs.get("id", ""))
            or sk_map.get((cs.get("github_url") or "").rstrip("/"))
            or sk_map.get(cs.get("skill_dir", ""), "")
        )
    return {
        "initial_tab": tab or "skills",
        "initial_query": query or "",
        "runtime": runtime,
        "curated": curated,
        "installed": installed,
        "curated_skills": curated_skills,
        "installed_skills": installed_skills,
    }


def _build_base_html_template() -> str:
    """读取 index.html 并内联打包好的官方 ext-apps SDK，做到零外网依赖与默认 CSP 兼容。"""
    index_path = UI_DIR / "index.html"
    sdk_path = UI_DIR / "app-with-deps.js"
    mtime = max(
        index_path.stat().st_mtime if index_path.exists() else 0.0,
        sdk_path.stat().st_mtime if sdk_path.exists() else 0.0,
    )
    if _html_cache["tpl"] and _html_cache["mtime"] == mtime:
        return _html_cache["tpl"]

    html = index_path.read_text(encoding="utf-8")
    sdk_js = sdk_path.read_text(encoding="utf-8")

    export_match = re.search(r"export\s*\{([^}]+)\}\s*;?\s*$", sdk_js)
    if not export_match:
        raise RuntimeError("无法解析 app-with-deps.js 导出声明")

    pairs = []
    for item in export_match.group(1).split(","):
        item = item.strip()
        if not item:
            continue
        if " as " in item:
            local_name, exported_name = [p.strip() for p in item.split(" as ", 1)]
            pairs.append(f"{exported_name}:{local_name}")
        else:
            pairs.append(f"{item}:{item}")

    sdk_inline = (
        sdk_js[: export_match.start()]
        + "\nconst __MCP_APPS_SDK__ = {"
        + ",".join(pairs)
        + "};\n"
    )
    sdk_inline = sdk_inline.replace("</script>", "<\\/script>")

    tpl = html.replace("/*__MCP_APPS_SDK__*/", sdk_inline, 1)
    _html_cache["mtime"] = mtime
    _html_cache["tpl"] = tpl
    return tpl


def _build_app_html() -> str:
    tpl = _build_base_html_template()
    boot = json.dumps(_build_initial_payload(), ensure_ascii=False).replace("</", "<\\/")
    return tpl.replace("/*__BOOTSTRAP_JSON__*/", boot, 1)


@mcp.resource(
    APP_URI,
    name="cn_plugin_market_app",
    title="LexForge · 中文法律插件市场界面",
    description="Antigravity 中文插件 / MCP 市场交互式单页应用",
    mime_type="text/html;profile=mcp-app",
    meta={
        "ui": {
            "prefersBorder": False,
            "csp": {
                "resourceDomains": [
                    "https://resources.modelscope.cn",
                    "https://*.modelscope.cn",
                    "https://avatars.githubusercontent.com",
                ]
            },
        }
    },
)
def get_market_ui() -> str:
    return _build_app_html()


# ---------------------------------------------------------------------------
# MCP 工具：主入口 + 搜索 + 详情 + 安装/编辑/卸载 + 环境检查
# ---------------------------------------------------------------------------


@mcp.tool(
    name="open_market",
    title="LexForge · 中文法律插件市场",
    description="打开 Antigravity 中文插件与技能市场（支持精选法律/文本 Skills 与 MCP、腾讯 SkillHub、SkillsMP/Skills.sh、魔搭 MCP 广场、GitHub 官方 MCP、Cline 严选市场与安装前质量安全体检）。",
    meta={
        "ui": {"resourceUri": APP_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "global", "title": "LexForge · 中文法律插件市场"},
                {"type": "aux_pane", "title": "LexForge · 中文法律插件市场"},
            ]
        },
    },
)
async def open_market(tab: str = "skills", query: str = "") -> CallToolResult:
    """打开中文插件与技能市场页面并返回初始数据。"""
    payload = _build_initial_payload(tab=tab, query=query, force_runtime=False)
    summary = (
        f"已打开「LexForge · 中文法律插件市场」（含 Agent Skills 技能市场）。精选 MCP {len(payload['curated'])} 项、"
        f"精选技能 {len(payload['curated_skills'])} 项，本机已安装 {len(payload['installed'])} 个插件、{len(payload['installed_skills'])} 个个人技能。"
    )
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structured_content=payload,
    )


@mcp.tool(
    name="market_search_modelscope",
    title="搜索魔搭 MCP 广场",
    description="在线实时搜索魔搭社区（ModelScope）MCP 广场上的中文与国际 MCP 服务。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_search_modelscope(
    query: str = "",
    category: str = "",
    is_hosted: bool | None = None,
    page: int = 1,
    page_size: int = 18,
) -> CallToolResult:
    """调用魔搭开放接口实时搜索 MCP 广场。"""
    url = f"{MODELSCOPE_BASE}/openapi/v1/mcp/servers"
    filter_obj: dict[str, Any] = {}
    if category:
        filter_obj["category"] = category
    if is_hosted is not None:
        filter_obj["is_hosted"] = is_hosted

    payload = {
        "filter": filter_obj,
        "page_number": max(1, int(page)),
        "page_size": max(1, min(30, int(page_size))),
        "search": (query or "").strip(),
    }

    cache_key = f"ms|{payload['search'].lower()}|{category}|{is_hosted}|{payload['page_number']}|{payload['page_size']}"
    cached = _search_cache_get(cache_key)
    if cached is not None:
        installed_map = _installed_source_map(_scan_installed_plugins())
        out = dict(cached)
        out["items"] = [{**it, "installed_dir": installed_map.get(it["id"], "")} for it in cached["items"]]
        out["cached"] = True
        return CallToolResult(
            content=[TextContent(type="text", text=f"魔搭 MCP 广场搜索「{query or '全部'}」命中热缓存（{len(out['items'])} 项）。")],
            structured_content=out,
        )

    try:
        resp = await _http_request("PUT", url, json=payload)
        body = resp.json()
    except Exception as exc:
        err = f"连接魔搭 MCP 广场失败：{exc}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err, "items": [], "total": 0},
            is_error=True,
        )

    data = body.get("data") or {}
    raw_list = data.get("mcp_server_list") or []
    total = int(data.get("total_count") or len(raw_list))
    installed_map = _installed_source_map(_scan_installed_plugins())

    items = []
    for s in raw_list:
        sid = str(s.get("id") or "")
        locales = s.get("locales") if isinstance(s.get("locales"), dict) else {}
        zh = locales.get("zh") if isinstance(locales.get("zh"), dict) else {}
        en = locales.get("en") if isinstance(locales.get("en"), dict) else {}
        name = zh.get("name") or s.get("chinese_name") or s.get("name") or sid
        desc = zh.get("description") or s.get("description") or en.get("description") or "暂无简介，点击查看详情"
        items.append(
            {
                "id": sid,
                "source": "modelscope",
                "name": name,
                "subtitle": desc[:160],
                "tags": s.get("tags") or [],
                "categories": s.get("categories") or [],
                "logo_url": s.get("logo_url") or "",
                "view_count": int(s.get("view_count") or 0),
                "is_hosted": bool(s.get("is_hosted")),
                "is_verified": bool(s.get("is_verified")),
                "modelscope_url": f"{MODELSCOPE_BASE}/mcp/servers/{sid}",
                "installed_dir": installed_map.get(sid, ""),
            }
        )

    result_obj = {
        "ok": True,
        "query": query,
        "page": payload["page_number"],
        "page_size": payload["page_size"],
        "total": total,
        "has_more": (payload["page_number"] * payload["page_size"]) < total,
        "items": items,
    }
    _search_cache_set(cache_key, result_obj)
    text = f"魔搭 MCP 广场搜索「{query or '全部'}」共找到 {total} 个结果，当前返回第 {page} 页（{len(items)} 项）。"
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=result_obj,
    )


def _parse_registry_packages_draft(
    sid: str,
    remotes: list[Any],
    packages: list[Any],
) -> dict[str, Any]:
    """将 GitHub / Official MCP Registry 的 remotes 与 packages 解析为可直接填写的安装草稿。"""
    skey = _safe_server_key(sid.split("/")[-1] or sid)
    http_remote = next(
        (
            r
            for r in (remotes or [])
            if isinstance(r, dict)
            and r.get("url")
            and "sse" not in str(r.get("type", "")).lower()
        ),
        None,
    )
    if http_remote:
        headers: dict[str, str] = {}
        fields: list[dict[str, Any]] = []
        for h in http_remote.get("headers") or []:
            if not isinstance(h, dict) or not h.get("name"):
                continue
            hname = str(h["name"])
            hval = str(h.get("value") or h.get("default") or "")
            headers[hname] = hval
            if h.get("isRequired") or h.get("isSecret") or not hval:
                fields.append(
                    {
                        "key": hname,
                        "label": hname,
                        "description": str(h.get("description") or f"将填入请求头 {hname}"),
                        "default": hval,
                        "required": bool(h.get("isRequired")),
                        "target": "header",
                    }
                )
        return {
            "transport": "http",
            "server_key": skey,
            "server_url": str(http_remote["url"]),
            "headers": headers,
            "command": "",
            "args": [],
            "env": {},
            "fields": fields,
            "converted_from_mcp_remote": False,
            "runtime_warning": "",
        }

    # 没有云端 HTTP 时，优先选 pypi/uvx（本机开箱即用），其次选 npm/npx
    pkg_list = [p for p in (packages or []) if isinstance(p, dict)]
    chosen_pkg = next(
        (
            p
            for p in pkg_list
            if "pypi" in str(p.get("registryType") or p.get("registry_name") or "").lower()
            or str(p.get("runtimeHint") or "").lower() == "uvx"
        ),
        None,
    )
    if chosen_pkg is None:
        chosen_pkg = next(
            (
                p
                for p in pkg_list
                if "npm" in str(p.get("registryType") or p.get("registry_name") or "").lower()
                or str(p.get("runtimeHint") or "").lower() == "npx"
            ),
            pkg_list[0] if pkg_list else None,
        )

    if chosen_pkg:
        reg_type = str(chosen_pkg.get("registryType") or chosen_pkg.get("registry_name") or "").lower()
        hint = str(chosen_pkg.get("runtimeHint") or "").lower()
        pkg_id = str(chosen_pkg.get("identifier") or chosen_pkg.get("name") or "")
        env_fields: list[dict[str, Any]] = []
        env_map: dict[str, str] = {}
        for ev in chosen_pkg.get("environmentVariables") or []:
            if not isinstance(ev, dict) or not ev.get("name"):
                continue
            ek = str(ev["name"])
            edef = str(ev.get("default") or "")
            if edef:
                env_map[ek] = edef
            env_fields.append(
                {
                    "key": ek,
                    "label": ek,
                    "description": str(ev.get("description") or ""),
                    "default": edef,
                    "required": bool(ev.get("isRequired")),
                    "target": "env",
                }
            )
        extra_pos_args = [
            str(pa["value"])
            for pa in (chosen_pkg.get("packageArguments") or [])
            if isinstance(pa, dict) and pa.get("type") == "positional" and pa.get("value")
        ]
        if "pypi" in reg_type or hint == "uvx":
            return {
                "transport": "stdio",
                "server_key": skey,
                "server_url": "",
                "headers": {},
                "command": "uvx",
                "args": ([pkg_id] + extra_pos_args) if pkg_id else extra_pos_args,
                "env": env_map,
                "fields": env_fields,
                "converted_from_mcp_remote": False,
                "runtime_warning": "",
            }
        if "npm" in reg_type or hint == "npx":
            warn = (
                "该包需要本地 Node.js (npx)，当前系统未检测到 npx；建议先安装 Node.js LTS 或选择 uvx/云端 HTTP 插件。"
                if not shutil.which("npx")
                else ""
            )
            return {
                "transport": "stdio",
                "server_key": skey,
                "server_url": "",
                "headers": {},
                "command": "npx",
                "args": (["-y", pkg_id] + extra_pos_args) if pkg_id else extra_pos_args,
                "env": env_map,
                "fields": env_fields,
                "converted_from_mcp_remote": False,
                "runtime_warning": warn,
            }

    return {
        "transport": "http",
        "server_key": skey,
        "server_url": "",
        "headers": {},
        "command": "",
        "args": [],
        "env": {},
        "fields": [],
        "converted_from_mcp_remote": False,
        "runtime_warning": "",
    }


def _extract_draft_from_readme(readme: str, fallback_key: str) -> dict[str, Any]:
    """从 GitHub README.md 中智能提取 mcpServers JSON 或 uvx/npx 启动命令，生成安装草稿。"""
    skey = _safe_server_key(fallback_key)
    for m in re.finditer(r"```(?:jsonc?|javascript)?\s*\r?\n([\s\S]*?)```", readme or "", re.I):
        block = m.group(1).strip()
        if not any(k in block for k in ('"mcpServers"', '"command"', '"serverUrl"', '"url"')):
            continue
        # 清理 README 中常见的单行 // 注释与尾逗号
        cleaned = re.sub(r"(?m)^\s*//.*$", "", block)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        try:
            obj = json.loads(cleaned)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if isinstance(obj.get("mcpServers"), dict) and obj["mcpServers"]:
            return _parse_modelscope_server_config(
                {"id": fallback_key, "server_config": [{"mcpServers": obj["mcpServers"]}]}
            )
        if any(k in obj for k in ("command", "url", "serverUrl")):
            return _parse_modelscope_server_config(
                {"id": fallback_key, "server_config": [{"mcpServers": {skey: obj}}]}
            )

    # 兜底扫描常见 uvx / npx 安装命令
    m_uvx = re.search(r"\buvx\s+([a-zA-Z0-9._-]+)", readme or "")
    if m_uvx:
        return {
            "transport": "stdio",
            "server_key": skey,
            "server_url": "",
            "headers": {},
            "command": "uvx",
            "args": [m_uvx.group(1)],
            "env": {},
            "fields": [],
            "converted_from_mcp_remote": False,
            "runtime_warning": "",
        }
    m_npx = re.search(r"\bnpx\s+(?:-y\s+)?(@?[a-zA-Z0-9._/-]+)", readme or "")
    if m_npx:
        warn = (
            "README 推荐使用本地 npx，当前系统未检测到 Node.js/npx。"
            if not shutil.which("npx")
            else ""
        )
        return {
            "transport": "stdio",
            "server_key": skey,
            "server_url": "",
            "headers": {},
            "command": "npx",
            "args": ["-y", m_npx.group(1)],
            "env": {},
            "fields": [],
            "converted_from_mcp_remote": False,
            "runtime_warning": warn,
        }

    return {
        "transport": "http",
        "server_key": skey,
        "server_url": "",
        "headers": {},
        "command": "",
        "args": [],
        "env": {},
        "fields": [],
        "converted_from_mcp_remote": False,
        "runtime_warning": "未能从 README 自动提取标准 JSON 配置，请参考下方文档手动填写或打开 GitHub 主页查看。",
    }


async def _fetch_cline_catalog(force: bool = False) -> list[dict[str, Any]]:
    """拉取并缓存 Cline 官方严选 MCP 市场全量目录（约 199 项，TTL 10 分钟）。"""
    now = time.time()
    if not force and _cline_cache["items"] and (now - _cline_cache["ts"] < 600):
        return _cline_cache["items"]
    resp = await _http_request("GET", CLINE_MARKET_URL)
    data = resp.json()
    items = data if isinstance(data, list) else []
    _cline_cache["items"] = items
    _cline_cache["ts"] = now
    return items


@mcp.tool(
    name="market_search_registry",
    title="搜索国际多源 MCP 市场",
    description="在线检索魔搭之外的三大开放 MCP 市场：GitHub 官方 MCP（source='github'）、Cline 严选 199 项（source='cline'）与全球官方 MCP Registry（source='official'）。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_search_registry(
    query: str = "",
    limit: int = 18,
    cursor: str = "",
    source: str = "official",
    category: str = "",
    page: int = 1,
) -> CallToolResult:
    """检索 GitHub 官方 MCP / Cline 严选 / Official MCP Registry。"""
    src = (source or "official").strip().lower()
    lim = max(1, min(30, int(limit)))
    installed_map = _installed_source_map(_scan_installed_plugins())

    # 1. GitHub 官方 MCP Registry（含 Stars、协议、组织认证、README 与包信息）
    if src == "github":
        cache_key = f"gh|{query.strip().lower()}|{lim}|{cursor.strip()}"
        cached = _search_cache_get(cache_key)
        if cached is not None:
            out = dict(cached)
            out["items"] = [{**it, "installed_dir": installed_map.get(it["id"], "")} for it in cached["items"]]
            out["cached"] = True
            return CallToolResult(
                content=[TextContent(type="text", text=f"GitHub 官方 MCP 市场搜索「{query or '全部'}」命中热缓存（{len(out['items'])} 项）。")],
                structured_content=out,
            )

        params: dict[str, Any] = {"limit": lim}
        if query.strip():
            params["search"] = query.strip()
        if cursor.strip():
            params["cursor"] = cursor.strip()
        try:
            resp = await _http_request("GET", f"{GITHUB_MCP_REGISTRY_BASE}/servers", params=params)
            body = resp.json()
        except Exception as exc:
            err = f"连接 GitHub 官方 MCP 市场失败：{exc}"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "source": "github", "error": err, "items": []},
                is_error=True,
            )

        items = []
        for wrap in body.get("servers") or []:
            srv = wrap.get("server") if isinstance(wrap, dict) else None
            if not isinstance(srv, dict):
                continue
            sid = str(srv.get("name") or "")
            meta_pub = ((srv.get("_meta") or {}).get("io.modelcontextprotocol.registry/publisher-provided") or {})
            gh = meta_pub.get("github") if isinstance(meta_pub.get("github"), dict) else {}
            repo_obj = srv.get("repository") if isinstance(srv.get("repository"), dict) else {}
            remotes = srv.get("remotes") if isinstance(srv.get("remotes"), list) else []
            packages = srv.get("packages") if isinstance(srv.get("packages"), list) else []
            draft = _parse_registry_packages_draft(sid, remotes, packages)
            readme_raw = str(gh.get("readme") or "")
            readme_excerpt = readme_raw[:2400] + ("\n\n...（完整文档请点击右上角打开 GitHub 主页查看）" if len(readme_raw) > 2400 else "")
            github_url = str(repo_obj.get("url") or (f"https://github.com/{gh['nameWithOwner']}" if gh.get("nameWithOwner") else ""))
            items.append(
                {
                    "id": sid,
                    "source": "github_mcp",
                    "name": str(gh.get("displayName") or srv.get("title") or sid.split("/")[-1]),
                    "subtitle": str(srv.get("description") or "")[:180],
                    "version": str(srv.get("version") or ""),
                    "website_url": str(gh.get("homepageUrl") or srv.get("websiteUrl") or github_url),
                    "github_url": github_url,
                    "logo_url": str(gh.get("ownerAvatarUrl") or ""),
                    "stars": int(gh.get("stargazerCount") or 0),
                    "license": str(gh.get("license") or ""),
                    "is_verified": bool(gh.get("isInOrganization")),
                    "pushed_at": str(gh.get("pushedAt") or ""),
                    "language": str(gh.get("primaryLanguage") or ""),
                    "tags": (gh.get("topics") or [])[:4],
                    "remotes": remotes,
                    "packages": packages[:3],
                    "has_http_remote": draft.get("transport") == "http" and bool(draft.get("server_url")),
                    "http_url": draft.get("server_url") or "",
                    "readme_excerpt": readme_excerpt,
                    "draft": draft,
                    "installed_dir": installed_map.get(sid, ""),
                }
            )

        meta = body.get("metadata") or {}
        next_cursor = str(meta.get("nextCursor") or "")
        total = int(meta.get("total") or len(items))
        res_obj = {
            "ok": True,
            "source": "github",
            "total": total,
            "items": items,
            "next_cursor": next_cursor,
            "has_more": bool(next_cursor),
        }
        _search_cache_set(cache_key, res_obj)
        text = f"GitHub 官方 MCP 市场搜索「{query or '全部'}」共匹配 {total} 项，当前返回 {len(items)} 项。"
        return CallToolResult(
            content=[TextContent(type="text", text=text)],
            structured_content=res_obj,
        )

    # 2. Cline 官方严选 MCP 市场（199 项本地缓存瞬搜）
    if src == "cline":
        try:
            catalog = await _fetch_cline_catalog()
        except Exception as exc:
            err = f"连接 Cline 严选 MCP 市场失败：{exc}"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "source": "cline", "error": err, "items": []},
                is_error=True,
            )

        q = query.strip().lower()
        cat = category.strip().lower()
        filtered = []
        for c in catalog:
            if not isinstance(c, dict):
                continue
            if cat and str(c.get("category") or "").lower() != cat:
                continue
            if q:
                hay = " ".join(
                    [
                        str(c.get("name") or ""),
                        str(c.get("author") or ""),
                        str(c.get("description") or ""),
                        str(c.get("category") or ""),
                        str(c.get("mcpId") or ""),
                        " ".join(str(t) for t in (c.get("tags") or [])),
                    ]
                ).lower()
                if q not in hay:
                    continue
            filtered.append(c)

        filtered.sort(
            key=lambda x: (
                1 if x.get("isRecommended") else 0,
                int(x.get("downloadCount") or 0),
                int(x.get("githubStars") or 0),
            ),
            reverse=True,
        )

        pg = max(1, int(page))
        start = (pg - 1) * lim
        slice_items = filtered[start : start + lim]
        items = []
        for c in slice_items:
            sid = str(c.get("mcpId") or c.get("githubUrl") or "")
            items.append(
                {
                    "id": sid,
                    "source": "cline",
                    "name": str(c.get("name") or sid),
                    "subtitle": str(c.get("description") or "")[:180],
                    "author": str(c.get("author") or ""),
                    "website_url": str(c.get("githubUrl") or ""),
                    "github_url": str(c.get("githubUrl") or ""),
                    "logo_url": str(c.get("logoUrl") or ""),
                    "category": str(c.get("category") or ""),
                    "tags": (c.get("tags") or [])[:4],
                    "stars": int(c.get("githubStars") or 0),
                    "downloads": int(c.get("downloadCount") or 0),
                    "is_verified": bool(c.get("isRecommended")),
                    "requires_api_key": bool(c.get("requiresApiKey")),
                    "pushed_at": str(c.get("updatedAt") or ""),
                    "has_http_remote": False,
                    "installed_dir": installed_map.get(sid, ""),
                }
            )

        total = len(filtered)
        has_more = (start + lim) < total
        text = f"Cline 严选 MCP 市场搜索「{query or '全部'}」匹配 {total} 项（全库 {len(catalog)} 项），当前第 {pg} 页返回 {len(items)} 项。"
        return CallToolResult(
            content=[TextContent(type="text", text=text)],
            structured_content={
                "ok": True,
                "source": "cline",
                "page": pg,
                "total": total,
                "catalog_total": len(catalog),
                "has_more": has_more,
                "next_cursor": str(pg + 1) if has_more else "",
                "items": items,
            },
        )

    # 3. 全球官方 MCP Registry（registry.modelcontextprotocol.io）
    cache_key = f"off|{query.strip().lower()}|{lim}|{cursor.strip()}"
    cached = _search_cache_get(cache_key)
    if cached is not None:
        out = dict(cached)
        out["items"] = [{**it, "installed_dir": installed_map.get(it["id"], "")} for it in cached["items"]]
        out["cached"] = True
        return CallToolResult(
            content=[TextContent(type="text", text=f"官方 MCP Registry 搜索「{query or '全部'}」命中热缓存（{len(out['items'])} 项）。")],
            structured_content=out,
        )

    params = {"limit": lim, "version": "latest"}
    if query.strip():
        params["search"] = query.strip()
    if cursor.strip():
        params["cursor"] = cursor.strip()

    try:
        resp = await _http_request("GET", f"{OFFICIAL_REGISTRY_BASE}/servers", params=params)
        body = resp.json()
    except Exception as exc:
        err = f"连接官方 MCP Registry 失败：{exc}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "source": "official", "error": err, "items": []},
            is_error=True,
        )

    items = []
    for wrap in body.get("servers") or []:
        srv = wrap.get("server") if isinstance(wrap, dict) else None
        if not isinstance(srv, dict):
            continue
        sid = str(srv.get("name") or "")
        remotes = srv.get("remotes") if isinstance(srv.get("remotes"), list) else []
        packages = srv.get("packages") if isinstance(srv.get("packages"), list) else []
        draft = _parse_registry_packages_draft(sid, remotes, packages)
        repo_obj = srv.get("repository") if isinstance(srv.get("repository"), dict) else {}
        items.append(
            {
                "id": sid,
                "source": "official_registry",
                "name": srv.get("title") or sid.split("/")[-1],
                "subtitle": str(srv.get("description") or "")[:180],
                "version": str(srv.get("version") or ""),
                "website_url": str(srv.get("websiteUrl") or repo_obj.get("url") or ""),
                "github_url": str(repo_obj.get("url") or ""),
                "remotes": remotes,
                "packages": packages[:3],
                "has_http_remote": draft.get("transport") == "http" and bool(draft.get("server_url")),
                "http_url": draft.get("server_url") or "",
                "draft": draft,
                "installed_dir": installed_map.get(sid, ""),
            }
        )

    meta = body.get("metadata") or {}
    next_cursor = str(meta.get("nextCursor") or "")
    res_obj = {
        "ok": True,
        "source": "official",
        "items": items,
        "next_cursor": next_cursor,
        "has_more": bool(next_cursor),
    }
    _search_cache_set(cache_key, res_obj)
    text = f"官方 MCP Registry 搜索「{query or '全部'}」返回 {len(items)} 项。"
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=res_obj,
    )


@mcp.tool(
    name="market_get_github_mcp_detail",
    title="解析 GitHub / Cline MCP 安装配置",
    description="拉取 GitHub 仓库的 README.md 并自动提取 mcpServers 配置或 uvx/npx 启动参数。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_get_github_mcp_detail(
    github_url: str,
    name: str = "",
    server_id: str = "",
) -> CallToolResult:
    """从 GitHub 仓库读取 README.md 并智能生成安装草稿（主要用于 Cline 严选等仅提供仓库链接的市场）。"""
    u = (github_url or "").strip().rstrip("/")
    m = re.match(r"^https?://github\.com/([^/]+)/([^/#?]+)", u, re.I)
    if not m:
        err = f"无法解析 GitHub 仓库地址：{github_url}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )
    owner, repo = m.group(1), re.sub(r"\.git$", "", m.group(2), flags=re.I)
    cache_key = f"ghdet|{owner.lower()}/{repo.lower()}"
    cached = _search_cache_get(cache_key, ttl=300.0)
    if cached is not None:
        return CallToolResult(
            content=[TextContent(type="text", text=f"已从缓存加载 {owner}/{repo} 的 README 安装草稿")],
            structured_content=cached,
        )

    readme = ""
    client = _get_http_client()
    for branch in ("main", "master"):
        for fname in ("README.md", "readme.md"):
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{fname}"
            try:
                r = await client.get(raw_url)
                if r.status_code == 200 and r.text.strip():
                    readme = r.text
                    break
            except Exception:
                continue
        if readme:
            break

    draft = _extract_draft_from_readme(readme, server_id or repo)
    excerpt = readme[:3500] + ("\n\n...（说明较长，完整文档请点击右上角打开 GitHub 主页）" if len(readme) > 3500 else "")
    res_obj = {
        "ok": True,
        "repo": f"{owner}/{repo}",
        "github_url": f"https://github.com/{owner}/{repo}",
        "name": name or repo,
        "suggested_dir": _slugify_dir_name(repo, prefix="mcp-"),
        "readme_excerpt": excerpt,
        "draft": draft,
    }
    _search_cache_set(cache_key, res_obj)
    return CallToolResult(
        content=[TextContent(type="text", text=f"已解析 {owner}/{repo} 的 README 安装草稿")],
        structured_content=res_obj,
    )


@mcp.tool(
    name="market_inspect_mcp",
    title="安装前质量与能力体检（MCP）",
    description="安装 MCP 插件前执行 5 维体检：远程真实 MCP 协议握手与工具清单探测、本地运行时检测、明文/危险命令安全筛查、常驻上下文开销与来源信誉评分。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_inspect_mcp(
    name: str = "",
    description: str = "",
    transport: str = "http",
    server_url: str = "",
    headers: dict[str, str] | None = None,
    command: str = "",
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    raw_mcp_json: str = "",
    readme: str = "",
    stars: int = 0,
    downloads: int = 0,
    is_verified: bool = False,
    license_name: str = "",
    pushed_at: str = "",
    source: str = "",
) -> CallToolResult:
    """在真正写入本地插件前，对候选 MCP 执行质量、连通性、能力与安全体检。"""
    report = await inspector.inspect_mcp_candidate(
        name=name,
        description=description,
        transport=transport,
        server_url=server_url,
        headers=headers,
        command=command,
        args=args,
        env=env,
        raw_mcp_json=raw_mcp_json,
        readme=readme,
        stars=stars,
        downloads=downloads,
        is_verified=is_verified,
        license_name=license_name,
        pushed_at=pushed_at,
        source=source,
    )
    summary = (
        f"MCP 体检得分 {report['score']}/100（{report['verdict']}）；"
        f"能力领域：{'/'.join(report.get('capability_tags') or [])}；"
        f"实测工具 {report.get('tools_total', 0)} 个，预估常驻上下文约 {report.get('est_context_tokens', 0)} tokens。"
    )
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structured_content=report,
    )


@mcp.tool(
    name="market_get_modelscope_detail",
    title="获取魔搭 MCP 详情与安装配置",
    description="拉取魔搭 MCP 服务的实时接入配置、环境变量表单和说明摘要。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_get_modelscope_detail(server_id: str) -> CallToolResult:
    """获取魔搭单个 MCP 的详情与智能解析后的安装模板。"""
    sid = (server_id or "").strip()
    if not sid:
        return CallToolResult(
            content=[TextContent(type="text", text="缺少 server_id")],
            structured_content={"ok": False, "error": "缺少 server_id"},
            is_error=True,
        )

    # 先查看精选清单里有没有预置 fallback
    curated_item = next((c for c in _load_curated() if c.get("id") == sid), None)
    if curated_item and curated_item.get("source") == "builtin_template":
        fb = curated_item.get("fallback_config") or {}
        draft = {
            "transport": fb.get("transport", "stdio"),
            "server_key": fb.get("server_key", _safe_server_key(sid)),
            "server_url": fb.get("server_url", ""),
            "headers": fb.get("headers") or {},
            "command": fb.get("command", ""),
            "args": fb.get("args") or [],
            "env": fb.get("env") or {},
            "fields": fb.get("env_fields") or [],
            "converted_from_mcp_remote": False,
            "runtime_warning": "",
        }
        return CallToolResult(
            content=[TextContent(type="text", text=f"已加载模板 {curated_item['name']}")],
            structured_content={
                "ok": True,
                "id": sid,
                "source": "builtin_template",
                "name": curated_item["name"],
                "description": curated_item["subtitle"],
                "author": "ModelScope",
                "homepage": curated_item.get("apply_url") or curated_item.get("modelscope_url") or "",
                "modelscope_url": curated_item.get("modelscope_url") or "",
                "source_url": "",
                "tags": curated_item.get("tags") or [],
                "suggested_dir": _slugify_dir_name(sid),
                "readme_excerpt": curated_item.get("auth_hint") or "",
                "draft": draft,
            },
        )

    encoded_id = "/".join(quote(seg, safe="@") for seg in sid.split("/"))
    url = f"{MODELSCOPE_BASE}/openapi/v1/mcp/servers/{encoded_id}"
    try:
        resp = await _http_request("GET", url)
        body = resp.json()
    except Exception as exc:
        # 网络异常时如命中精选清单，优雅回退至预置模板
        if curated_item and curated_item.get("fallback_config"):
            fb = curated_item["fallback_config"]
            return CallToolResult(
                content=[TextContent(type="text", text=f"实时拉取失败，已使用预置模板：{exc}")],
                structured_content={
                    "ok": True,
                    "id": sid,
                    "source": "modelscope",
                    "name": curated_item["name"],
                    "description": curated_item["subtitle"],
                    "author": "",
                    "homepage": curated_item.get("apply_url") or curated_item.get("modelscope_url") or "",
                    "modelscope_url": curated_item.get("modelscope_url") or "",
                    "source_url": "",
                    "tags": curated_item.get("tags") or [],
                    "suggested_dir": _slugify_dir_name(sid),
                    "readme_excerpt": f"（离线回退）{curated_item.get('auth_hint', '')}",
                    "draft": {
                        "transport": fb.get("transport", "http"),
                        "server_key": fb.get("server_key", _safe_server_key(sid)),
                        "server_url": fb.get("server_url", ""),
                        "headers": fb.get("headers") or {},
                        "command": fb.get("command", ""),
                        "args": fb.get("args") or [],
                        "env": fb.get("env") or {},
                        "fields": fb.get("env_fields") or [],
                        "converted_from_mcp_remote": False,
                        "runtime_warning": "",
                    },
                },
            )
        err = f"获取魔搭详情失败：{exc}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    d = body.get("data") or {}
    draft = _parse_modelscope_server_config(d)

    # 如果精选清单提供了更贴心的中文说明/申请链接，合并补充
    readme = str(d.get("readme") or "")
    if len(readme) > 4000:
        readme = readme[:4000] + "\n\n...（说明较长，完整文档请点击上方链接前往原主页查看）"

    name = d.get("chinese_name") or d.get("name") or sid
    desc = d.get("description") or (curated_item["subtitle"] if curated_item else "")
    apply_url = (curated_item.get("apply_url") if curated_item else "") or d.get("source_url") or f"{MODELSCOPE_BASE}/mcp/servers/{sid}"

    return CallToolResult(
        content=[TextContent(type="text", text=f"已获取 {name} 的接入配置")],
        structured_content={
            "ok": True,
            "id": sid,
            "source": "modelscope",
            "name": name,
            "description": desc,
            "author": str(d.get("author") or d.get("owner") or ""),
            "logo_url": str(d.get("logo_url") or ""),
            "is_hosted": bool(d.get("is_hosted")),
            "is_verified": bool(d.get("is_verified")),
            "homepage": apply_url,
            "modelscope_url": f"{MODELSCOPE_BASE}/mcp/servers/{sid}",
            "source_url": str(d.get("source_url") or ""),
            "tags": d.get("tags") or [],
            "suggested_dir": _slugify_dir_name(sid),
            "readme_excerpt": readme,
            "draft": draft,
        },
    )


@mcp.tool(
    name="market_list_installed",
    title="列出已安装本地插件",
    description="扫描当前机器全局插件目录并返回已安装插件及环境信息。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_list_installed() -> CallToolResult:
    installed = _scan_installed_plugins()
    installed_skills = skills_hub.scan_installed_skills(force=True)
    runtime = _detect_runtime(force=True)
    return CallToolResult(
        content=[TextContent(type="text", text=f"当前共有 {len(installed)} 个本地插件、{len(installed_skills)} 个个人技能。")],
        structured_content={
            "ok": True,
            "installed": installed,
            "installed_skills": installed_skills,
            "runtime": runtime,
        },
    )


@mcp.tool(
    name="market_inspect_local_skill",
    title="体检已安装的本地个人技能",
    description="对 ~/.gemini/config/skills/ 下已安装的个人技能即时执行质量、安全与上下文 Token 体检（零网络耗时）。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_inspect_local_skill(skill_dir: str) -> CallToolResult:
    name = (skill_dir or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        err = "非法技能目录名。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )
    target = (skills_hub.SKILLS_ROOT / name).resolve()
    sm = target / "SKILL.md"
    if not skills_hub.SKILLS_ROOT.exists() or skills_hub.SKILLS_ROOT.resolve() not in target.parents or not sm.exists():
        err = f"未找到本地技能「{name}」的 SKILL.md。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )
    md = sm.read_text(encoding="utf-8", errors="ignore")
    report = inspector.inspect_skill_markdown(md, name=name, source="本机已安装")
    report["skill_dir"] = name
    return CallToolResult(
        content=[TextContent(type="text", text=f"本地技能 /{name} 体检得分 {report['score']}/100（{report['verdict']}）。")],
        structured_content=report,
    )


@mcp.tool(
    name="market_install_plugin",
    title="安装或更新本地插件",
    description="根据填写的配置在 ~/.gemini/config/plugins/ 下生成标准 Antigravity 插件目录。",
    meta={"ui": {"visibility": ["app"]}},
)
async def market_install_plugin(
    plugin_dir: str,
    display_name: str,
    description: str = "",
    transport: str = "http",
    server_key: str = "",
    server_url: str = "",
    headers: dict[str, str] | None = None,
    command: str = "",
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    raw_mcp_json: str = "",
    source: str = "custom",
    source_id: str = "",
    homepage: str = "",
    overwrite: bool = False,
) -> CallToolResult:
    """在 ~/.gemini/config/plugins/<plugin_dir>/ 下生成规范的 Antigravity 插件。"""
    clean_dir = _slugify_dir_name(plugin_dir, prefix="")
    if clean_dir.startswith('pair-') and (PAIR_DIR/'history/_mcp'/(clean_dir[5:]+'.json')).exists():
        record=json.loads((PAIR_DIR/'history/_mcp'/(clean_dir[5:]+'.json')).read_bytes())
        if record.get('active'):
            return CallToolResult(content=[TextContent(type="text",text="请在双平台管理中操作共享服务")],is_error=True)
    if not clean_dir or clean_dir in PROTECTED_DIRS:
        err = f"插件目录名「{plugin_dir}」不合法或属于受保护核心插件，请换一个名称。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    target_dir = (PLUGINS_ROOT / clean_dir).resolve()
    if PLUGINS_ROOT.resolve() not in target_dir.parents:
        err = "检测到非法路径，已拒绝写入。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    if target_dir.exists() and not overwrite:
        meta_file = target_dir / ".cn_market_meta.json"
        if not meta_file.exists():
            err = f"目录「{clean_dir}」已存在且不是通过LexForge · 中文法律插件市场安装的插件，为避免覆盖请更换目录名。"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )

    # 组装 mcpServers 配置
    mcp_servers: dict[str, Any] = {}
    tr = (transport or "http").strip().lower()

    if tr == "raw_json":
        try:
            parsed = json.loads(raw_mcp_json or "{}")
        except Exception as exc:
            err = f"JSON 格式有误：{exc}"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )
        if isinstance(parsed, dict) and isinstance(parsed.get("mcpServers"), dict):
            raw_map = parsed["mcpServers"]
        elif isinstance(parsed, dict) and parsed:
            # 兼容直接粘贴单个 server 对象或 key->server 映射
            if any(k in parsed for k in ("command", "url", "serverUrl")):
                raw_map = {_safe_server_key(server_key or clean_dir): parsed}
            else:
                raw_map = parsed
        else:
            err = "请粘贴包含 mcpServers 或服务器定义的有效 JSON 对象。"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )

        for k, v in raw_map.items():
            if not isinstance(v, dict):
                continue
            norm_key = _safe_server_key(k)
            norm_val: dict[str, Any] = {}
            if v.get("serverUrl") or v.get("url"):
                norm_val["serverUrl"] = str(v.get("serverUrl") or v.get("url")).strip()
                if isinstance(v.get("headers"), dict) and v["headers"]:
                    norm_val["headers"] = {str(hk): str(hv) for hk, hv in v["headers"].items() if str(hv).strip()}
                if v.get("timeoutSeconds"):
                    norm_val["timeoutSeconds"] = int(v["timeoutSeconds"])
            elif v.get("command"):
                norm_val["command"] = str(v["command"]).strip()
                if isinstance(v.get("args"), list):
                    norm_val["args"] = [str(a) for a in v["args"]]
                if isinstance(v.get("env"), dict) and v["env"]:
                    norm_val["env"] = {str(ek): str(ev) for ek, ev in v["env"].items() if str(ev) != ""}
                if v.get("cwd"):
                    norm_val["cwd"] = str(v["cwd"])
            else:
                continue
            mcp_servers[norm_key] = norm_val

        if not mcp_servers:
            err = "未在粘贴的 JSON 中解析出有效的 serverUrl/url 或 command 配置。"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )
    elif tr == "http":
        u = (server_url or "").strip()
        if not (u.startswith("http://") or u.startswith("https://")):
            err = "远程 MCP 地址必须以 http:// 或 https:// 开头。"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )
        skey = _safe_server_key(server_key or clean_dir)
        entry: dict[str, Any] = {"serverUrl": u}
        clean_headers = {str(k).strip(): str(v).strip() for k, v in (headers or {}).items() if str(k).strip() and str(v).strip()}
        if clean_headers:
            entry["headers"] = clean_headers
        mcp_servers[skey] = entry
    elif tr == "stdio":
        cmd = (command or "").strip()
        if not cmd:
            err = "本地 Stdio 模式必须填写启动命令（command），例如 uvx、npx 或可执行文件路径。"
            return CallToolResult(
                content=[TextContent(type="text", text=err)],
                structured_content={"ok": False, "error": err},
                is_error=True,
            )
        skey = _safe_server_key(server_key or clean_dir)
        entry = {"command": cmd}
        clean_args = [str(a) for a in (args or []) if str(a) != ""]
        if clean_args:
            entry["args"] = clean_args
        clean_env = {str(k).strip(): str(v) for k, v in (env or {}).items() if str(k).strip() and str(v) != ""}
        if clean_env:
            entry["env"] = clean_env
        mcp_servers[skey] = entry
    else:
        err = f"不支持的传输类型：{transport}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    # 写入标准 Antigravity 插件文件
    try:
        (target_dir / "assets").mkdir(parents=True, exist_ok=True)
        nice_name = (display_name or clean_dir).strip()
        nice_desc = (description or f"通过LexForge · 中文法律插件市场安装的 {nice_name} MCP 插件").strip()

        manifest: dict[str, Any] = {
            "name": clean_dir,
            "displayName": nice_name,
            "description": nice_desc,
            "version": "1.0.0",
            "logo": "assets/logo.svg",
            "suggestedPrompts": [
                f"使用 {nice_name} 帮我查询相关内容",
                f"列出 {nice_name} 提供的可用工具",
                f"结合 {nice_name} 的能力处理我当前文档",
            ],
        }
        if homepage and (homepage.startswith("https://") or homepage.startswith("http://")):
            manifest["homepage"] = homepage

        (target_dir / "plugin.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (target_dir / "mcp_config.json").write_text(
            json.dumps({"mcpServers": mcp_servers}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (target_dir / "assets" / "logo.svg").write_text(
            _generate_plugin_svg(nice_name, clean_dir), encoding="utf-8"
        )
        (target_dir / "README.md").write_text(
            f"# {nice_name}\n\n{nice_desc}\n\n- 来源：{source} ({source_id or 'custom'})\n- 安装位置：`{target_dir}`\n",
            encoding="utf-8",
        )
        market_meta = {
            "managed_by_market": True,
            "source": source,
            "source_id": source_id,
            "homepage": homepage,
            "installed_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        }
        (target_dir / ".cn_market_meta.json").write_text(
            json.dumps(market_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception as exc:
        err = f"写入插件文件失败：{exc}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    installed = _scan_installed_plugins()
    msg = (
        f"已成功安装插件「{nice_name}」到 {target_dir}。"
        "Antigravity 会自动发现该插件；如需立即刷新连接，可在「Customizations → Installed」页面查看或点击 Restart。"
    )
    return CallToolResult(
        content=[TextContent(type="text", text=msg)],
        structured_content={
            "ok": True,
            "plugin_dir": clean_dir,
            "plugin_path": str(target_dir),
            "message": msg,
            "installed": installed,
        },
    )


@mcp.tool(
    name="market_uninstall_plugin",
    title="卸载已安装本地插件",
    description="从 ~/.gemini/config/plugins/ 移除通过LexForge · 中文法律插件市场安装的插件目录。",
    meta={"ui": {"visibility": ["app"]}},
)
async def market_uninstall_plugin(plugin_dir: str, force_unmanaged: bool = False) -> CallToolResult:
    """安全卸载本地插件目录（严禁删除市场自身与受保护插件）。"""
    name = (plugin_dir or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        err = "非法插件目录名。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )
    if re.fullmatch(r'pair-[a-z0-9_-]+',name) and (PAIR_DIR/'history/_mcp'/(name[5:]+'.json')).exists():
        record=json.loads((PAIR_DIR/'history/_mcp'/(name[5:]+'.json')).read_bytes())
        if record.get('active'):
            return CallToolResult(content=[TextContent(type="text",text="请在双平台管理中操作共享服务")],is_error=True)
    if name in PROTECTED_DIRS:
        err = f"插件「{name}」为核心受保护插件，不允许在此卸载。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    target = (PLUGINS_ROOT / name).resolve()
    if PLUGINS_ROOT.resolve() not in target.parents or not target.exists():
        err = f"未找到插件目录「{name}」。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    is_managed = (target / ".cn_market_meta.json").exists()
    if not is_managed and not force_unmanaged:
        err = f"「{name}」不是由LexForge · 中文法律插件市场安装的插件，请在 Customizations 页面管理或显式确认后再移除。"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    try:
        shutil.rmtree(target)
    except Exception as exc:
        err = f"删除插件目录失败：{exc}"
        return CallToolResult(
            content=[TextContent(type="text", text=err)],
            structured_content={"ok": False, "error": err},
            is_error=True,
        )

    installed = _scan_installed_plugins()
    msg = f"已卸载插件「{name}」。"
    return CallToolResult(
        content=[TextContent(type="text", text=msg)],
        structured_content={"ok": True, "removed": name, "message": msg, "installed": installed},
    )


# ---------------------------------------------------------------------------
# Agent Skills 技能市场工具集（腾讯 SkillHub + SkillsMP + Skills.sh + GitHub 直装）
# ---------------------------------------------------------------------------


@mcp.tool(
    name="market_search_skills",
    title="搜索 Agent Skills 技能市场",
    description="实时搜索腾讯 SkillHub（国内直连，支持中文与全站热门）、SkillsMP（支持中文）或 Skills.sh（按安装量排序）开放技能市场。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_search_skills(
    source: str = "skillsmp",
    query: str = "",
    page: int = 1,
    limit: int = 18,
) -> CallToolResult:
    src = (source or "skillsmp").strip().lower()
    if src == "skillhub":
        res = await skills_hub.search_skillhub(query=query, page=page, limit=limit)
    elif src == "skills_sh":
        res = await skills_hub.search_skills_sh(query=query, limit=limit)
    else:
        res = await skills_hub.search_skillsmp(query=query, page=page, limit=limit)

    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=res.get("error") or "搜索技能失败")],
            structured_content=res,
            is_error=True,
        )
    q_label = res.get("query") or "全站热门"
    text = f"在 {src} 搜索「{q_label}」找到 {len(res.get('items') or [])} 个技能。"
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=res)


@mcp.tool(
    name="market_preview_skill",
    title="预览并体检远程 SKILL.md",
    description="从 GitHub 实时定位并读取技能的完整 SKILL.md 指南内容，并自动返回安装前质量、安全与上下文开销体检报告。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_preview_skill(
    repo: str = "",
    branch: str = "",
    subpath: str = "",
    github_url: str = "",
    skill_slug: str = "",
    stars: int = 0,
    installs: int = 0,
    source: str = "",
) -> CallToolResult:
    res = await skills_hub.locate_skill_markdown(
        repo=repo,
        branch=branch,
        subpath=subpath,
        github_url=github_url,
        skill_slug=skill_slug,
        source=source,
    )
    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=res.get("error") or "读取 SKILL.md 失败")],
            structured_content=res,
            is_error=True,
        )
    md = res.get("markdown") or ""
    inspection = inspector.inspect_skill_markdown(
        md,
        name=str(res.get("name") or skill_slug or ""),
        stars=int(stars or 0),
        installs=int(installs or 0),
        source=source or "GitHub",
    )
    excerpt = md[:7000] + ("\n\n...（完整正文将在安装后写入本地 SKILL.md）" if len(md) > 7000 else "")
    out = {k: v for k, v in res.items() if k != "markdown"}
    out["markdown_excerpt"] = excerpt
    out["markdown_length"] = len(md)
    out["inspection"] = inspection
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=(
                    f"已读取技能 {out.get('name')} 的 SKILL.md，"
                    f"体检得分 {inspection['score']}/100（{inspection['verdict']}）。"
                ),
            )
        ],
        structured_content=out,
    )


@mcp.tool(
    name="market_inspect_skill",
    title="安装前质量与安全体检（Skill）",
    description="对候选 Agent Skill 执行静态安全扫描（高危删除/远程管道执行/敏感路径/提示词注入）、YAML 规范校验、能力结构与上下文开销评分。",
    meta={"ui": {"visibility": ["app", "model"]}},
)
async def market_inspect_skill(
    repo: str = "",
    branch: str = "",
    subpath: str = "",
    github_url: str = "",
    skill_slug: str = "",
    stars: int = 0,
    installs: int = 0,
    source: str = "",
) -> CallToolResult:
    """独立执行远程 SKILL.md 质量与安全体检。"""
    res = await skills_hub.locate_skill_markdown(
        repo=repo,
        branch=branch,
        subpath=subpath,
        github_url=github_url,
        skill_slug=skill_slug,
        source=source,
    )
    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=res.get("error") or "无法读取 SKILL.md 进行体检")],
            structured_content=res,
            is_error=True,
        )
    report = inspector.inspect_skill_markdown(
        res.get("markdown") or "",
        name=str(res.get("name") or skill_slug or ""),
        stars=int(stars or 0),
        installs=int(installs or 0),
        source=source or "GitHub",
    )
    report["name"] = res.get("name") or skill_slug
    report["github_url"] = res.get("github_url") or github_url
    summary = (
        f"Skill「{report['name']}」体检得分 {report['score']}/100（{report['verdict']}）；"
        f"常驻索引约 {report['index_tokens']} tokens，展开全文约 {report['full_tokens']:,} tokens。"
    )
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structured_content=report,
    )


@mcp.tool(name="market_pair",title="双平台安装管理",description="仅供市场页面管理明确选择共享的技能和 HTTPS 服务。",meta={"ui":{"visibility":["app"]}})
async def market_pair_ui(action:str,item:str="") -> CallToolResult:
    data=await asyncio.to_thread(pair_run,action,item)
    return CallToolResult(content=[TextContent(type="text",text=data.get("error","完成"))],structured_content=data)

@mcp.tool(
    name="market_install_skill",
    title="一键安装 Agent Skill 到本机",
    description="从 GitHub 拉取 SKILL.md 及附带脚本/文档并安装到 ~/.gemini/config/skills/。",
    meta={"ui": {"visibility": ["app"]}},
)
async def market_install_skill(
    skill_dir: str,
    display_name: str = "",
    description: str = "",
    github_url: str = "",
    repo: str = "",
    branch: str = "",
    subpath: str = "",
    skill_slug: str = "",
    source: str = "skillsmp",
    source_id: str = "",
    overwrite: bool = True,
) -> CallToolResult:
    res = await skills_hub.install_skill_to_local(
        skill_dir=skill_dir,
        display_name=display_name,
        description=description,
        github_url=github_url,
        repo=repo,
        branch=branch,
        subpath=subpath,
        skill_slug=skill_slug,
        source=source,
        source_id=source_id,
        overwrite=overwrite,
    )
    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=res.get("error") or "安装技能失败")],
            structured_content=res,
            is_error=True,
        )
    return CallToolResult(
        content=[TextContent(type="text", text=res.get("message") or "安装成功")],
        structured_content=res,
    )


@mcp.tool(
    name="market_uninstall_skill",
    title="卸载已安装的个人技能",
    description="从 ~/.gemini/config/skills/ 移除指定个人技能目录。",
    meta={"ui": {"visibility": ["app"]}},
)
async def market_uninstall_skill(skill_dir: str) -> CallToolResult:
    res = skills_hub.uninstall_local_skill(skill_dir)
    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=res.get("error") or "卸载技能失败")],
            structured_content=res,
            is_error=True,
        )
    return CallToolResult(
        content=[TextContent(type="text", text=res.get("message") or "已卸载技能")],
        structured_content=res,
    )


def _warmup_background() -> None:
    try:
        _detect_runtime(force=True)
        _load_curated()
        skills_hub.load_curated_skills()
        _build_base_html_template()
    except Exception:
        pass


@mcp.tool(name="lex_preferences", title="界面偏好", meta={"ui":{"visibility":["app"]}})
async def lex_preferences(payload: str = "") -> CallToolResult:
    from lexprefs import preferences
    result = preferences('Antigravity', payload)
    return CallToolResult(content=[TextContent(type='text',text=result.get('error','完成'))],
                          structured_content=result)


def main() -> None:
    global _DATA_DIR
    parser = argparse.ArgumentParser(description="Antigravity LexForge · 中文法律插件市场 MCP Server")
    parser.add_argument("--data-dir", default=str(PLUGIN_ROOT / "data"))
    parsed, _ = parser.parse_known_args()
    _DATA_DIR = Path(parsed.data_dir)
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_warmup_background, daemon=True).start()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
